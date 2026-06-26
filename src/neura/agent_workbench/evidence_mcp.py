"""``/mcp/pr-evidence`` — FastMCP server for PR ↔ Linear links + evidence uploads.

Mounted on the Neura FastAPI app at ``/mcp/pr-evidence`` over the
Streamable HTTP transport. Mirrors :mod:`neura.design_system.mcp_server`
for auth + observability + lifespan wiring (the
"Task group is not initialized" lesson — :meth:`mcp.session_manager.run`
MUST be entered on startup).

Tool surface (7 tools)
----------------------

Writes (per-user bearer required):

- ``link_pr_ticket(repo, pr_number, …)`` — UPSERT a (repo, pr_number) row.
- ``unlink_pr_ticket(repo, pr_number)`` — DELETE the row.
- ``upload_evidence(…, content_base64, …)`` — base64 → R2 PUT → DB insert.
- ``delete_evidence(evidence_id, delete_r2_object=True)`` — DB delete +
  best-effort R2 delete.

Reads (shared OR per-user bearer):

- ``get_pr_context(repo, pr_number)`` — pr_link + counts + 5 most recent
  evidence + 5 most recent learnings. The shape suits a SessionStart hook
  that needs a one-shot "what do I know about this PR" bootstrap.
- ``list_evidence(repo, pr_number, …)`` — filtered + paginated list.
- ``get_evidence(evidence_id, presign_seconds=600)`` — the row plus a
  short-lived presigned GET URL when ``public_url IS NULL`` (private bucket).

Auth
----

* Reads accept the shared ``API_AUTH_TOKEN`` or any active per-user token.
* Writes call :func:`authorize_write_or_raise` and reject the shared
  token — only per-user Better-Auth identities can mutate.
"""

from __future__ import annotations

import sys
from typing import Annotated, Any

import structlog
from fastapi import FastAPI, Request
from mcp.server.fastmcp import FastMCP
from pydantic import Field
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.types import Scope

from neura.agent_workbench.media import (
    normalize_evidence_content_type,
    renderable_media_metadata,
)
from neura.agent_workbench.models import (
    AgentLearning,
    EvidenceKind,
    PREvidence,
    PREvidenceInput,
    PRLink,
    PRLinkInput,
)
from neura.agent_workbench.pool import (
    AgentWorkbenchNotConfiguredError,
    close_pool,
    get_pool,
    pool_status,
)
from neura.agent_workbench.repositories import (
    AgentLearningRepo,
    PREvidenceRepo,
    PRLinkRepo,
)
from neura.agent_workbench.storage import (
    AgentWorkbenchStorage,
    build_storage_from_settings,
    is_private_r2_api_url,
)
from neura.config import get_settings
from neura.server.mcp_auth import (
    BearerAuthASGIMiddleware,
    MCPToolError,
    authorize_write_or_raise,
    check_bearer_token,
    classify_bearer,
    instrumented,
    now_iso,
    unauthorized_response,
)

logger = structlog.get_logger(__name__)

_MOUNT_PATH = "/mcp/pr-evidence"
_LOG_EVENT = "pr_evidence_mcp"
_LOG_TOOL_EVENT = "pr_evidence_mcp.tool"
_AUTH_REALM = "neura-pr-evidence"
_CAP_READ = "read:pr_evidence"
_CAP_WRITE = "write:pr_evidence"


def _deprecated(new_tool_name: str) -> str:
    """Return the standard deprecation prefix tagging each legacy tool description."""
    return (
        f"[DEPRECATED -> /mcp/agent-workbench/{new_tool_name}] "
        f"This tool will be removed once telemetry shows no live traffic "
        f"(targeting ~4 weeks after the consolidated server ships). "
    )


# Cap on the presigned-GET ttl any client can request. One hour is the
# longest a single agent-driven debug loop should need a private URL;
# beyond that we'd rather force a fresh tool call so revoked rows can't
# leak via stale URLs.
_MAX_PRESIGN_SECONDS = 3600
_DEFAULT_PRESIGN_SECONDS = 600

