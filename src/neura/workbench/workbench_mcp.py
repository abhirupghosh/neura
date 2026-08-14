"""``/mcp/agent-workbench`` -- consolidated agent-workbench MCP server.

Single Streamable-HTTP MCP server mounted at ``/mcp/agent-workbench``
behind :class:`BearerAuthASGIMiddleware`. Replaces the three legacy
servers (``/mcp/agent-orchestrator``, ``/mcp/pr-evidence``,
``/mcp/agent-memory``) with one 21-tool surface backed by the unified
``agent_workbench.learning`` + ``agent_workbench.link`` tables added by
migration ``044_workbench_consolidation``.

Tool surface
------------

Claim lifecycle (4): ``claim_ticket``, ``heartbeat``,
``release_ticket``, ``record_progress``.

Context + linkage (2): ``get_context``, ``link``.

Memory (2): ``record_learning``, ``search_learnings``.

Evidence (7): ``upload_evidence``, ``list_evidence``, ``get_evidence``,
``create_evidence_upload``, ``complete_evidence_upload``,
``attach_evidence``, ``detach_evidence``.

Ask-user (2): ``ask_user`` + ``wait_for_answer`` (both reuse the legacy
:mod:`neura.agent_orchestrator.orchestrator_mcp` helpers).

Organizational knowledge (4): ``ask_company_brain``,
``search_company_knowledge``, ``query_company_knowledge``,
``get_company_page``.

Auth
----

Same model as the legacy servers: shared ``API_AUTH_TOKEN`` for reads,
per-user Better-Auth bearer required for writes. The auth gate lives in
:func:`neura.server.mcp_auth.authorize_write_or_raise` and rejects the
shared service token from any write path.

The new server reuses the legacy repositories where the underlying data
still lives in the ``agent_orchestrator`` schema (claim / progress /
question rows). Evidence writes go to generic ``agent_workbench.evidence``
(not ``pr_evidence``). ``pr_evidence`` stays in the schema for the
register helpers and a later cleanup; new work only lands on this
server.
"""

from __future__ import annotations

import hashlib
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

import structlog
from fastapi import FastAPI, Request
from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field
from starlette.responses import JSONResponse, PlainTextResponse, Response

# Reuse the legacy orchestrator's claim / progress / question
# repositories + helpers. They still own those tables and the new
# server is a thinner surface on top, not a re-implementation.
from neura.agent_orchestrator import orchestrator_mcp as legacy_orch
from neura.agent_orchestrator.errors import (
    ClaimConflictError,
    ClaimReleasedError,
)
from neura.agent_orchestrator.models import ReleasedReason
from neura.agent_orchestrator.pool import (
    AgentOrchestratorNotConfiguredError,
)
from neura.agent_orchestrator.pool import (
    close_pool as close_orchestrator_pool,
)
from neura.agent_orchestrator.pool import (
    get_pool as get_orchestrator_pool,
)
from neura.agent_orchestrator.pool import (
    pool_status as orchestrator_pool_status,
)
from neura.agent_orchestrator.repositories import (
    TicketClaimRepository,
    TicketProgressRepository,
    TicketQuestionRepository,
)
from neura.agent_workbench.config import get_agent_workbench_settings
from neura.agent_workbench.media import (
    normalize_evidence_content_type,
    renderable_media_metadata,
    validate_renderable_media_bytes,
)
from neura.agent_workbench.pool import (
    AgentWorkbenchNotConfiguredError,
)
from neura.agent_workbench.pool import (
    close_pool as close_workbench_pool,
)
from neura.agent_workbench.pool import (
    get_pool as get_workbench_pool,
)
from neura.agent_workbench.storage import (
    AgentWorkbenchStorage,
    build_evidence_key,
    build_storage_from_settings,
    committed_evidence_key,
    derived_mp4_key,
    is_private_r2_api_url,
)
from neura.config import get_settings
from neura.server.mcp_auth import (
    BearerAuthASGIMiddleware,
    MCPToolError,
    authorize_write_or_raise,
    check_bearer_token,
    instrumented,
    now_iso,
    unauthorized_response,
)
from neura.workbench.company_knowledge import (
    CompanyAgentClient,
    KnowledgeStoreClient,
)
from neura.workbench.evidence_repo import (
    EvidenceRepo,
    evidence_player_url,
    new_evidence_id,
)
from neura.workbench.models import (
    EvidenceInput,
    EvidenceKind,
    EvidenceLinkKind,
    LearningKind,
    LearningSeverity,
    LinkInput,
    RecordLearningInput,
    SearchLearningsInput,
    _validate_repo,
)
from neura.workbench.repositories import LearningRepo, LinkRepo

logger = structlog.get_logger(__name__)

_MOUNT_PATH = "/mcp/agent-workbench"
_LOG_EVENT = "agent_workbench_mcp"
_LOG_TOOL_EVENT = "agent_workbench_mcp.tool"
_AUTH_REALM = "neura-agent-workbench"
_CAP_READ = "read:agent_workbench"
_CAP_WRITE = "write:agent_workbench"

_MAX_LIMIT = 200
_DEFAULT_PROGRESS_LIMIT = 20
_DEFAULT_RECENT_LEARNINGS = 5
_DEFAULT_RECENT_EVIDENCE = 5
_MAX_PRESIGN_SECONDS = 3600
_DEFAULT_PRESIGN_SECONDS = 600
_UPLOAD_PRESIGN_SECONDS = 600
_PENDING_CHECKSUM = "0" * 64
# ffmpeg's own cap is 15 minutes; treat queued_at older than that as a
# lost arq job so get_evidence / complete can re-enqueue with :retry.
_TRANSCODE_STALE_AFTER = timedelta(minutes=16)

LimitInt = Annotated[int, Field(default=50, ge=1, le=_MAX_LIMIT)]
ProgressLimitInt = Annotated[int, Field(default=_DEFAULT_PROGRESS_LIMIT, ge=1, le=_MAX_LIMIT)]
SmallLimitInt = Annotated[int, Field(default=5, ge=1, le=50)]
OffsetInt = Annotated[int, Field(default=0, ge=0)]
TTLInt = Annotated[int, Field(default=1800, ge=60, le=24 * 3600)]
PresignInt = Annotated[
    int,
    Field(default=_DEFAULT_PRESIGN_SECONDS, ge=1, le=_MAX_PRESIGN_SECONDS),
]


# ---------------------------------------------------------------------------
# Logger shim + tool decorator
# ---------------------------------------------------------------------------


def _module_logger() -> Any:
    """Re-resolve this module's ``logger`` lazily so monkeypatching works."""
    return sys.modules[__name__].logger


def _tool(name: str) -> Any:
    return instrumented(name, log_event=_LOG_TOOL_EVENT, log=_module_logger)


# ---------------------------------------------------------------------------
# Pool circuit breakers
# ---------------------------------------------------------------------------


async def _check_orchestrator_pool() -> Any:
    """Guard before any orchestrator-DB-touching tool."""
    try:
        pool = await get_orchestrator_pool()
    except AgentOrchestratorNotConfiguredError as exc:
        raise MCPToolError(
            category="external",
            code="db_not_configured",
            message=(
                "AGENT_ORCHESTRATOR_DATABASE_URL (and DATABASE_URL fallback) "
                "is not configured on this Neura deployment."
            ),
            retry_after_s=60,
        ) from exc
    is_closing = getattr(pool, "is_closing", None)
    if callable(is_closing) and is_closing():
        raise MCPToolError(
            category="external",
            code="db_unavailable",
            message="The agent-orchestrator database pool is closing.",
            retry_after_s=5,
        )
    return pool


async def _check_workbench_pool() -> Any:
    """Guard before any workbench-DB-touching tool."""
    try:
        pool = await get_workbench_pool()
    except AgentWorkbenchNotConfiguredError as exc:
        raise MCPToolError(
            category="external",
            code="db_not_configured",
            message=(
                "AGENT_WORKBENCH_DATABASE_URL (and the DATABASE_URL "
                "fallback) is not configured on this Neura deployment."
            ),
            retry_after_s=60,
        ) from exc
    is_closing = getattr(pool, "is_closing", None)
    if callable(is_closing) and is_closing():
        raise MCPToolError(
            category="external",
            code="db_unavailable",
            message="The agent-workbench database pool is closing.",
            retry_after_s=5,
        )
    return pool


def _storage() -> AgentWorkbenchStorage:
    """Build the storage facade per call so settings monkeypatch is honored."""
    return build_storage_from_settings(get_settings())


def _transcode_job_id(evidence_id: str) -> str:
    """Stable arq id so complete retries cannot stack ffmpeg jobs."""
    return f"evidence_transcode:{evidence_id}"