# Number of recent rows returned by ``get_pr_context`` for each kind.
# Kept small because the tool is meant for "show me what we know in 1
# request" not for browsing — agents that need more iterate via
# ``list_evidence`` / ``list_learnings_for_pr``.
_RECENT_LIMIT = 5

# Hard cap on list_* pagination, matching the design-system pattern.
_MAX_LIMIT = 200

LimitInt = Annotated[int, Field(default=50, ge=1, le=_MAX_LIMIT)]
"""50 by default for paginated list tools; 1..200 inclusive."""

OffsetInt = Annotated[int, Field(default=0, ge=0)]
"""Non-negative offset."""

PresignInt = Annotated[
    int,
    Field(default=_DEFAULT_PRESIGN_SECONDS, ge=1, le=_MAX_PRESIGN_SECONDS),
]
"""Presigned-GET ttl in seconds, 1..3600."""


# ---------------------------------------------------------------------------
# Shared-module shims (re-resolve logger lazily for test monkeypatching)
# ---------------------------------------------------------------------------


def _module_logger() -> Any:
    """Re-resolve this module's ``logger`` attribute lazily.

    The shared mcp_auth helpers accept a callable so monkeypatching
    ``mcp_module.logger`` in unit tests still affects log lines emitted
    inside the middleware / decorator after the patch is installed.
    """
    return sys.modules[__name__].logger


def _tool(name: str) -> Any:
    """Per-tool instrumentation decorator (uses this server's log namespace)."""
    return instrumented(name, log_event=_LOG_TOOL_EVENT, log=_module_logger)


# ---------------------------------------------------------------------------
# Pool / storage circuit breaker
# ---------------------------------------------------------------------------