def _transcode_block(row: Any) -> dict[str, Any]:
    metadata = row.metadata if isinstance(getattr(row, "metadata", None), dict) else {}
    transcode = metadata.get("transcode") if isinstance(metadata, dict) else None
    return transcode if isinstance(transcode, dict) else {}


def _transcode_already_ready(transcode: dict[str, Any], evidence_id: str) -> bool:
    return transcode.get("status") == "ready" and transcode.get("mp4_r2_key") == derived_mp4_key(
        evidence_id
    )


def _parse_transcode_queued_at(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _transcode_queued_at_stale(transcode: dict[str, Any]) -> bool:
    queued_at = _parse_transcode_queued_at(transcode.get("queued_at"))
    if queued_at is None:
        return False
    return datetime.now(UTC) - queued_at >= _TRANSCODE_STALE_AFTER


def _transcode_in_flight(transcode: dict[str, Any]) -> bool:
    """True when a worker already accepted this WebM and is not overdue.

    Create/upload seed ``transcode.status=pending`` with no ``queued_at``.
    That seed is *not* in-flight — complete must still enqueue ffmpeg.
    """
    if transcode.get("status") != "pending":
        return False
    if transcode.get("enqueue_error"):
        return False
    if not transcode.get("queued_at"):
        return False
    return not _transcode_queued_at_stale(transcode)


def _transcode_needs_enqueue(transcode: dict[str, Any], evidence_id: str) -> bool:
    if _transcode_already_ready(transcode, evidence_id):
        return False
    if transcode.get("status") == "ready":
        return False
    return not _transcode_in_flight(transcode)


async def _try_enqueue_job(job_name: str, **kwargs: object) -> tuple[str | None, str | None]:
    """Return ``(job_id, error)``.

    ``(id, None)`` newly accepted, ``(None, None)`` duplicate job id,
    ``(None, error)`` Redis/enqueue raised.
    """
    try:
        from neura.queue.manager import QueueManager

        job_id = await QueueManager().enqueue_job(job_name, **kwargs)
    except Exception as exc:  # noqa: BLE001 -- fail-open
        logger.warning(
            "agent_workbench_mcp.enqueue_failed",
            job_name=job_name,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return None, "enqueue_failed"
    if job_id is None:
        logger.warning("agent_workbench_mcp.enqueue_not_accepted", job_name=job_name)
        return None, None
    return job_id, None


async def _enqueue_best_effort(job_name: str, **kwargs: object) -> str | None:
    """Enqueue an arq job; return the job id or ``None`` if it was not accepted.

    A stable ``job_id`` that is already queued/in-flight/kept by arq makes
    ``enqueue_job`` return ``None``. Callers must not treat that as success
    for work that has to run again (sticky-comment refresh).
    """
    job_id, error = await _try_enqueue_job(job_name, **kwargs)
    if job_id is None:
        if job_name == "process_evidence_github_comment":
            await _store_comment_enqueue_error(
                RuntimeError(error or "enqueue_not_accepted"), **kwargs
            )
        return None
    return job_id


async def _store_comment_enqueue_error(exc: BaseException, **kwargs: object) -> None:
    """Persist last_error when Redis enqueue fails so a retry can be scheduled."""
    repo = kwargs.get("repo")
    target_kind = kwargs.get("target_kind")
    number = kwargs.get("number")
    if not isinstance(repo, str) or not isinstance(target_kind, str) or not isinstance(number, int):
        return
    try:
        from neura.workbench.github_evidence_comment import _store_comment_error

        pool = await get_workbench_pool()
        await _store_comment_error(
            pool,
            repo=repo,
            target_kind=target_kind,
            number=number,
            error=f"enqueue_failed: {exc}"[:500],
        )
    except Exception as store_exc:  # noqa: BLE001 -- already fail-open
        logger.warning(
            "agent_workbench_mcp.enqueue_error_store_failed",
            repo=repo,
            target_kind=target_kind,
            number=number,
            error=str(store_exc),
            error_type=type(store_exc).__name__,
        )


async def _record_transcode_enqueue_error(evidence_id: str, evidence_repo: EvidenceRepo) -> None:
    """Leave ``transcode.status=pending`` plus an outbox marker for retry."""
    try:
        await evidence_repo.merge_transcode(
            evidence_id,
            {"status": "pending", "enqueue_error": "enqueue_failed"},
        )
    except Exception as exc:  # noqa: BLE001 -- already fail-open
        logger.warning(
            "agent_workbench_mcp.transcode_enqueue_error_store_failed",
            evidence_id=evidence_id,
            error=str(exc),
            error_type=type(exc).__name__,
        )


async def _maybe_enqueue_transcode(
    content_type: str,
    evidence_id: str,
    evidence_repo: EvidenceRepo | None = None,
) -> bool:
    """Queue WebM→MP4. Persist an outbox marker when Redis raises.

    Seeded ``pending`` (no ``queued_at``) still enqueues. Already-ready
    derived MP4s and recent in-flight jobs are skipped. Failed or stale
    pending jobs use a ``:retry`` arq id so ``keep_result`` on the
    original cannot silently no-op. A rejected duplicate id must not
    rewrite ``transcode.status`` (that would flip ``failed`` back to
    ``pending`` with no worker).
    """
    if content_type.split(";", 1)[0].strip().lower() != "video/webm":
        return False
    transcode: dict[str, Any] = {}
    if evidence_repo is not None:
        row = await evidence_repo.get(evidence_id)
        if row is not None:
            transcode = _transcode_block(row)
            if not _transcode_needs_enqueue(transcode, evidence_id):
                return False
    job_id = _transcode_job_id(evidence_id)
    if transcode.get("status") == "failed" or _transcode_queued_at_stale(transcode):
        job_id = f"{job_id}:retry"
    _accepted, error = await _try_enqueue_job(
        "process_evidence_transcode",
        job_id=job_id,
        evidence_id=evidence_id,
    )
    if evidence_repo is None:
        return error is None
    if error is not None:
        await _record_transcode_enqueue_error(evidence_id, evidence_repo)
        return False
    if _accepted is None:
        # Duplicate job_id (queued, in-flight, or keep_result). Leave
        # metadata alone so a finished failure stays failed.
        return False
    await evidence_repo.merge_transcode(
        evidence_id,
        {"status": "pending", "queued_at": now_iso()},
        drop_keys=("enqueue_error",),
    )
    return True


async def _maybe_reenqueue_pending_transcode(row: Any, evidence_repo: EvidenceRepo) -> Any:
    """Retry a transcode that never ran or whose arq job was lost."""
    if getattr(row, "status", None) != "ready":
        return row
    transcode = _transcode_block(row)
    if not _transcode_needs_enqueue(transcode, row.id):
        return row
    await _maybe_enqueue_transcode(row.content_type, row.id, evidence_repo)
    return await evidence_repo.get(row.id) or row


async def _maybe_refresh_comment(
    *,
    kind: EvidenceLinkKind,
    repo: str,
    pr_number: int | None,
    issue_number: int | None,
) -> None:
    # Unique job ids: a stable id is treated as already-queued by arq for
    # keep_result seconds, so later attach/detach would silently no-op.
    target_kind: str | None = None
    number: int | None = None
    if kind == "github_pr" and pr_number is not None:
        target_kind = "github_pr"
        number = pr_number
    elif kind == "github_issue" and issue_number is not None:
        target_kind = "github_issue"
        number = issue_number
    if target_kind is None or number is None:
        return
    job_id = await _enqueue_best_effort(
        "process_evidence_github_comment",
        repo=repo,
        target_kind=target_kind,
        number=number,
    )
    if job_id is not None:
        return
    # Redis outage must not permanently omit the sticky comment.
    from neura.workbench.github_evidence_comment import refresh_sticky_comment

    await refresh_sticky_comment(repo=repo, target_kind=target_kind, number=number)


def _assert_owns_evidence(row: Any, ctx: dict[str, Any]) -> None:
    email = ctx.get("email")
    if not isinstance(email, str) or not email or row.created_by != email:
        raise MCPToolError(
            category="client",
            code="forbidden",
            message="You do not own this evidence blob.",
        )


async def _reject_pending_upload(
    evidence_repo: EvidenceRepo,
    storage: AgentWorkbenchStorage,
    row: Any,
    *,
    error: str,
) -> None:
    """Delete rejected bytes and mark the row failed so /media cannot stream them."""
    await storage.delete(row.r2_key)
    await evidence_repo.mark_failed(row.id, error=error)


async def _assert_repo_writable(repo: str) -> None:
    """Reject attach/comment when the GitHub App is known not to cover ``repo``.

    Unit tests leave the installations registry unwired; that is treated
    as "cannot tell" and allowed. Production always has the getter set.
    """
    from neura.github import app_auth

    if getattr(app_auth, "_installations_repo_getter", None) is None:
        return
    owner, _, _ = repo.partition("/")
    client = await app_auth.resolve_github_client_for_repo(owner)
    if client is None:
        raise MCPToolError(
            category="client",
            code="github_app_not_installed",
            message=f"GitHub App is not installed on {repo}.",
        )


# ---------------------------------------------------------------------------
# Required-reading preamble (mirrors orchestrator_mcp instructions)
# ---------------------------------------------------------------------------


_INSTRUCTIONS = """\
# Agent Workbench MCP -- Required Reading

You are connected to Neura's `/mcp/agent-workbench` server -- the
consolidated agent workbench. It is the canonical surface for ticket
claim / heartbeat / progress / linkage / learnings / evidence,
ask-user prompts, and organizational knowledge.

## Lifecycle in one paragraph

1. **Claim.** Before any code lands, `claim_ticket(linear_issue_id)`.
2. **Heartbeat** every `ttl_seconds / 3` (default 600s).
3. **Record progress** with `record_progress(linear_issue_id, summary,
   claim_token?)` on every meaningful unit of work.
4. **Memory.** Tickets span PRs -- attach learnings with
   `record_learning(...)` and grep them later with
   `search_learnings(...)`.
5. **Release** with `release_ticket(claim_token, reason)` at terminal.

## Ask the user

`ask_user(linear_issue_id, prompt, ...)` is a synchronous,
indefinite-blocking call. It will NOT time out. Wait for the human
response -- do NOT poll, do NOT retry, do NOT loop. The MCP transport
keeps the connection alive via periodic progress notifications.

When `MCP_LONG_POLL_DISABLED=true` is set, `ask_user` returns
immediately with `{question_id, wait_with: "wait_for_answer"}`; call
`wait_for_answer(question_id, max_wait_seconds=1800)` to pick up the
answer.

## Organizational knowledge

- `search_company_knowledge` — keyword search over pages (titles, slugs, snippets).
- `query_company_knowledge` — hybrid question answering with citations.
- `get_company_page` — fetch one page by slug from search/query.
- `ask_company_brain` — ask Neura organizational knowledge a question
  that needs synthesis or judgment. Prefer query/search for retrieval.
  The knowledge agent itself must not call this tool.

## Auth model

- Reads accept the shared `API_AUTH_TOKEN` or any active per-user bearer.
- Writes require a per-user bearer. The token's `user.id` becomes the
  `claimed_by_user_id` / `agent_id` / `created_by` stamp on the row.

Public setup URL:
https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup
"""


# ---------------------------------------------------------------------------
# FastMCP build + tool registration
# ---------------------------------------------------------------------------


def _build_mcp() -> FastMCP:
    """Construct the FastMCP instance with the consolidated workbench tools."""
    from mcp.server.transport_security import TransportSecuritySettings

    allowed_hosts = list(get_agent_workbench_settings().mcp_allowed_hosts)
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
    )

    mcp = FastMCP(
        name="neura-agent-workbench",
        instructions=_INSTRUCTIONS,
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
    )

    # ------------------------------------------------------------------
    # 1. claim_ticket
    # ------------------------------------------------------------------

    @mcp.tool(
        name="claim_ticket",
        description=(
            "Atomically claim a Linear ticket. On success returns "
            "``{claim_token, claimed_at, expires_in_seconds, "
            "linear_issue_id}``. On conflict returns "
            "``error.code=claim:conflict`` with the existing claim's "
            "metadata so callers can decide to back off or coordinate."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("claim_ticket")
    async def claim_ticket(
        linear_issue_id: str,
        ttl_seconds: TTLInt = 1800,
    ) -> dict[str, Any]:
        pool = await _check_orchestrator_pool()
        ctx = authorize_write_or_raise()
        repo = TicketClaimRepository(pool)
        try:
            claim = await repo.claim(
                linear_issue_id=linear_issue_id,
                claimed_by_user_id=str(ctx["user_id"]),
                ttl_seconds=ttl_seconds,
            )
        except ClaimConflictError as exc:
            raise MCPToolError(
                category="client",
                code="claim:conflict",
                message=(
                    f"Ticket {linear_issue_id!r} is already claimed by user "
                    f"{exc.claimed_by_user_id} since {exc.claimed_at.isoformat()}."
                ),
                details={
                    "active_claim": {
                        "claim_token": exc.claim_token,
                        "claimed_by_user_id": exc.claimed_by_user_id,
                        "claimed_at": exc.claimed_at.isoformat(),
                        "last_heartbeat_at": exc.last_heartbeat_at.isoformat(),
                    }
                },
            ) from exc
        # Reuse the orchestrator fan-out helper (GitHub comment + Slack).
        legacy_orch._schedule_fanout(
            legacy_orch._fanout_claim(
                ticket_id=claim.ticket_id,
                user_id=str(ctx["user_id"]),
                claim_token=claim.claim_token,
                ttl_seconds=claim.claim_ttl_seconds,
            ),
            log_key="fanout_claim",
            ticket_id=claim.ticket_id,
        )
        return {
            "claim_token": claim.claim_token,
            "claimed_at": claim.claimed_at.isoformat(),
            "expires_in_seconds": claim.claim_ttl_seconds,
            "linear_issue_id": claim.linear_issue_id,
            "ticket_id": claim.ticket_id,
        }

    # ------------------------------------------------------------------
    # 2. heartbeat
    # ------------------------------------------------------------------

    @mcp.tool(
        name="heartbeat",
        description=(
            "Touch ``last_heartbeat_at = now()`` on the active claim. "
            "Released claims return ``error.code=claim:released`` so the "
            "caller can re-claim. Call at least every ``ttl_seconds / 3`` "
            "to avoid the reaper."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("heartbeat")
    async def heartbeat(claim_token: str) -> dict[str, Any]:
        pool = await _check_orchestrator_pool()
        ctx = authorize_write_or_raise()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT claimed_by_user_id FROM agent_orchestrator.ticket_claim "
                "WHERE claim_token = $1::uuid",
                claim_token,
            )
        if row is None:
            raise MCPToolError(
                category="client",
                code="claim:not_found",
                message=f"No claim with token={claim_token}.",
            )
        if str(row["claimed_by_user_id"]) != str(ctx["user_id"]):
            raise MCPToolError(
                category="client",
                code="claim:not_owner",
                message="Only the claim holder can heartbeat.",
            )
        repo = TicketClaimRepository(pool)
        try:
            claim = await repo.heartbeat(claim_token)
        except ClaimReleasedError as exc:
            raise MCPToolError(
                category="client",
                code="claim:released",
                message=(
                    f"Claim {claim_token} is released; re-claim the ticket before resuming work."
                ),
            ) from exc
        return {
            "claim_token": claim.claim_token,
            "last_heartbeat_at": claim.last_heartbeat_at.isoformat(),
        }

    # ------------------------------------------------------------------
    # 3. release_ticket
    # ------------------------------------------------------------------

    @mcp.tool(
        name="release_ticket",
        description=(
            "Soft-release a claim. The caller must own the claim -- "
            "another user's claim returns ``error.code=claim:not_owner``. "
            "Re-releasing an already-released claim is a no-op and "
            "returns ``released_at=null``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("release_ticket")
    async def release_ticket(
        claim_token: str,
        reason: ReleasedReason = "manual_release",
    ) -> dict[str, Any]:
        pool = await _check_orchestrator_pool()
        ctx = authorize_write_or_raise()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT claimed_by_user_id, released_at "
                "FROM agent_orchestrator.ticket_claim "
                "WHERE claim_token = $1::uuid",
                claim_token,
            )
        if row is None:
            raise MCPToolError(
                category="client",
                code="claim:not_found",
                message=f"No claim with token={claim_token}.",
            )
        if str(row["claimed_by_user_id"]) != str(ctx["user_id"]):
            raise MCPToolError(
                category="client",
                code="claim:not_owner",
                message=(
                    "This claim is owned by a different user. Only the claim holder can release it."
                ),
            )
        repo = TicketClaimRepository(pool)
        released = await repo.release(claim_token, reason)
        if released is None:
            return {"released_at": None, "claim_token": claim_token, "released_reason": None}
        legacy_orch._schedule_fanout(
            legacy_orch._fanout_release(
                ticket_id=released.ticket_id,
                user_id=str(ctx["user_id"]),
                claim_token=released.claim_token,
                reason=str(released.released_reason or reason),
            ),
            log_key="fanout_release",
            ticket_id=released.ticket_id,
        )
        return {
            "released_at": released.released_at.isoformat() if released.released_at else None,
            "released_reason": released.released_reason,
            "claim_token": released.claim_token,
        }

    # ------------------------------------------------------------------
    # 4. record_progress
    # ------------------------------------------------------------------

    @mcp.tool(
        name="record_progress",
        description=(
            "Append a structured progress update to a Linear ticket. "
            "``claim_token`` is optional but, when provided, must match "
            "an active claim on the same ticket. Returns "
            "``{progress_id, created_at}``. Same Linear + Slack fan-out "
            "as the legacy ``post_progress`` tool."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("record_progress")
    async def record_progress(
        linear_issue_id: str,
        summary: str,
        claim_token: str | None = None,
        details: str | None = None,
        evidence_refs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        pool = await _check_orchestrator_pool()
        ctx = authorize_write_or_raise()
        if not summary.strip():
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``summary`` must be non-empty.",
            )
        if claim_token is not None:
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT ticket_id, claimed_by_user_id, released_at "
                    "FROM agent_orchestrator.ticket_claim "
                    "WHERE claim_token = $1::uuid",
                    claim_token,
                )
            if row is None:
                raise MCPToolError(
                    category="client",
                    code="claim:not_found",
                    message=f"No claim with token={claim_token}.",
                )
            if row["ticket_id"] != linear_issue_id:
                raise MCPToolError(
                    category="client",
                    code="claim:issue_mismatch",
                    message="claim_token does not match the supplied linear_issue_id.",
                )
            if row["released_at"] is not None:
                raise MCPToolError(
                    category="client",
                    code="claim:released",
                    message=(
                        "Cannot post progress under a released claim. "
                        "Either omit claim_token or re-claim first."
                    ),
                )
            if str(row["claimed_by_user_id"]) != str(ctx["user_id"]):
                raise MCPToolError(
                    category="client",
                    code="claim:not_owner",
                    message="claim_token belongs to a different user.",
                )
        repo = TicketProgressRepository(pool)
        progress = await repo.append(
            linear_issue_id=linear_issue_id,
            agent_user_id=str(ctx["user_id"]),
            summary=summary,
            claim_token=claim_token,
            details=details,
            evidence_refs=evidence_refs,
        )
        legacy_orch._schedule_fanout(
            legacy_orch._fanout_progress(
                progress_id=progress.id,
                ticket_id=linear_issue_id,
                user_id=str(ctx["user_id"]),
                claim_token=claim_token,
                summary=summary,
                details=details,
                evidence_refs=evidence_refs,
            ),
            log_key="fanout_progress",
            progress_id=progress.id,
            ticket_id=linear_issue_id,
        )
        return {
            "progress_id": progress.id,
            "created_at": progress.created_at.isoformat(),
        }

    # ------------------------------------------------------------------
    # 5. get_context  (merges get_ticket_context + get_pr_context)
    # ------------------------------------------------------------------

    @mcp.tool(
        name="get_context",
        description=(
            "One-shot context bundle for a ticket or a PR. Exactly one of "
            "``linear_issue_id`` or ``(repo, pr_number)`` is required. "
            "Returns ``{linear_issue_id, repo, pr_number, claim, links, "
            "recent_progress, recent_learnings, recent_evidence, "
            "open_questions_count}``. PR-only call resolves the linked "
            "ticket via ``agent_workbench.link``. "
            "Evidence + PR-scope only populate when ``(repo, pr_number)`` "
            "is in scope."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("get_context")
    async def get_context(
        linear_issue_id: str | None = None,
        repo: str | None = None,
        pr_number: int | None = None,
        include_progress_limit: ProgressLimitInt = _DEFAULT_PROGRESS_LIMIT,
        include_learnings_limit: SmallLimitInt = _DEFAULT_RECENT_LEARNINGS,
        include_evidence_limit: SmallLimitInt = _DEFAULT_RECENT_EVIDENCE,
    ) -> dict[str, Any]:
        # Scope validation: exactly one of (linear_issue_id) or (repo, pr_number).
        has_ticket = linear_issue_id is not None
        has_pr = repo is not None and pr_number is not None
        if has_ticket == has_pr:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=(
                    "get_context requires exactly one scope: either "
                    "``linear_issue_id`` OR ``(repo, pr_number)``."
                ),
            )
        if (repo is not None) != (pr_number is not None):
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``repo`` and ``pr_number`` must be supplied together.",
            )

        orch_pool = await _check_orchestrator_pool()
        wb_pool = await _check_workbench_pool()
        link_repo = LinkRepo(wb_pool)

        # PR-only path: resolve linked ticket via agent_workbench.link.
        if has_pr:
            assert repo is not None and pr_number is not None  # noqa: S101
            pr_link = await link_repo.get_pr(repo, pr_number)
            if pr_link is not None:
                linear_issue_id = pr_link.linear_issue_id

        # If we still have no ticket id (PR scope w/o link), surface
        # PR-only context.
        ticket_payload: dict[str, Any] = {}
        if linear_issue_id is not None:
            claim_repo = TicketClaimRepository(orch_pool)
            progress_repo = TicketProgressRepository(orch_pool)
            question_repo = TicketQuestionRepository(orch_pool)
            claim = await claim_repo.get_active_for_issue(linear_issue_id)
            progress = await progress_repo.list_for_issue(
                linear_issue_id, limit=include_progress_limit
            )
            open_questions = await question_repo.list_open_for_issue(linear_issue_id)
            ticket_payload = {
                "claim": claim.model_dump(mode="json") if claim else None,
                "recent_progress": [p.model_dump(mode="json") for p in progress],
                "open_questions_count": len(open_questions),
            }
            links_for_ticket = await link_repo.list_for_ticket(linear_issue_id)
        else:
            links_for_ticket = []
            ticket_payload = {
                "claim": None,
                "recent_progress": [],
                "open_questions_count": 0,
            }

        # Learnings: scope union -- ticket-scope rows and PR-scope rows.
        learning_repo = LearningRepo(wb_pool)
        recent_learnings: list[dict[str, Any]] = []
        if linear_issue_id is not None:
            items, _ = await learning_repo.list_for_ticket(
                linear_issue_id, limit=include_learnings_limit, offset=0
            )
            recent_learnings.extend(row.model_dump(mode="json") for row in items)
        if has_pr:
            assert repo is not None and pr_number is not None  # noqa: S101
            pr_items, _ = await learning_repo.list_for_pr(
                repo, pr_number, limit=include_learnings_limit, offset=0
            )
            # Dedup by id in case a row carries both scopes.
            seen = {row["id"] for row in recent_learnings}
            recent_learnings.extend(
                row.model_dump(mode="json") for row in pr_items if row.id not in seen
            )

        # Evidence: PR-scope only (via evidence_link.github_pr).
        recent_evidence: list[dict[str, Any]] = []
        if has_pr:
            assert repo is not None and pr_number is not None  # noqa: S101
            evidence_repo = EvidenceRepo(wb_pool)
            ev_items, _ = await evidence_repo.list(
                repo=repo,
                pr_number=pr_number,
                kind=None,
                agent_id=None,
                limit=include_evidence_limit,
                offset=0,
            )
            recent_evidence = [e.model_dump(mode="json") for e in ev_items]

        return {
            "linear_issue_id": linear_issue_id,
            "repo": repo,
            "pr_number": pr_number,
            "claim": ticket_payload["claim"],
            "links": [row.model_dump(mode="json") for row in links_for_ticket],
            "recent_progress": ticket_payload["recent_progress"],
            "recent_learnings": recent_learnings,
            "recent_evidence": recent_evidence,
            "open_questions_count": ticket_payload["open_questions_count"],
        }

    # ------------------------------------------------------------------
    # 6. link  (merges link_repo + link_pr_ticket)
    # ------------------------------------------------------------------

    @mcp.tool(
        name="link",
        description=(
            "UPSERT a (linear_issue_id, repo, [pr_number]) link row. "
            "Idempotent. ``pr_number=None`` is the ticket<->repo case "
            "(replaces legacy ``link_repo``); a non-null ``pr_number`` is "
            "the PR linkage case (replaces legacy ``link_pr_ticket``). "
            "Returns the persisted Link."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("link")
    async def link(
        linear_issue_id: str,
        repo: str,
        pr_number: int | None = None,
        title: str | None = None,
        branch: str | None = None,
        base_branch: str = "main",
        pr_url: str | None = None,
        pr_state: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pool = await _check_workbench_pool()
        ctx = authorize_write_or_raise()
        input_ = LinkInput(
            linear_issue_id=linear_issue_id,
            repo=repo,
            pr_number=pr_number,
            title=title,
            branch=branch,
            base_branch=base_branch,
            pr_url=pr_url,
            pr_state=pr_state,
            metadata=metadata or {},
        )
        repo_ = LinkRepo(pool)
        row = await repo_.upsert(input_, created_by=ctx.get("email"))
        return row.model_dump(mode="json")

    # ------------------------------------------------------------------
    # 7. record_learning
    # ------------------------------------------------------------------

    @mcp.tool(
        name="record_learning",
        description=(
            "Persist a learning row. At least one of "
            "``(linear_issue_id, repo, pr_number)`` is required (DB CHECK "
            "constraint). ``pr_number`` requires ``repo``. ``kind`` in "
            "{root_cause, pattern, surprise, gotcha, decision, reference}. "
            "``severity`` in {info, warn, blocker}. Body and title feed a "
            "tsvector (title weight A, body weight B) used by "
            "``search_learnings``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("record_learning")
    async def record_learning(
        body: str,
        kind: LearningKind,
        linear_issue_id: str | None = None,
        repo: str | None = None,
        pr_number: int | None = None,
        title: str | None = None,
        severity: LearningSeverity = "info",
        tags: list[str] | None = None,
        related_evidence_ids: list[str] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        pool = await _check_workbench_pool()
        ctx = authorize_write_or_raise()
        if not body.strip():
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``body`` must be non-empty.",
            )
        try:
            input_ = RecordLearningInput(
                body=body,
                kind=kind,
                linear_issue_id=linear_issue_id,
                repo=repo,
                pr_number=pr_number,
                title=title,
                severity=severity,
                tags=tags or [],
                related_evidence_ids=related_evidence_ids or [],
                agent_id=agent_id or str(ctx.get("user_id", "")),
            )
        except ValueError as exc:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=str(exc),
            ) from exc
        repo_ = LearningRepo(pool)
        learning = await repo_.insert(input_, created_by=ctx.get("email"))
        return learning.model_dump(mode="json")

    # ------------------------------------------------------------------
    # 8. search_learnings
    # ------------------------------------------------------------------

    @mcp.tool(
        name="search_learnings",
        description=(
            "Search learnings. With ``query`` set, results rank by "
            "Postgres ``ts_rank_cd`` and the response carries "
            "``ranked_by='ts_rank'``. Without a query, the response is a "
            "recency scan with ``ranked_by='recency'``. Filters compose: "
            "scope (linear_issue_id / repo / pr_number), ``kind``, "
            "``agent_id``, ``tags_any`` / ``tags_all``, ``since``. "
            "Replaces ``search_ticket_learnings`` + ``search_learnings`` + "
            "``list_learnings_for_pr``."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("search_learnings")
    async def search_learnings(
        query: str | None = None,
        linear_issue_id: str | None = None,
        repo: str | None = None,
        pr_number: int | None = None,
        kind: LearningKind | None = None,
        agent_id: str | None = None,
        tags_any: list[str] | None = None,
        tags_all: list[str] | None = None,
        limit: LimitInt = 25,
        offset: OffsetInt = 0,
    ) -> dict[str, Any]:
        pool = await _check_workbench_pool()
        try:
            q = SearchLearningsInput(
                query=query,
                linear_issue_id=linear_issue_id,
                repo=repo,
                pr_number=pr_number,
                kind=kind,
                agent_id=agent_id,
                tags_any=tags_any or [],
                tags_all=tags_all or [],
                limit=limit,
                offset=offset,
            )
        except ValueError as exc:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=str(exc),
            ) from exc
        learn_repo = LearningRepo(pool)
        items, total, ranked_by = await learn_repo.search(q)
        next_offset = (offset + len(items)) if (offset + len(items)) < total else None
        return {
            "items": [row.model_dump(mode="json") for row in items],
            "total": total,
            "next_offset": next_offset,
            "ranked_by": ranked_by,
        }

    # ------------------------------------------------------------------
    # 9. upload_evidence
    # ------------------------------------------------------------------

    @mcp.tool(
        name="upload_evidence",
        description=(
            "Upload a base64-encoded artifact to R2 and record metadata on "
            "``agent_workbench.evidence``. Decoded size is capped at "
            "``AGENT_WORKBENCH_MAX_UPLOAD_BYTES`` (25 MB default). "
            "Required: ``agent_id``, ``kind``, ``filename``, "
            "``content_base64``, ``content_type``. ``repo`` + ``pr_number`` "
            "together attach a ``github_pr`` link; omit both for unscoped "
            "evidence. Providing only one of them is ``invalid_input``. "
            "When ``public=False`` the object is private -- use "
            "``get_evidence`` for a short-lived presigned GET and "
            "``player_url``. Renderable previews: WebM, MP4, PNG, JPEG, "
            "WebP. WebM is accepted as-is (transcode is a later step); "
            "uploading MP4 is not required for preview."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("upload_evidence")
    async def upload_evidence(
        agent_id: str,
        kind: EvidenceKind,
        filename: str,
        content_base64: str,
        content_type: str,
        repo: str | None = None,
        pr_number: int | None = None,
        title: str | None = None,
        description: str | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        public: bool = False,
    ) -> dict[str, Any]:
        pool = await _check_workbench_pool()
        ctx = authorize_write_or_raise()
        repo_value = repo.strip() if isinstance(repo, str) else repo
        has_repo = bool(repo_value)
        has_pr = pr_number is not None
        if has_repo != has_pr:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=(
                    "repo and pr_number must be provided together to attach "
                    "a github_pr link (omit both for unscoped evidence)."
                ),
            )
        if has_pr and pr_number is not None and pr_number < 1:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="pr_number must be >= 1.",
            )
        if has_repo:
            try:
                _validate_repo(repo_value)
            except ValueError as exc:
                raise MCPToolError(
                    category="client",
                    code="invalid_input",
                    message=str(exc),
                ) from exc
            assert repo_value is not None  # noqa: S101
            await _assert_repo_writable(repo_value)
        normalized_content_type = normalize_evidence_content_type(content_type, filename)
        enriched_metadata = renderable_media_metadata(
            filename=filename,
            content_type=normalized_content_type,
            kind=kind,
            metadata=metadata or {},
        )
        evidence_id = new_evidence_id()
        try:
            input_ = EvidenceInput(
                id=evidence_id,
                agent_id=agent_id,
                kind=kind,
                title=title,
                description=description,
                filename=filename,
                content_type=normalized_content_type,
                tags=tags or [],
                metadata=enriched_metadata,
            )
        except ValueError as exc:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=str(exc),
            ) from exc
        storage = _storage()
        outcome = await storage.upload_base64_for_evidence(
            evidence_id=evidence_id,
            filename=input_.filename,
            content_b64=content_base64,
            content_type=input_.content_type,
            public=public,
        )
        evidence_repo = EvidenceRepo(pool)
        row = await evidence_repo.insert(
            input_,
            r2_key=outcome.r2_key,
            public_url=outcome.public_url,
            size_bytes=outcome.size_bytes,
            checksum_sha256=outcome.checksum_sha256,
            created_by=ctx.get("email"),
            evidence_id=evidence_id,
        )
        if has_repo and has_pr:
            assert repo_value is not None and pr_number is not None  # noqa: S101
            await evidence_repo.attach_link(
                row.id,
                kind="github_pr",
                repo=repo_value,
                pr_number=pr_number,
            )
            await _maybe_refresh_comment(
                kind="github_pr",
                repo=repo_value,
                pr_number=pr_number,
                issue_number=None,
            )
        await _maybe_enqueue_transcode(row.content_type, row.id, evidence_repo)
        return row.model_dump(mode="json")

    # ------------------------------------------------------------------
    # 10. list_evidence
    # ------------------------------------------------------------------

    @mcp.tool(
        name="list_evidence",
        description=(
            "Page through evidence rows. Filter by GitHub scope "
            "(``repo`` + ``pr_number`` / ``issue_number`` / ``branch``) "
            "or list unscoped rows for one ``agent_id``. Unscoped lists "
            "require ``agent_id``. Optional ``kind`` filter. Returns "
            "``{items, total, next_offset}``."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("list_evidence")
    async def list_evidence(
        repo: str | None = None,
        pr_number: int | None = None,
        issue_number: int | None = None,
        branch: str | None = None,
        kind: EvidenceKind | None = None,
        agent_id: str | None = None,
        tags_any: list[str] | None = None,  # noqa: ARG001 -- wire compat
        limit: LimitInt = 50,
        offset: OffsetInt = 0,
    ) -> dict[str, Any]:
        pool = await _check_workbench_pool()
        repo_value = repo.strip() if isinstance(repo, str) and repo.strip() else None
        branch_value = branch.strip() if isinstance(branch, str) and branch.strip() else None
        scoped = any(
            value is not None for value in (repo_value, pr_number, issue_number, branch_value)
        )
        if not scoped and not agent_id:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=(
                    "list_evidence requires a GitHub scope (repo, pr_number, "
                    "issue_number, or branch) or agent_id."
                ),
            )
        evidence_repo = EvidenceRepo(pool)
        items, total = await evidence_repo.list(
            repo=repo_value,
            pr_number=pr_number,
            issue_number=issue_number,
            branch=branch_value,
            kind=kind,
            agent_id=agent_id,
            limit=limit,
            offset=offset,
        )
        next_offset = (offset + len(items)) if (offset + len(items)) < total else None
        return {
            "items": [e.model_dump(mode="json") for e in items],
            "total": total,
            "next_offset": next_offset,
        }

    # ------------------------------------------------------------------
    # 11. get_evidence
    # ------------------------------------------------------------------

    @mcp.tool(
        name="get_evidence",
        description=(
            "Fetch one evidence row plus ``player_url`` "
            "(`{FRONTEND_PUBLIC_URL}/evidence/{id}`), ``attachments`` "
            "(github_pr / github_issue / github_branch links), and the "
            "``transcode`` block from server-written metadata. When "
            "``public_url IS NULL`` the row also carries a "
            "``presigned_url`` valid for ``presign_seconds`` (default 600, "
            "max 3600) for the raw download. 404 surfaces as "
            "``error.code=not_found``. Renderable: WebM, MP4, PNG, JPEG, "
            "WebP -- WebM does not need to be converted to MP4 first."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("get_evidence")
    async def get_evidence(
        evidence_id: str,
        presign_seconds: PresignInt = _DEFAULT_PRESIGN_SECONDS,
    ) -> dict[str, Any]:
        pool = await _check_workbench_pool()
        evidence_repo = EvidenceRepo(pool)
        row = await evidence_repo.get(evidence_id)
        if row is None:
            raise MCPToolError(
                category="client",
                code="not_found",
                message=f"No evidence row with id={evidence_id}.",
            )
        row = await _maybe_reenqueue_pending_transcode(row, evidence_repo)
        payload = row.model_dump(mode="json")
        payload["player_url"] = evidence_player_url(row.id)
        links = await evidence_repo.list_links(row.id)
        payload["attachments"] = [link.model_dump(mode="json") for link in links]
        metadata = row.metadata if isinstance(row.metadata, dict) else {}
        transcode = metadata.get("transcode")
        payload["transcode"] = transcode if isinstance(transcode, dict) else None
        if row.public_url is None or is_private_r2_api_url(row.public_url):
            try:
                payload["presigned_url"] = await _storage().presign_get(
                    row.r2_key, ttl_seconds=presign_seconds
                )
                payload["presigned_url_ttl_seconds"] = presign_seconds
            except Exception as exc:  # noqa: BLE001 -- log and continue
                logger.warning(
                    "agent_workbench_mcp.presign_failed",
                    evidence_id=evidence_id,
                    r2_key=row.r2_key,
                    error=str(exc),
                    error_type=type(exc).__name__,
                )
                payload["presigned_url"] = None
                payload["presigned_url_error"] = "presign_failed"
        return payload

    # ------------------------------------------------------------------
    # 11b. create_evidence_upload / complete_evidence_upload
    # ------------------------------------------------------------------

    @mcp.tool(
        name="create_evidence_upload",
        description=(
            "Start a large-file upload (up to "
            "``AGENT_WORKBENCH_MAX_PRESIGN_BYTES``, 100 MB default). "
            "Inserts a ``status=pending`` row and returns a short-lived "
            "presigned POST (``upload_url`` + ``upload_fields``) with a "
            "content-length-range cap. POST the raw bytes as multipart "
            "form fields, then call ``complete_evidence_upload``. "
            "Required: ``agent_id``, ``kind``, ``filename``, "
            "``content_type``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("create_evidence_upload")
    async def create_evidence_upload(
        agent_id: str,
        kind: EvidenceKind,
        filename: str,
        content_type: str,
        title: str | None = None,
        description: str | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pool = await _check_workbench_pool()
        ctx = authorize_write_or_raise()
        normalized_content_type = normalize_evidence_content_type(content_type, filename)
        enriched_metadata = renderable_media_metadata(
            filename=filename,
            content_type=normalized_content_type,
            kind=kind,
            metadata=metadata or {},
        )
        evidence_id = new_evidence_id()
        r2_key = build_evidence_key(evidence_id, filename)
        try:
            input_ = EvidenceInput(
                id=evidence_id,
                agent_id=agent_id,
                kind=kind,
                status="pending",
                title=title,
                description=description,
                filename=filename,
                content_type=normalized_content_type,
                tags=tags or [],
                metadata=enriched_metadata,
            )
        except ValueError as exc:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=str(exc),
            ) from exc
        evidence_repo = EvidenceRepo(pool)
        row = await evidence_repo.insert(
            input_,
            r2_key=r2_key,
            public_url=None,
            size_bytes=0,
            checksum_sha256=_PENDING_CHECKSUM,
            created_by=ctx.get("email"),
            evidence_id=evidence_id,
            status="pending",
        )
        max_bytes = get_agent_workbench_settings().max_presign_bytes
        posted = await _storage().presign_post(
            r2_key,
            _UPLOAD_PRESIGN_SECONDS,
            content_type=normalized_content_type,
            max_bytes=max_bytes,
        )
        expires_at = datetime.now(UTC) + timedelta(seconds=_UPLOAD_PRESIGN_SECONDS)
        payload = row.model_dump(mode="json")
        payload["upload_url"] = posted["url"]
        payload["upload_fields"] = posted["fields"]
        payload["upload_method"] = "POST"
        payload["expires_at"] = expires_at.isoformat()
        payload["max_bytes"] = max_bytes
        return payload

    @mcp.tool(
        name="complete_evidence_upload",
        description=(
            "Finish a ``create_evidence_upload`` session. HEADs the R2 "
            "object, enforces the 100 MB cap, checks renderable magic "
            "bytes, sets ``status=ready``, and enqueues WebM→MP4 "
            "transcode when applicable."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("complete_evidence_upload")
    async def complete_evidence_upload(evidence_id: str) -> dict[str, Any]:
        pool = await _check_workbench_pool()
        ctx = authorize_write_or_raise()
        evidence_repo = EvidenceRepo(pool)
        row = await evidence_repo.get(evidence_id)
        if row is None:
            raise MCPToolError(
                category="client",
                code="not_found",
                message=f"No evidence row with id={evidence_id}.",
            )
        _assert_owns_evidence(row, ctx)
        if row.status == "ready":
            await _maybe_enqueue_transcode(row.content_type, row.id, evidence_repo)
            payload = row.model_dump(mode="json")
            payload["player_url"] = evidence_player_url(row.id)
            return payload
        if row.status != "pending":
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=f"Evidence {evidence_id} is {row.status}, not pending.",
            )
        storage = _storage()
        try:
            head = await storage.head(row.r2_key)
        except Exception as exc:  # noqa: BLE001
            raise MCPToolError(
                category="client",
                code="upload_incomplete",
                message="Object not found in storage; POST the bytes and retry.",
            ) from exc
        max_bytes = get_agent_workbench_settings().max_presign_bytes
        if head.size_bytes > max_bytes:
            await _reject_pending_upload(
                evidence_repo,
                storage,
                row,
                error="payload_too_large",
            )
            raise MCPToolError(
                category="client",
                code="payload_too_large",
                message=(
                    f"Uploaded object {head.size_bytes} bytes exceeds the "
                    f"{max_bytes}-byte presign cap."
                ),
                details={"max_bytes": max_bytes, "actual_bytes": head.size_bytes},
            )
        try:
            data = await storage.download(row.r2_key)
        except Exception as exc:  # noqa: BLE001
            raise MCPToolError(
                category="client",
                code="upload_incomplete",
                message="Object not found in storage; POST the bytes and retry.",
            ) from exc
        if len(data) > max_bytes:
            await _reject_pending_upload(
                evidence_repo,
                storage,
                row,
                error="payload_too_large",
            )
            raise MCPToolError(
                category="client",
                code="payload_too_large",
                message=(
                    f"Uploaded object {len(data)} bytes exceeds the {max_bytes}-byte presign cap."
                ),
                details={"max_bytes": max_bytes, "actual_bytes": len(data)},
            )
        try:
            validate_renderable_media_bytes(
                data,
                content_type=row.content_type,
                filename=row.filename,
            )
        except MCPToolError:
            await _reject_pending_upload(
                evidence_repo,
                storage,
                row,
                error="invalid_media",
            )
            raise
        checksum = hashlib.sha256(data).hexdigest()
        current = await evidence_repo.get(evidence_id)
        if current is not None and current.status == "ready":
            await _maybe_enqueue_transcode(current.content_type, current.id, evidence_repo)
            payload = current.model_dump(mode="json")
            payload["player_url"] = evidence_player_url(current.id)
            return payload
        # Checksum-scoped key: a losing racer with different bytes cannot
        # overwrite the winner's committed object. Delete staging only
        # after mark_ready wins so a crash can still HEAD the presigned
        # object.
        locked_key = committed_evidence_key(row.id, row.filename, checksum=checksum)
        await storage.upload_bytes(
            key=locked_key,
            data=data,
            content_type=row.content_type,
            public=False,
        )
        ready = await evidence_repo.mark_ready(
            row.id,
            size_bytes=len(data),
            checksum_sha256=checksum,
            content_type=row.content_type,
            r2_key=locked_key,
        )
        if ready is None:
            current = await evidence_repo.get(evidence_id)
            if current is not None and current.status == "ready":
                if current.r2_key != locked_key:
                    try:
                        await storage.delete(locked_key)
                    except Exception as exc:  # noqa: BLE001 -- loser cleanup
                        logger.warning(
                            "agent_workbench_mcp.loser_commit_cleanup_failed",
                            evidence_id=evidence_id,
                            r2_key=locked_key,
                            error=str(exc),
                            error_type=type(exc).__name__,
                        )
                await _maybe_enqueue_transcode(current.content_type, current.id, evidence_repo)
                payload = current.model_dump(mode="json")
                payload["player_url"] = evidence_player_url(current.id)
                return payload
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=f"Evidence {evidence_id} is no longer pending.",
            )
        await storage.delete(row.r2_key)
        await _maybe_enqueue_transcode(ready.content_type, ready.id, evidence_repo)
        payload = ready.model_dump(mode="json")
        payload["player_url"] = evidence_player_url(ready.id)
        return payload

    # ------------------------------------------------------------------
    # 11c. attach_evidence / detach_evidence
    # ------------------------------------------------------------------

    @mcp.tool(
        name="attach_evidence",
        description=(
            "Attach an evidence blob to a GitHub target. ``kind`` is "
            "``github_pr`` (needs ``pr_number``), ``github_issue`` "
            "(needs ``issue_number``), or ``github_branch`` (needs "
            "``branch``). Idempotent. Issue/PR attaches refresh the "
            "sticky GitHub comment (best-effort)."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("attach_evidence")
    async def attach_evidence(
        evidence_id: str,
        kind: EvidenceLinkKind,
        repo: str,
        pr_number: int | None = None,
        issue_number: int | None = None,
        branch: str | None = None,
    ) -> dict[str, Any]:
        pool = await _check_workbench_pool()
        ctx = authorize_write_or_raise()
        try:
            _validate_repo(repo)
        except ValueError as exc:
            raise MCPToolError(category="client", code="invalid_input", message=str(exc)) from exc
        await _assert_repo_writable(repo)
        evidence_repo = EvidenceRepo(pool)
        row = await evidence_repo.get(evidence_id)
        if row is None:
            raise MCPToolError(
                category="client",
                code="not_found",
                message=f"No evidence row with id={evidence_id}.",
            )
        _assert_owns_evidence(row, ctx)
        if row.status != "ready":
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=f"Evidence {evidence_id} is {row.status}, not ready.",
            )
        try:
            link = await evidence_repo.attach_link(
                evidence_id,
                kind=kind,
                repo=repo,
                pr_number=pr_number,
                issue_number=issue_number,
                branch=branch,
            )
        except ValueError as exc:
            raise MCPToolError(category="client", code="invalid_input", message=str(exc)) from exc
        await _maybe_refresh_comment(
            kind=kind, repo=repo, pr_number=pr_number, issue_number=issue_number
        )
        return link.model_dump(mode="json")

    @mcp.tool(
        name="detach_evidence",
        description=(
            "Remove one GitHub attachment from an evidence blob. "
            "Rebuilds the sticky comment from remaining links."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("detach_evidence")
    async def detach_evidence(
        evidence_id: str,
        kind: EvidenceLinkKind,
        repo: str,
        pr_number: int | None = None,
        issue_number: int | None = None,
        branch: str | None = None,
    ) -> dict[str, Any]:
        pool = await _check_workbench_pool()
        ctx = authorize_write_or_raise()
        evidence_repo = EvidenceRepo(pool)
        row = await evidence_repo.get(evidence_id)
        if row is None:
            raise MCPToolError(
                category="client",
                code="not_found",
                message=f"No evidence row with id={evidence_id}.",
            )
        _assert_owns_evidence(row, ctx)
        try:
            deleted = await evidence_repo.detach_link(
                evidence_id,
                kind=kind,
                repo=repo,
                pr_number=pr_number,
                issue_number=issue_number,
                branch=branch,
            )
        except ValueError as exc:
            raise MCPToolError(category="client", code="invalid_input", message=str(exc)) from exc
        if deleted:
            await _maybe_refresh_comment(
                kind=kind, repo=repo, pr_number=pr_number, issue_number=issue_number
            )
        return {"detached": deleted, "evidence_id": evidence_id, "kind": kind}

    # ------------------------------------------------------------------
    # 12. ask_user (renamed from ask_user_question)
    # ------------------------------------------------------------------

    @mcp.tool(
        name="ask_user",
        description=(
            "Synchronous, indefinite-blocking call that posts a Slack "
            "prompt to the Linear assignee and waits for the human's "
            "answer. Connection is kept alive by MCP progress "
            "notifications. Returns ``{answer, answered_at, answered_by}``. "
            "When MCP_LONG_POLL_DISABLED=true, returns ``{question_id, "
            "wait_with: 'wait_for_answer'}`` immediately so callers can "
            "poll via ``wait_for_answer``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("ask_user")
    async def ask_user(  # type: ignore[no-untyped-def]
        linear_issue_id: str,
        prompt: str,
        ctx: Context | None = None,
        claim_token: str | None = None,
        options: list[str] | None = None,
        slack_user_email: str | None = None,
    ) -> dict[str, Any]:
        pool = await _check_orchestrator_pool()
        auth_ctx = authorize_write_or_raise()
        if not prompt.strip():
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``prompt`` must be non-empty.",
            )
        repo = TicketQuestionRepository(pool)
        question_id = str(uuid.uuid4())
        await repo.create(
            question_id=question_id,
            claim_token=claim_token,
            linear_issue_id=linear_issue_id,
            asker_user_id=str(auth_ctx["user_id"]),
            prompt=prompt,
            options=list(options) if options else None,
        )
        recipient_email = slack_user_email or await legacy_orch._resolve_assignee_email(
            linear_issue_id
        )
        deps = legacy_orch._get_fanout_deps()
        slack_message_ts: str | None = None
        if deps.slack_client is not None and recipient_email:
            try:
                slack_message_ts = await legacy_orch._post_question_to_slack(
                    slack_client=deps.slack_client,
                    assignee_email=recipient_email,
                    ticket_id=linear_issue_id,
                    question_id=question_id,
                    prompt=prompt,
                    options=options,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "agent_workbench_mcp.ask_user_slack_failed",
                    question_id=question_id,
                    error=f"{type(exc).__name__}: {exc}",
                )
        else:
            reason = "no_slack_client" if deps.slack_client is None else "no_recipient_email"
            logger.warning(
                "agent_workbench_mcp.ask_user_slack_skipped",
                reason=reason,
                question_id=question_id,
                linear_issue_id=linear_issue_id,
                email=recipient_email,
            )
        if slack_message_ts:
            await repo.set_slack_message_ts(question_id, slack_message_ts)

        if legacy_orch._long_poll_disabled():
            return {
                "question_id": question_id,
                "wait_with": "wait_for_answer",
            }
        return await legacy_orch._block_until_answered(
            question_id=question_id,
            ctx=ctx,
            repo=repo,
            timeout_seconds=None,
        )

    # ------------------------------------------------------------------
    # 13. wait_for_answer
    # ------------------------------------------------------------------

    @mcp.tool(
        name="wait_for_answer",
        description=(
            "Bounded-wait companion to ``ask_user``. Re-binds to an "
            "existing ``question_id`` and either returns the cached "
            "answer (idempotent), waits up to ``max_wait_seconds`` for a "
            "fresh answer, or returns ``{status: 'timeout'}`` on expiry."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("wait_for_answer")
    async def wait_for_answer(  # type: ignore[no-untyped-def]
        question_id: str,
        ctx: Context | None = None,
        max_wait_seconds: int = 1800,
    ) -> dict[str, Any]:
        pool = await _check_orchestrator_pool()
        authorize_write_or_raise()
        if max_wait_seconds <= 0:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``max_wait_seconds`` must be > 0.",
            )
        repo = TicketQuestionRepository(pool)
        existing = await repo.get(question_id)
        if existing is None:
            raise MCPToolError(
                category="client",
                code="not_found",
                message=f"No question with question_id={question_id}.",
            )
        if existing.answered_at is not None and existing.answer is not None:
            return {
                "answer": existing.answer,
                "answered_at": existing.answered_at.isoformat(),
                "answered_by": str(existing.answered_by_user_id or ""),
            }
        return await legacy_orch._block_until_answered(
            question_id=question_id,
            ctx=ctx,
            repo=repo,
            timeout_seconds=max_wait_seconds,
        )

    # ------------------------------------------------------------------
    # 14. ask_company_brain
    # ------------------------------------------------------------------

    @mcp.tool(
        name="ask_company_brain",
        description=(
            "Ask Neura organizational knowledge a question. Use for "
            "company context, people, decisions, history, and 'how we do X'. "
            "Do not use for ticket claim, evidence, or code search. Prefer "
            "query_company_knowledge when you only need retrieval."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("ask_company_brain")
    async def ask_company_brain(
        question: str,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        return await CompanyAgentClient().ask(question, session_id=session_id)

    # ------------------------------------------------------------------
    # 15. search_company_knowledge
    # ------------------------------------------------------------------

    @mcp.tool(
        name="search_company_knowledge",
        description=(
            "Keyword search over organizational knowledge pages. Returns "
            "titles, slugs, and snippets."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("search_company_knowledge")
    async def search_company_knowledge(
        query: str,
        limit: SmallLimitInt = 10,
    ) -> dict[str, Any]:
        return await KnowledgeStoreClient().search(query, limit=limit)

    # ------------------------------------------------------------------
    # 16. query_company_knowledge
    # ------------------------------------------------------------------

    @mcp.tool(
        name="query_company_knowledge",
        description=(
            "Hybrid question answering over organizational knowledge. "
            "Prefer this for 'what do we know about X'; use "
            "ask_company_brain when the question needs synthesis or judgment."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("query_company_knowledge")
    async def query_company_knowledge(question: str) -> dict[str, Any]:
        return await KnowledgeStoreClient().query(question)

    # ------------------------------------------------------------------
    # 17. get_company_page
    # ------------------------------------------------------------------

    @mcp.tool(
        name="get_company_page",
        description=(
            "Fetch one organizational knowledge page by slug returned from search or query."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("get_company_page")
    async def get_company_page(slug: str) -> dict[str, Any]:
        return await KnowledgeStoreClient().get_page(slug)

    return mcp


# ---------------------------------------------------------------------------
# Public registration entrypoint
# ---------------------------------------------------------------------------


def register_agent_workbench_mcp(app: FastAPI) -> FastMCP:
    """Wire the consolidated agent-workbench MCP server onto ``app``.

    Side effects mirror the legacy ``register_*_mcp`` helpers: mounts the
    Streamable-HTTP sub-app behind bearer auth, registers health / ready /
    setup routes, and chains the FastMCP session manager into the FastAPI
    lifespan via ``app.state.mcp_session_starters``.
    """
    mcp = _build_mcp()
    tool_count = len(mcp._tool_manager.list_tools())  # type: ignore[attr-defined]

    @app.get(f"{_MOUNT_PATH}/health", include_in_schema=False)
    async def agent_workbench_mcp_health(request: Request) -> Response:
        if not await check_bearer_token(request.scope, log_event=_LOG_EVENT, log=_module_logger):
            return await unauthorized_response(
                request.scope,
                log_event=_LOG_EVENT,
                realm=_AUTH_REALM,
                log=_module_logger,
            )
        snapshot = await _build_health_snapshot(tool_count)
        return JSONResponse(snapshot)

    @app.get(f"{_MOUNT_PATH}/ready", include_in_schema=False)
    async def agent_workbench_mcp_ready(request: Request) -> Response:
        if not await check_bearer_token(request.scope, log_event=_LOG_EVENT, log=_module_logger):
            return await unauthorized_response(
                request.scope,
                log_event=_LOG_EVENT,
                realm=_AUTH_REALM,
                log=_module_logger,
            )
        snapshot = await _build_health_snapshot(tool_count)
        status_code = 200 if snapshot["status"] == "healthy" else 503
        return JSONResponse(snapshot, status_code=status_code)

    @app.get(
        f"{_MOUNT_PATH}/setup",
        response_class=PlainTextResponse,
        include_in_schema=False,
    )
    def agent_workbench_mcp_public_setup() -> Response:
        return _public_setup_response()

    @app.get(
        "/.well-known/mcp/agent-workbench",
        response_class=PlainTextResponse,
        include_in_schema=False,
    )
    def agent_workbench_mcp_public_setup_well_known() -> Response:
        return _public_setup_response()

    mcp_app = mcp.streamable_http_app()
    guarded = BearerAuthASGIMiddleware(
        mcp_app,
        log_event=_LOG_EVENT,
        realm=_AUTH_REALM,
        log=_module_logger,
    )
    app.mount(_MOUNT_PATH, guarded)

    starters = getattr(app.state, "mcp_session_starters", [])
    starters.append(mcp.session_manager.run)
    app.state.mcp_session_starters = starters

    # Pool close is idempotent -- both legacy pools register their own
    # shutdown handlers; we add another for belt-and-suspenders against
    # a mount ordering change.
    @app.on_event("shutdown")
    async def _close_workbench_pools() -> None:
        await close_workbench_pool()
        await close_orchestrator_pool()

    logger.info(
        "agent_workbench_mcp.registered",
        mount_path=_MOUNT_PATH,
        transport="streamable_http",
        tool_count=tool_count,
    )
    return mcp


# ---------------------------------------------------------------------------
# Health snapshot
# ---------------------------------------------------------------------------


async def _build_health_snapshot(tool_count: int) -> dict[str, Any]:
    """Aggregate readiness checks for both backing pools."""
    orch_check = await _check_pool_status(
        "orchestrator", get_orchestrator_pool, orchestrator_pool_status
    )
    wb_check = await _check_pool_status("workbench", get_workbench_pool, _workbench_pool_status)
    overall = (
        "healthy"
        if orch_check["status"] == "healthy" and wb_check["status"] == "healthy"
        else "degraded"
    )
    return {
        "status": overall,
        "checks": {
            "orchestrator_pool": orch_check,
            "workbench_pool": wb_check,
        },
        "transport": "streamable_http",
        "tool_count": tool_count,
        "checked_at": now_iso(),
    }


async def _workbench_pool_status() -> dict[str, Any]:
    """Wrapper so the call signature matches the orchestrator helper."""
    from neura.agent_workbench.pool import pool_status as wb_status

    return await wb_status()  # type: ignore[return-value]


async def _check_pool_status(
    label: str,
    get_pool_fn: Any,
    status_fn: Any,
) -> dict[str, Any]:
    """SELECT 1 with a 2s timeout, plus a pool-state snapshot."""
    import asyncio

    try:
        pool = await get_pool_fn()
    except (AgentOrchestratorNotConfiguredError, AgentWorkbenchNotConfiguredError) as exc:
        return {"status": "degraded", "pool_status": await status_fn(), "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 -- surface as degraded
        return {
            "status": "degraded",
            "pool_status": await status_fn(),
            "error": f"{type(exc).__name__}: {exc}",
        }
    is_closing = getattr(pool, "is_closing", None)
    if callable(is_closing) and is_closing():
        return {"status": "degraded", "pool_status": await status_fn(), "error": "pool is closing"}
    try:
        await asyncio.wait_for(pool.fetchval("SELECT 1"), timeout=2.0)
    except TimeoutError:
        return {
            "status": "degraded",
            "pool_status": await status_fn(),
            "error": "SELECT 1 exceeded 2.0s",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "degraded",
            "pool_status": await status_fn(),
            "error": f"{type(exc).__name__}: {exc}",
        }
    _ = label  # informational only -- the dict key already carries it
    return {"status": "healthy", "pool_status": await status_fn()}


# ---------------------------------------------------------------------------
# Setup doc loader
# ---------------------------------------------------------------------------


_SETUP_DOC_PATH = Path(__file__).resolve().parent / "docs" / "agent_workbench_setup.md"


def _load_setup_doc() -> tuple[str | None, str | None]:
    try:
        return _SETUP_DOC_PATH.read_text(encoding="utf-8"), None
    except FileNotFoundError:
        return None, "setup-doc file missing on disk"
    except Exception as exc:  # noqa: BLE001 -- startup resilience
        return None, f"{type(exc).__name__}: {exc}"


_SETUP_DOC, _SETUP_DOC_ERROR = _load_setup_doc()


def _public_setup_response() -> Response:
    if _SETUP_DOC is None:
        reason = _SETUP_DOC_ERROR or "unknown error"
        return PlainTextResponse(
            f"setup guide unavailable: {reason}",
            status_code=503,
            media_type="text/plain; charset=utf-8",
        )
    return PlainTextResponse(
        _SETUP_DOC,
        media_type="text/markdown; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300", "X-Robots-Tag": "noindex"},
    )


__all__ = ["register_agent_workbench_mcp"]