async def _check_pool_breaker() -> None:
    """Guard before any DB-touching tool. Raises ``external:db_*`` on failure.

    Returns silently when the pool is healthy. Raises
    :class:`MCPToolError` when the pool is unconfigured or already
    closing — so tools never block on a dead connection.
    """
    try:
        pool = await get_pool()
    except AgentWorkbenchNotConfiguredError as exc:
        raise MCPToolError(
            category="external",
            code="db_not_configured",
            message=(
                "AGENT_WORKBENCH_DATABASE_URL (and the DESIGN_SYSTEM_DATABASE_URL "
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


def _storage() -> AgentWorkbenchStorage:
    """Build the storage facade from the global :class:`Settings`.

    Built per call so a settings monkeypatch in a test is honored without
    a stale singleton. The underlying boto session is cheap to construct.
    """
    return build_storage_from_settings(get_settings())


# ---------------------------------------------------------------------------
# FastMCP build + tool registration
# ---------------------------------------------------------------------------


def _build_mcp() -> FastMCP:
    """Construct the FastMCP instance with all seven pr-evidence tools."""
    from mcp.server.transport_security import TransportSecuritySettings

    from neura.agent_workbench.config import get_agent_workbench_settings

    # FastMCP defaults to DNS-rebinding protection that only accepts
    # 127.0.0.1 / localhost / [::1] as Host. In production the request
    # arrives with Host: api.neura.abhirupghosh.com (or the Railway-generated
    # alias), so widen the allow-list via env-driven settings. See NEURA-541
    # for the misdirected-request symptom this avoids.
    allowed_hosts = list(get_agent_workbench_settings().mcp_allowed_hosts)
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
    )

    mcp = FastMCP(
        name="neura-pr-evidence",
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
    )

    # ------------------------------------------------------------------
    # link_pr_ticket
    # ------------------------------------------------------------------

    @mcp.tool(
        name="link_pr_ticket",
        description=(
            _deprecated("link") + "UPSERT a (repo, pr_number) → Linear-ticket linkage. Re-running "
            "with the same (repo, pr_number) updates the link without "
            "changing ``created_by``. Returns the persisted PRLink."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("link_pr_ticket")
    async def link_pr_ticket(
        repo: str,
        pr_number: int,
        linear_ticket_id: str | None = None,
        title: str | None = None,
        branch: str | None = None,
        base_branch: str = "main",
        pr_url: str | None = None,
        pr_state: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        ctx = authorize_write_or_raise()
        input_ = PRLinkInput(
            repo=repo,
            pr_number=pr_number,
            linear_ticket_id=linear_ticket_id,
            title=title,
            branch=branch,
            base_branch=base_branch,
            pr_url=pr_url,
            pr_state=pr_state,
            metadata=metadata or {},
        )
        repo_ = PRLinkRepo(await get_pool())
        link = await repo_.upsert(input_, created_by=ctx.get("email"))
        return link.model_dump(mode="json")

    # ------------------------------------------------------------------
    # unlink_pr_ticket
    # ------------------------------------------------------------------

    @mcp.tool(
        name="unlink_pr_ticket",
        description=(
            _deprecated("uv run neura workbench unlink (CLI)")
            + "Remove the linkage row for ``(repo, pr_number)``. Evidence and "
            "learnings recorded against the PR are NOT deleted — they live "
            "in their own tables and can be browsed even after unlink."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("unlink_pr_ticket")
    async def unlink_pr_ticket(
        repo: str,
        pr_number: int,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        authorize_write_or_raise()
        # Reuse PRLinkInput's validator for ``repo`` so the same regex
        # check applies to deletes — keeps the surface uniform.
        _ = PRLinkInput(repo=repo, pr_number=pr_number)
        repo_ = PRLinkRepo(await get_pool())
        deleted = await repo_.delete(repo, pr_number)
        return {"deleted": deleted}

    # ------------------------------------------------------------------
    # get_pr_context
    # ------------------------------------------------------------------

    @mcp.tool(
        name="get_pr_context",
        description=(
            _deprecated("get_context")
            + "One-shot context bundle for a PR: the link row (if any), total "
            "evidence + learning counts, and the 5 most recent of each "
            "ordered by ``created_at DESC``. Suitable for a SessionStart "
            "hook that wants 'what do I already know about this PR'."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("get_pr_context")
    async def get_pr_context(
        repo: str,
        pr_number: int,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        _ = PRLinkInput(repo=repo, pr_number=pr_number)  # validate
        pool = await get_pool()
        link_repo = PRLinkRepo(pool)
        ev_repo = PREvidenceRepo(pool)
        learn_repo = AgentLearningRepo(pool)

        link = await link_repo.get(repo, pr_number)
        recent_evidence, evidence_count = await ev_repo.list(
            repo=repo,
            pr_number=pr_number,
            kind=None,
            agent_id=None,
            tags_any=[],
            limit=_RECENT_LIMIT,
            offset=0,
        )
        recent_learnings, learning_count = await learn_repo.list_for_pr(
            repo=repo,
            pr_number=pr_number,
            kind=None,
            limit=_RECENT_LIMIT,
            offset=0,
        )
        return {
            "pr_link": link.model_dump(mode="json") if link else None,
            "evidence_count": evidence_count,
            "learning_count": learning_count,
            "recent_evidence": [_evidence_dump(e) for e in recent_evidence],
            "recent_learnings": [_learning_dump(r) for r in recent_learnings],
        }

    # ------------------------------------------------------------------
    # upload_evidence
    # ------------------------------------------------------------------

    @mcp.tool(
        name="upload_evidence",
        description=(
            _deprecated("upload_evidence")
            + "Upload a base64-encoded artifact (PNG screenshot, WebM video, log, …) "
            "to R2 and record the metadata. Decoded size is capped at "
            "``AGENT_WORKBENCH_MAX_UPLOAD_BYTES`` (25 MB default). When "
            "``public=False`` the object lives in the private bucket — use "
            "``get_evidence`` to mint a short-lived presigned GET URL. Use "
            "``kind='screenshot'`` + ``image/png`` or ``kind='video'`` + "
            "``video/webm`` for PR Companion inline previews."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("upload_evidence")
    async def upload_evidence(
        repo: str,
        pr_number: int,
        agent_id: str,
        kind: EvidenceKind,
        filename: str,
        content_base64: str,
        content_type: str,
        title: str | None = None,
        description: str | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        public: bool = False,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        ctx = authorize_write_or_raise()
        normalized_content_type = normalize_evidence_content_type(content_type, filename)
        enriched_metadata = renderable_media_metadata(
            filename=filename,
            content_type=normalized_content_type,
            kind=kind,
            metadata=metadata or {},
        )
        input_ = PREvidenceInput(
            repo=repo,
            pr_number=pr_number,
            agent_id=agent_id,
            kind=kind,
            title=title,
            description=description,
            filename=filename,
            content_type=normalized_content_type,
            tags=tags or [],
            metadata=enriched_metadata,
        )

        storage = _storage()
        outcome = await storage.upload_base64(
            repo=input_.repo,
            pr_number=input_.pr_number,
            agent_id=input_.agent_id,
            kind=input_.kind,
            filename=input_.filename,
            content_b64=content_base64,
            content_type=input_.content_type,
            public=public,
        )

        evidence_repo = PREvidenceRepo(await get_pool())
        row = await evidence_repo.insert(
            input_,
            r2_key=outcome.r2_key,
            public_url=outcome.public_url,
            size_bytes=outcome.size_bytes,
            checksum_sha256=outcome.checksum_sha256,
            created_by=ctx.get("email"),
        )
        return row.model_dump(mode="json")

    # ------------------------------------------------------------------
    # list_evidence
    # ------------------------------------------------------------------

    @mcp.tool(
        name="list_evidence",
        description=(
            _deprecated("list_evidence")
            + "Page through evidence rows for one PR. Optional filters: "
            "``kind`` (one of the EvidenceKind literals), ``agent_id``, "
            "``tags_any`` (intersection match). Returns ``{items, total, "
            "next_offset}`` — ``next_offset`` is ``None`` when the page "
            "exhausts the result set."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("list_evidence")
    async def list_evidence(
        repo: str,
        pr_number: int,
        kind: EvidenceKind | None = None,
        agent_id: str | None = None,
        tags_any: list[str] | None = None,
        limit: LimitInt = 50,
        offset: OffsetInt = 0,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        _ = PRLinkInput(repo=repo, pr_number=pr_number)
        evidence_repo = PREvidenceRepo(await get_pool())
        items, total = await evidence_repo.list(
            repo=repo,
            pr_number=pr_number,
            kind=kind,
            agent_id=agent_id,
            tags_any=tags_any or [],
            limit=limit,
            offset=offset,
        )
        next_offset = offset + len(items) if offset + len(items) < total else None
        return {
            "items": [_evidence_dump(e) for e in items],
            "total": total,
            "next_offset": next_offset,
        }

    # ------------------------------------------------------------------
    # get_evidence
    # ------------------------------------------------------------------

    @mcp.tool(
        name="get_evidence",
        description=(
            _deprecated("get_evidence")
            + "Fetch one evidence row. When ``public_url IS NULL`` the row "
            "also carries a ``presigned_url`` valid for ``presign_seconds`` "
            "(default 600, max 3600). 404 surfaces as "
            "``error.code=not_found``."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("get_evidence")
    async def get_evidence(
        evidence_id: str,
        presign_seconds: PresignInt = _DEFAULT_PRESIGN_SECONDS,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        evidence_repo = PREvidenceRepo(await get_pool())
        row = await evidence_repo.get(evidence_id)
        if row is None:
            raise MCPToolError(
                category="client",
                code="not_found",
                message=f"No evidence row with id={evidence_id}.",
            )
        payload = _evidence_dump(row)
        if row.public_url is None or is_private_r2_api_url(row.public_url):
            try:
                payload["presigned_url"] = await _storage().presign_get(
                    row.r2_key, ttl_seconds=presign_seconds
                )
                payload["presigned_url_ttl_seconds"] = presign_seconds
            except Exception as exc:  # noqa: BLE001 — log and continue
                logger.warning(
                    "pr_evidence_mcp.presign_failed",
                    evidence_id=evidence_id,
                    r2_key=row.r2_key,
                    error=str(exc),
                    error_type=type(exc).__name__,
                )
                payload["presigned_url"] = None
                payload["presigned_url_error"] = "presign_failed"
        return payload

    # ------------------------------------------------------------------
    # delete_evidence
    # ------------------------------------------------------------------

    @mcp.tool(
        name="delete_evidence",
        description=(
            _deprecated("uv run neura workbench delete-evidence (CLI)")
            + "Hard-delete the evidence row. When ``delete_r2_object=True`` "
            "(default) also issues a best-effort R2 DELETE — the response "
            "carries both ``deleted`` (the DB outcome) and ``r2_deleted`` "
            "(the storage outcome) so callers can tell when a stale R2 "
            "object needs a sweeper."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("delete_evidence")
    async def delete_evidence(
        evidence_id: str,
        delete_r2_object: bool = True,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        authorize_write_or_raise()
        evidence_repo = PREvidenceRepo(await get_pool())
        row = await evidence_repo.delete(evidence_id)
        if row is None:
            return {"deleted": False, "r2_deleted": False}
        r2_deleted = False
        if delete_r2_object:
            r2_deleted = await _storage().delete(row.r2_key)
        return {"deleted": True, "r2_deleted": r2_deleted, "r2_key": row.r2_key}

    return mcp


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _evidence_dump(e: PREvidence) -> dict[str, Any]:
    """JSON-safe serialization of a :class:`PREvidence` row."""
    return e.model_dump(mode="json")


def _learning_dump(row: AgentLearning) -> dict[str, Any]:
    """JSON-safe serialization of an :class:`AgentLearning` row."""
    return row.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Public registration entrypoint
# ---------------------------------------------------------------------------


def register_pr_evidence_mcp(app: FastAPI) -> FastMCP:
    """Wire the pr-evidence MCP server onto ``app`` and return the FastMCP instance.

    Side effects (mirrors :func:`register_design_system_mcp`):

    - Mounts an ASGI sub-app at ``/mcp/pr-evidence`` behind
      :class:`BearerAuthASGIMiddleware`.
    - Registers ``/mcp/pr-evidence/health`` and ``/mcp/pr-evidence/ready``
      JSON probes behind the same bearer-auth requirement.
    - Registers ``/mcp/pr-evidence/setup`` as a public unauthenticated
      markdown route so remote agents can learn how to mint a bearer.
    - Wires ``mcp.session_manager.run()`` into the FastAPI lifespan so the
      Streamable HTTP transport's anyio task group is alive before any
      JSON-RPC request lands ("Task group is not initialized" lesson —
      DO NOT skip).
    """
    mcp = _build_mcp()
    tool_count = len(mcp._tool_manager.list_tools())  # type: ignore[attr-defined]

    @app.get(f"{_MOUNT_PATH}/health", include_in_schema=False)
    async def pr_evidence_mcp_health(request: Request) -> Response:
        """Auth-gated readiness probe — always HTTP 200, granular JSON body."""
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
    async def pr_evidence_mcp_ready(request: Request) -> Response:
        """Strict readiness gate — HTTP 503 if any check fails."""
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
    def pr_evidence_mcp_public_setup() -> Response:
        return _public_setup_response()

    @app.get(
        "/.well-known/mcp/pr-evidence",
        response_class=PlainTextResponse,
        include_in_schema=False,
    )
    def pr_evidence_mcp_public_setup_well_known() -> Response:
        return _public_setup_response()

    mcp_app = mcp.streamable_http_app()
    guarded = BearerAuthASGIMiddleware(
        mcp_app,
        log_event=_LOG_EVENT,
        realm=_AUTH_REALM,
        log=_module_logger,
    )
    app.mount(_MOUNT_PATH, guarded)

    # Forward the mounted MCP app's lifespan. Without this, the first
    # POST returns 500 with "Task group is not initialized" — same lesson
    # as the design-system server.
    # Session-manager lifecycle is owned by the shared FastAPI lifespan in
    # neura/main.py. See the long-form note in design_system.mcp_server for
    # why we do not use on_event() here.
    starters = getattr(app.state, "mcp_session_starters", [])
    starters.append(mcp.session_manager.run)
    app.state.mcp_session_starters = starters

    @app.on_event("shutdown")
    async def _close_pr_evidence_pool() -> None:
        await close_pool()

    logger.info(
        "pr_evidence_mcp.registered",
        mount_path=_MOUNT_PATH,
        transport="streamable_http",
        tool_count=tool_count,
    )
    return mcp


# ---------------------------------------------------------------------------
# Health snapshot + setup-doc plumbing
# ---------------------------------------------------------------------------


async def _build_health_snapshot(tool_count: int) -> dict[str, Any]:
    """Aggregate the readiness checks into a single envelope."""
    db_check = await _check_db_pool()
    overall = "healthy" if db_check["status"] == "healthy" else "degraded"
    return {
        "status": overall,
        "checks": {"db_pool": db_check},
        "transport": "streamable_http",
        "tool_count": tool_count,
        "checked_at": now_iso(),
    }


async def _check_db_pool() -> dict[str, Any]:
    """Report pool state + a light 2s ping latency.

    Calls :func:`pool_status` regardless of the connect outcome so the
    response always carries the dict shape T1 introduced (state / size /
    free). Failure modes are reported as ``status="degraded"`` with the
    error string attached.
    """
    import asyncio

    status_snapshot: dict[str, Any]
    try:
        pool = await get_pool()
    except AgentWorkbenchNotConfiguredError as exc:
        status_snapshot = await pool_status()
        return {"status": "degraded", "pool_status": status_snapshot, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 — surfaced as health degraded
        status_snapshot = await pool_status()
        return {
            "status": "degraded",
            "pool_status": status_snapshot,
            "error": f"{type(exc).__name__}: {exc}",
        }

    is_closing = getattr(pool, "is_closing", None)
    if callable(is_closing) and is_closing():
        return {
            "status": "degraded",
            "pool_status": await pool_status(),
            "error": "pool is closing",
        }

    try:
        await asyncio.wait_for(pool.fetchval("SELECT 1"), timeout=2.0)
    except TimeoutError:
        return {
            "status": "degraded",
            "pool_status": await pool_status(),
            "error": "SELECT 1 exceeded 2.0s",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "degraded",
            "pool_status": await pool_status(),
            "error": f"{type(exc).__name__}: {exc}",
        }
    return {"status": "healthy", "pool_status": await pool_status()}


# Setup-doc loader: deferred to module load and cached in a module-level
# variable so a single deploy serves the same bytes for every request.

from pathlib import Path  # noqa: E402

_SETUP_DOC_PATH = Path(__file__).resolve().parent / "docs" / "pr_evidence_setup.md"


def _load_setup_doc() -> tuple[str | None, str | None]:
    """Read the setup guide at import time. Returns ``(content, err_reason)``."""
    try:
        return _SETUP_DOC_PATH.read_text(encoding="utf-8"), None
    except FileNotFoundError:
        return None, "setup-doc file missing on disk"
    except Exception as exc:  # noqa: BLE001 — startup resilience
        return None, f"{type(exc).__name__}: {exc}"


_SETUP_DOC, _SETUP_DOC_ERROR = _load_setup_doc()


def _public_setup_response() -> Response:
    """Render the public MCP setup guide (or a 503 when the file is missing)."""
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


# ---------------------------------------------------------------------------
# Re-exports used by tests / type-only consumers
# ---------------------------------------------------------------------------

__all__ = [
    "PREvidence",
    "PRLink",
    "register_pr_evidence_mcp",
]


# Eagerly used symbols are referenced once so flake/ruff don't flag the
# typed re-exports as unused while still giving callers a clean import.
_ = (Scope, classify_bearer)
