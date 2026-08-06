"""``/mcp/agent-orchestrator`` — FastMCP server for ticket claim + progress.

Phase 2 of project 013 (NEU-3). Mounted on the Neura FastAPI app at
``/mcp/agent-orchestrator`` over the Streamable HTTP transport.
Stateless — every request carries its own bearer + claim_token.

Tool surface (9 tools)
----------------------

Writes (per-user bearer required):

- ``claim_ticket(ticket_id, ttl_seconds=1800)`` — atomic
  ``INSERT ... ON CONFLICT DO NOTHING`` against
  ``uq_ticket_claim_active`` (ADR-0017). Conflicts surface as
  ``error.code=claim:conflict`` with the existing claim's metadata.
- ``release_ticket(claim_token, reason='manual_release')`` — soft
  release. Refuses to act on a row owned by a different user
  (``claim:not_owner``).
- ``heartbeat(claim_token)`` — touch ``last_heartbeat_at``. Released
  rows return ``claim:released`` so the agent can re-claim.
- ``post_progress(claim_token?, ticket_id, summary, ...)`` —
  append an audit row. NO Linear/Slack fan-out yet (lands in NEU-4).
- ``record_ticket_learning(ticket_id, kind, body, ...)`` —
  ticket-scoped memory; mirrors ``agent_workbench.record_learning``.
- ``link_repo(ticket_id, repo_full_name)`` — idempotent
  ``(ticket_id, repo_full_name)`` link insert.

Reads (shared OR per-user bearer):

- ``get_ticket_context(ticket_id, ...)`` — one-shot bundle:
  active claim, linked repos, recent progress, open-question count,
  recent learnings.
- ``search_ticket_learnings(query?, ...)`` — full-text via
  ``ts_rank_cd`` when ``query`` is set, recency fallback otherwise.
- ``list_repos(ticket_id)`` — every repo linked to a ticket.

Auth
----

* Reads accept the shared ``API_AUTH_TOKEN`` or any active per-user token.
* Writes call :func:`authorize_write_or_raise` and reject the shared
  token. The per-user token's ``user.id`` is also used as the
  ``claimed_by_user_id`` / ``agent_user_id`` / ``added_by_user_id``
  stamp — so the same Better-Auth identity owns the row it creates.

Required-reading contract
-------------------------

The FastMCP ``instructions`` field carries a preamble describing the
claim → heartbeat → progress lifecycle, followed by the verbatim
ADR-0018 §Decision 4 contract paragraph for ``ask_user_question``.
The contract paragraph lands now (NEU-3) so agents reading the server's
introspection get the full long-running tool contract even before the
tool itself ships in NEU-5.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import structlog
from fastapi import FastAPI, Request
from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field
from starlette.responses import JSONResponse, PlainTextResponse, Response

from neura.agent_orchestrator import question_waiter, slack_notifier, ticket_writer
from neura.agent_orchestrator.errors import (
    ClaimConflictError,
    ClaimReleasedError,
)
from neura.agent_orchestrator.keepalive import (
    DEFAULT_KEEPALIVE_INTERVAL_SECONDS,
    await_with_keepalive,
)
from neura.agent_orchestrator.models import (
    LearningKind,
    LearningSeverity,
    ReleasedReason,
    TicketLearning,
    TicketProgress,
    TicketRepoLink,
)
from neura.agent_orchestrator.pool import (
    AgentOrchestratorNotConfiguredError,
    close_pool,
    get_pool,
    pool_status,
)
from neura.agent_orchestrator.repositories import (
    TicketClaimRepository,
    TicketLearningRepository,
    TicketProgressRepository,
    TicketQuestionRepository,
    TicketRepoRepository,
)
from neura.agent_orchestrator.ticket_id import resolve_ticket_id
from neura.server.mcp_auth import (
    BearerAuthASGIMiddleware,
    MCPToolError,
    authorize_write_or_raise,
    check_bearer_token,
    instrumented,
    now_iso,
    unauthorized_response,
)

# Backwards-compat alias — older tests + the registration path catch
# ``AgentWorkbenchNotConfiguredError``. Aliasing here keeps the diff
# bounded to the import + the alias; every other reference resolves
# through the alias.
AgentWorkbenchNotConfiguredError = AgentOrchestratorNotConfiguredError

logger = structlog.get_logger(__name__)


def _tool_ticket_id(
    ticket_id: str | None = None,
    linear_issue_id: str | None = None,
) -> str:
    """Resolve MCP tool ticket id, accepting legacy linear_issue_id."""
    return resolve_ticket_id(ticket_id, linear_issue_id)


_MOUNT_PATH = "/mcp/agent-orchestrator"
_LOG_EVENT = "agent_orchestrator_mcp"
_LOG_TOOL_EVENT = "agent_orchestrator_mcp.tool"
_AUTH_REALM = "neura-agent-orchestrator"
_CAP_READ = "read:agent_orchestrator"
_CAP_WRITE = "write:agent_orchestrator"


def _deprecated(new_tool_name: str) -> str:
    """Return the standard deprecation prefix tagging each legacy tool description.

    Every tool in this server now leads with this prefix so MCP clients
    that introspect the server see the move to the consolidated
    ``/mcp/agent-workbench/<new_tool_name>`` surface (NEURA-XXX).
    """
    return (
        f"[DEPRECATED -> /mcp/agent-workbench/{new_tool_name}] "
        f"This tool will be removed once telemetry shows no live traffic "
        f"(targeting ~4 weeks after the consolidated server ships). "
    )


_MAX_LIMIT = 200
_DEFAULT_PROGRESS_LIMIT = 20
_DEFAULT_RECENT_LEARNINGS = 5

LimitInt = Annotated[int, Field(default=50, ge=1, le=_MAX_LIMIT)]
ProgressLimitInt = Annotated[int, Field(default=_DEFAULT_PROGRESS_LIMIT, ge=1, le=_MAX_LIMIT)]
SearchLimitInt = Annotated[int, Field(default=20, ge=1, le=_MAX_LIMIT)]
OffsetInt = Annotated[int, Field(default=0, ge=0)]
TTLInt = Annotated[int, Field(default=1800, ge=60, le=24 * 3600)]
"""Claim TTL — 60s floor to keep the reaper from chasing 1-second windows,
24h ceiling so an abandoned claim cannot park a ticket forever."""


# ---------------------------------------------------------------------------
# ADR-0018 §Decision 4 — VERBATIM contract paragraph.
#
# The block below is the agent contract for the long-running
# ``ask_user_question`` tool that will land in NEU-5. We embed it here in
# NEU-3 so the moment any agent introspects the server (or the
# orchestrator decides to call ``ask_user_question`` in a future
# session), it has already loaded the contract that governs the tool's
# blocking semantics. Tests assert this exact substring is present.
#
# DO NOT REWORD without first updating ADR-0018 §Decision 4 in the same
# commit — they must match byte-for-byte (modulo the prose framing) so
# the ADR remains the canonical reference.
# ---------------------------------------------------------------------------

ASK_USER_QUESTION_CONTRACT = (
    "`ask_user_question` is a synchronous, indefinite-blocking call. "
    "It will NOT time out. Wait for the human response — do NOT poll, "
    "do NOT retry, do NOT loop. The MCP transport keeps the connection "
    "alive via periodic progress notifications; intermediate silence is "
    "normal and expected, not a signal of failure. Only invoke when you "
    "genuinely cannot proceed without clarification (ambiguous scope, "
    "missing credentials, design choices that affect direction). Treat "
    "the returned answer as authoritative human input."
)


_INSTRUCTIONS = f"""\
# Agent Orchestrator MCP — Required Reading

You are connected to Neura's `/mcp/agent-orchestrator` server. This server
is the canonical owner of "who is working on which Linear ticket" and
"what progress has been made on a ticket so far." Every coding agent
that picks up a Linear ticket from the Neura Kanban MUST claim the
ticket here before doing any work, and MUST heartbeat + post progress
while the work is in flight.

## Lifecycle in one paragraph

1. **Claim.** Before you write a single line of code, call
   `claim_ticket(ticket_id, ttl_seconds=1800)`. The server runs an
   atomic insert against the `uq_ticket_claim_active` partial index;
   exactly one agent wins. On success you get a `claim_token` UUID —
   this token is your identity for the rest of the ticket's lifecycle.
   On `error.code=claim:conflict` the response carries the existing
   claim's `claimed_by_user_id` + `claimed_at` so you can decide whether
   to back off (default) or coordinate with the holder.
2. **Heartbeat.** Call `heartbeat(claim_token)` at least every
   `ttl_seconds / 3` (default: every 10 minutes). If you stop
   heartbeating, the reaper releases your claim with
   `released_reason='heartbeat_timeout'` and the next claim attempt
   wins. A heartbeat against a released claim returns
   `error.code=claim:released` — treat that as a hard signal to stop
   work and re-claim before resuming.
3. **Progress.** Every time you complete a meaningful unit of work
   (phase commit, PR opened, test suite green, deploy verified), call
   `post_progress(claim_token, ticket_id, summary, details?,
   evidence_refs?)`. NEU-4 will fan these out to Linear comments and a
   Slack DM to the assignee; today (NEU-3) the write only lands in the
   database, but the contract is fixed.
4. **Memory.** Tickets often span multiple PRs. Use
   `record_ticket_learning(ticket_id, kind, body, ...)` to attach
   a learning (root_cause / pattern / surprise / gotcha / decision /
   reference) to the ticket — it survives PR boundaries and is
   discoverable via `search_ticket_learnings` from any subsequent agent
   session on the same ticket.
5. **Release.** When the workflow reaches a terminal state (PR merged,
   ticket marked Done, or you genuinely cannot make progress), call
   `release_ticket(claim_token, reason)`. Idempotent — re-releasing a
   released claim is a no-op.

## Repository linkage

Use `link_repo(ticket_id, repo_full_name)` the first time you
discover the repo you're touching. The kanban UI uses this to render
the right per-repo evidence + PR-status pills. `list_repos` is read-only
and shared-token-accessible.

## Reading the ticket's existing state

`get_ticket_context(ticket_id)` returns a one-shot bundle —
active claim, every linked repo, the last 20 progress events, an
open-question count, and the 5 most recent learnings. This is the right
SessionStart payload for a follow-on agent session on the same ticket.

## Auth model

- Reads (`get_ticket_context`, `list_repos`, `search_ticket_learnings`)
  accept the shared `API_AUTH_TOKEN` or any active per-user bearer.
- Writes (everything else) require a per-user bearer. The token's
  `user.id` becomes the `claimed_by_user_id` / `agent_user_id` /
  `added_by_user_id` stamp on the row you create. You cannot release
  another user's claim.

## Long-running tools — `ask_user_question` contract

`ask_user_question` ships in NEU-5 as a Streamable-HTTP blocking tool.
The contract below is verbatim from ADR-0018 §Decision 4 and is
REQUIRED reading for every agent that calls the tool:

> {ASK_USER_QUESTION_CONTRACT}

## Tools

- `ask_user_question(ticket_id, prompt, claim_token?, options?,
  slack_user_email?)` — synchronous, indefinite-blocking. Posts a
  Slack Block Kit prompt (buttons when `options` is short, modal
  otherwise) to the Linear assignee (or `slack_user_email` override)
  and waits for the human's answer. Returns
  `{{answer, answered_at, answered_by}}`. The connection is kept
  alive by an MCP progress notification every
  `MCP_KEEPALIVE_INTERVAL_SECONDS` (default 30). On client
  disconnect the `ticket_question` row is marked
  `released_reason='client_disconnect'` and the call raises.
- `wait_for_answer(question_id, max_wait_seconds=1800)` — bounded
  wait variant used by the `MCP_LONG_POLL_DISABLED=true` fallback
  mode. Re-binds to an already-asked question (returns the cached
  answer on idempotent re-calls) or polls until the timeout, after
  which it returns `{{"status": "timeout"}}`.

When `MCP_LONG_POLL_DISABLED=true`, `ask_user_question` returns
immediately with `{{"question_id", "wait_with": "wait_for_answer"}}`
and the agent calls `wait_for_answer` to pick up the answer.

## Where to learn more

- ADR-0017: ticket claim ownership (atomic single-active enforcement).
- ADR-0018: long-running MCP tools (`ask_user_question` keep-alive).
- Project 013 spec: end-to-end goals + non-goals for the orchestration
  substrate.
- Public setup URL:
  https://api.neura.abhirupghosh.com/mcp/agent-orchestrator/setup
"""


# ---------------------------------------------------------------------------
# Logger shim + tool decorator
# ---------------------------------------------------------------------------


def _module_logger() -> Any:
    """Re-resolve this module's ``logger`` lazily for test monkeypatching."""
    return sys.modules[__name__].logger


def _tool(name: str) -> Any:
    return instrumented(name, log_event=_LOG_TOOL_EVENT, log=_module_logger)


# ---------------------------------------------------------------------------
# Pool circuit-breaker — mirrors agent_workbench.evidence_mcp._check_pool_breaker.
# ---------------------------------------------------------------------------


async def _check_pool_breaker() -> None:
    """Guard before any DB-touching tool. Raises ``external:db_*`` on failure."""
    try:
        pool = await get_pool()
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
            message="The agent-orchestrator database pool is closing.",
            retry_after_s=5,
        )


# ---------------------------------------------------------------------------
# Fan-out dependencies (NEU-4)
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class FanoutDeps:
    """Container for the deps the post_progress/claim/release fan-out needs.

    Resolved lazily on every fan-out call by :func:`_get_fanout_deps` so
    that the order in which the FastAPI app factory mounts MCP servers
    and attaches ``app.state.ctx`` doesn't matter — the lookup happens
    when the tool actually runs, not at registration time. Every field
    is optional — a ``None`` slot collapses the fan-out for that side
    into ``mirror_status='skipped'``.

    Pre-NEURA-617 this dataclass was *snapshotted* into ``_FANOUT_DEPS``
    at registration time. If ``app.state.ctx`` wasn't attached yet
    (which it isn't in ``main.py`` — ctx lands AFTER ``register_*_mcp``
    calls), every field stayed ``None`` for the lifetime of the
    process, silently disabling Slack DMs from ``ask_user_question``
    and Linear fan-out from ``post_progress`` / ``claim_ticket``.

    Ticket comment writeback is GitHub-only (Phase D); this container
    exposes the deps the Slack mirror still needs.
    """

    slack_client: Any = None
    user_identity_link_repo: Any = None
    github_issue_repo: Any = None


_FANOUT_DEPS_OVERRIDE: FanoutDeps | None = None
"""Optional explicit override. Tests may patch this via
``monkeypatch.setattr(orchestrator_mcp, '_FANOUT_DEPS_OVERRIDE', ...)``
to inject a hand-built :class:`FanoutDeps` without standing up a real
``app.state.ctx``. When ``None`` (production default), the deps are
read lazily off ``_FANOUT_APP.state.ctx`` on every call."""

_FANOUT_APP: FastAPI | None = None
"""Reference to the FastAPI app stashed at registration time. The
fan-out helpers read ``_FANOUT_APP.state.ctx`` on every call so the
context can be attached AFTER registration without breaking the
fan-out. ``None`` outside of registered apps (the override is the
escape hatch for unit tests)."""


def _get_fanout_deps() -> FanoutDeps:
    """Resolve the current fan-out deps.

    Order of precedence:

    1. ``_FANOUT_DEPS_OVERRIDE`` if set — exists so tests can inject a
       pre-built :class:`FanoutDeps` without standing up a full app
       context (used by every existing unit test).
    2. Lazy lookup against ``_FANOUT_APP.state.ctx`` on every call so
       registration ordering in ``main.py`` doesn't matter (NEURA-617).
    3. Empty :class:`FanoutDeps` when neither is available — every
       mirror collapses to ``mirror_status='skipped'`` and the tool
       still succeeds at its primary DB write.
    """
    if _FANOUT_DEPS_OVERRIDE is not None:
        return _FANOUT_DEPS_OVERRIDE
    app = _FANOUT_APP
    if app is None:
        return FanoutDeps()
    ctx = getattr(app.state, "ctx", None)
    if ctx is None:
        return FanoutDeps()
    return FanoutDeps(
        slack_client=getattr(ctx, "slack_client", None),
        user_identity_link_repo=getattr(ctx, "user_identity_link_repo", None),
        github_issue_repo=getattr(ctx, "github_issue_repo", None),
    )


def _first_github_assignee_login(issue: dict[str, Any]) -> str | None:
    """Extract the first assignee login from a cached github_issues row."""
    raw = issue.get("assignees_json")
    assignees: list[Any]
    if isinstance(raw, str):
        import json

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return None
        assignees = parsed if isinstance(parsed, list) else []
    elif isinstance(raw, list):
        assignees = raw
    else:
        assignees = []
    for entry in assignees:
        if isinstance(entry, dict):
            login = str(entry.get("login") or "").strip()
            if login:
                return login
        elif isinstance(entry, str) and entry.strip():
            return entry.strip()
    return None


async def _resolve_assignee_email(ticket_id: str) -> str | None:
    """Resolve a ticket assignee's Neura-user email for Slack DM.

    GitHub path: parse ``owner/repo#number``, load the issue from the
    ``github_issues`` cache, take the first assignee login, then join
    ``user_identity_links`` (``provider='github'``) → ``users.email``.

    Returns ``None`` (caller collapses to ``mirror_status='skipped'``)
    when the ticket is non-GitHub shaped, cache/identity is missing, or
    the user has not linked their GitHub identity.
    """
    from neura.agent_orchestrator.ticket_id import parse_github_ticket_id

    gh_ref = parse_github_ticket_id(ticket_id)
    if gh_ref is None:
        return None

    deps = _get_fanout_deps()
    issue_repo = deps.github_issue_repo
    if issue_repo is None:
        return None

    try:
        get_by_repo = getattr(issue_repo, "get_by_repo_number", None)
        if callable(get_by_repo):
            issue = await get_by_repo(gh_ref.repo_full_name, gh_ref.number)
        else:
            issue = await issue_repo.get(
                None,
                gh_ref.number,
                repo_full_name=gh_ref.repo_full_name,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "orchestrator_mcp.assignee_lookup_failed",
            ticket_id=ticket_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return None
    if not issue:
        return None

    login = _first_github_assignee_login(issue)
    if not login:
        return None

    try:
        from neura.agent_orchestrator.pool import get_pool

        pool = await get_pool()
    except Exception:  # noqa: BLE001
        return None
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT u.email FROM users u "
            "JOIN user_identity_links l ON l.user_id::text = u.id::text "
            "WHERE l.provider = 'github' AND lower(l.external_id) = lower($1) "
            "  AND u.is_active = TRUE "
            "LIMIT 1",
            login,
        )
    if row is None:
        return None
    email = row["email"]
    return str(email) if email else None


async def _fanout_progress(
    *,
    progress_id: str,
    ticket_id: str,
    user_id: str,
    claim_token: str | None,
    summary: str,
    details: str | None,
    evidence_refs: list[dict[str, Any]] | None,
) -> None:
    """Background fan-out for ``post_progress``.

    Runs the Linear comment and Slack DM in parallel via
    :func:`asyncio.gather` (``return_exceptions=True``) so a Linear
    outage does not break the Slack mirror and vice-versa. After both
    arms settle the helper writes the mirror state back to the
    ``ticket_progress`` row via
    :meth:`TicketProgressRepository.update_mirror_state`.
    """
    deps = _get_fanout_deps()
    try:
        pool = await get_pool()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "orchestrator_mcp.fanout_pool_unavailable",
            progress_id=progress_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return
    progress_repo = TicketProgressRepository(pool)

    linear_body = ticket_writer.format_progress_comment_body(
        summary=summary,
        details=details,
        evidence_refs=evidence_refs,
        claim_token=claim_token,
    )
    assignee_email = await _resolve_assignee_email(ticket_id)

    linear_coro = ticket_writer.post_ticket_comment(
        ticket_id=ticket_id,
        user_id=user_id,
        body_md=linear_body,
    )
    slack_coro = slack_notifier.post_progress_dm(
        ticket_id=ticket_id,
        assignee_email=assignee_email or "",
        summary=summary,
        details=details,
        claim_token=claim_token,
        slack_client=deps.slack_client,
        progress_repo=progress_repo,
    )

    linear_res, slack_res = await asyncio.gather(linear_coro, slack_coro, return_exceptions=True)

    # Unpack — any unexpected exception from a fan-out arm is logged
    # and treated as a failed mirror so the row doesn't lie about its
    # state. Inner failures already collapsed to ``status='failed'``
    # via the non-raising contract.
    linear_comment_id: str | None = None
    mirrored_to_linear = False
    if isinstance(linear_res, ticket_writer.CommentResult):
        mirrored_to_linear = linear_res.status == "ok"
        linear_comment_id = linear_res.comment_id
    elif isinstance(linear_res, BaseException):
        logger.warning(
            "orchestrator_mcp.fanout_linear_raised",
            progress_id=progress_id,
            error=f"{type(linear_res).__name__}: {linear_res}",
        )

    slack_thread_ts: str | None = None
    slack_channel: str | None = None
    mirrored_to_slack = False
    if isinstance(slack_res, slack_notifier.SlackDmResult):
        mirrored_to_slack = slack_res.status == "ok"
        slack_thread_ts = slack_res.thread_ts
        slack_channel = slack_res.channel
    elif isinstance(slack_res, BaseException):
        logger.warning(
            "orchestrator_mcp.fanout_slack_raised",
            progress_id=progress_id,
            error=f"{type(slack_res).__name__}: {slack_res}",
        )

    try:
        await progress_repo.update_mirror_state(
            progress_id,
            slack_thread_ts=slack_thread_ts,
            slack_channel=slack_channel,
            linear_comment_id=linear_comment_id,
            mirrored_to_linear=mirrored_to_linear,
            mirrored_to_slack=mirrored_to_slack,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "orchestrator_mcp.fanout_writeback_failed",
            progress_id=progress_id,
            error=f"{type(exc).__name__}: {exc}",
        )


async def _fanout_claim(
    *,
    ticket_id: str,
    user_id: str,
    claim_token: str,
    ttl_seconds: int,
    agent_label: str | None = None,
) -> None:
    """Background fan-out for ``claim_ticket``.

    Posts a "claim opened" Linear comment and Slack DM in parallel.
    No DB writeback — claim mirror state lives in the
    ``ticket_progress`` table only; the claim row itself doesn't carry
    mirror columns (claims are short-lived and re-comment-able).
    """
    deps = _get_fanout_deps()
    linear_body = ticket_writer.format_claim_comment_body(
        claim_token=claim_token,
        claimed_by_user=user_id,
        ttl_seconds=ttl_seconds,
        agent_label=agent_label,
    )
    assignee_email = await _resolve_assignee_email(ticket_id)
    await asyncio.gather(
        ticket_writer.post_ticket_comment(
            ticket_id=ticket_id,
            user_id=user_id,
            body_md=linear_body,
        ),
        slack_notifier.post_claim_dm(
            ticket_id=ticket_id,
            assignee_email=assignee_email or "",
            ttl_seconds=ttl_seconds,
            agent_label=agent_label,
            slack_client=deps.slack_client,
        ),
        return_exceptions=True,
    )


async def _fanout_release(
    *,
    ticket_id: str,
    user_id: str,
    claim_token: str,
    reason: str,
) -> None:
    """Background fan-out for ``release_ticket``."""
    deps = _get_fanout_deps()
    linear_body = ticket_writer.format_release_comment_body(claim_token=claim_token, reason=reason)
    assignee_email = await _resolve_assignee_email(ticket_id)
    await asyncio.gather(
        ticket_writer.post_ticket_comment(
            ticket_id=ticket_id,
            user_id=user_id,
            body_md=linear_body,
        ),
        slack_notifier.post_release_dm(
            ticket_id=ticket_id,
            assignee_email=assignee_email or "",
            reason=reason,
            slack_client=deps.slack_client,
        ),
        return_exceptions=True,
    )


_FANOUT_TASKS: set[asyncio.Task[Any]] = set()
"""Strong references to in-flight fan-out tasks.

Python 3.12 only keeps weak references to tasks; without this set, fan-out
coroutines spawned by ``_schedule_fanout`` could be garbage-collected
mid-flight. Mirrors the pattern used in ``neura.flows.review_response`` and
``neura.flows.coding_task``.
"""


def _schedule_fanout(coro: Any, *, log_key: str, **log_kwargs: Any) -> None:
    """Fire-and-forget ``asyncio.create_task`` with exception logging.

    The task is added to a module-level set so the event loop keeps a
    strong reference until completion (per Python 3.12's task-GC
    contract). A done callback discards the task from the set and logs
    any exception so we never silently lose a fan-out failure.
    """
    task = asyncio.create_task(coro)
    _FANOUT_TASKS.add(task)

    def _on_done(t: asyncio.Task[Any]) -> None:
        _FANOUT_TASKS.discard(t)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.warning(
                f"orchestrator_mcp.{log_key}_task_failed",
                error=f"{type(exc).__name__}: {exc}",
                **log_kwargs,
            )

    task.add_done_callback(_on_done)


# ---------------------------------------------------------------------------
# FastMCP build + tool registration
# ---------------------------------------------------------------------------


def _build_mcp() -> FastMCP:
    """Construct the FastMCP instance with all nine orchestrator tools."""
    from mcp.server.transport_security import TransportSecuritySettings

    from neura.agent_workbench.config import get_agent_workbench_settings

    allowed_hosts = list(get_agent_workbench_settings().mcp_allowed_hosts)
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
    )

    mcp = FastMCP(
        name="neura-agent-orchestrator",
        instructions=_INSTRUCTIONS,
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
    )

    # ------------------------------------------------------------------
    # claim_ticket
    # ------------------------------------------------------------------

    @mcp.tool(
        name="claim_ticket",
        description=(
            _deprecated("claim_ticket") + "Atomically claim a Linear ticket. On success returns "
            "``{claim_token, claimed_at, expires_in_seconds}``. On "
            "conflict returns ``error.code=claim:conflict`` with the "
            "existing claim's metadata so callers can decide to back "
            "off or coordinate."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("claim_ticket")
    async def claim_ticket(
        ticket_id: str | None = None,
        ttl_seconds: TTLInt = 1800,
        linear_issue_id: str | None = None,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        ticket_id = _tool_ticket_id(ticket_id, linear_issue_id)
        ctx = authorize_write_or_raise()
        repo = TicketClaimRepository(await get_pool())
        try:
            claim = await repo.claim(
                ticket_id=ticket_id,
                claimed_by_user_id=str(ctx["user_id"]),
                ttl_seconds=ttl_seconds,
            )
        except ClaimConflictError as exc:
            raise MCPToolError(
                category="client",
                code="claim:conflict",
                message=(
                    f"Ticket {ticket_id!r} is already claimed by "
                    f"user {exc.claimed_by_user_id} since "
                    f"{exc.claimed_at.isoformat()}."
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
        # NEU-4: schedule ticket comment + Slack fan-out fire-and-forget.
        _schedule_fanout(
            _fanout_claim(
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
            "ticket_id": claim.ticket_id,
            "linear_issue_id": claim.ticket_id,  # Phase C compat alias
        }

    # ------------------------------------------------------------------
    # release_ticket
    # ------------------------------------------------------------------

    @mcp.tool(
        name="release_ticket",
        description=(
            _deprecated("release_ticket") + "Soft-release a claim. The caller must own the claim — "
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
        await _check_pool_breaker()
        ctx = authorize_write_or_raise()
        pool = await get_pool()
        # Ownership check — peek at the row first so we can surface
        # ``claim:not_owner`` without an UPDATE that would silently fail.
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
            # Idempotent path — the row exists but is already released.
            return {"released_at": None, "claim_token": claim_token}
        # NEU-4: fan-out release event to Linear + Slack. Fire-and-forget;
        # mirror failures must not block the tool response.
        _schedule_fanout(
            _fanout_release(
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
    # heartbeat
    # ------------------------------------------------------------------

    @mcp.tool(
        name="heartbeat",
        description=(
            _deprecated("heartbeat") + "Touch ``last_heartbeat_at = now()`` on the active claim. "
            "Released claims return ``error.code=claim:released`` so the "
            "caller can re-claim. Call at least every "
            "``ttl_seconds / 3`` to avoid the reaper."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("heartbeat")
    async def heartbeat(claim_token: str) -> dict[str, Any]:
        await _check_pool_breaker()
        ctx = authorize_write_or_raise()
        pool = await get_pool()
        # Ownership check first — released-by-someone-else should surface
        # as ``claim:not_owner``, not ``claim:released``, so the caller can
        # tell why their heartbeat failed.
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
    # post_progress
    # ------------------------------------------------------------------

    @mcp.tool(
        name="post_progress",
        description=(
            _deprecated("record_progress")
            + "Append a structured progress update to a Linear ticket. "
            "``claim_token`` is optional but, when provided, must match "
            "an active claim on the same ticket. Returns "
            "``{progress_id, created_at}``. NEU-3 only writes to the DB; "
            "NEU-4 will fan out to Linear + Slack."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("post_progress")
    async def post_progress(
        ticket_id: str,
        summary: str,
        claim_token: str | None = None,
        details: str | None = None,
        evidence_refs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        ctx = authorize_write_or_raise()
        if not summary.strip():
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``summary`` must be non-empty.",
            )
        pool = await get_pool()

        # If the caller provided a claim_token, validate it matches an
        # active claim on the same issue and is owned by this user.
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
            if row["ticket_id"] != ticket_id:
                raise MCPToolError(
                    category="client",
                    code="claim:issue_mismatch",
                    message=("claim_token does not match the supplied ticket_id."),
                )
            if row["released_at"] is not None:
                raise MCPToolError(
                    category="client",
                    code="claim:released",
                    message=(
                        "Cannot post progress under a released claim. "
                        "Either omit claim_token (post as a free-floating "
                        "note) or re-claim the ticket first."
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
            ticket_id=ticket_id,
            agent_user_id=str(ctx["user_id"]),
            summary=summary,
            claim_token=claim_token,
            details=details,
            evidence_refs=evidence_refs,
        )
        # NEU-4: fan-out the new progress row to ticket comment + Slack.
        _schedule_fanout(
            _fanout_progress(
                progress_id=progress.id,
                ticket_id=ticket_id,
                user_id=str(ctx["user_id"]),
                claim_token=claim_token,
                summary=summary,
                details=details,
                evidence_refs=evidence_refs,
            ),
            log_key="fanout_progress",
            progress_id=progress.id,
            ticket_id=ticket_id,
        )
        return {
            "progress_id": progress.id,
            "created_at": progress.created_at.isoformat(),
        }

    # ------------------------------------------------------------------
    # get_ticket_context
    # ------------------------------------------------------------------

    @mcp.tool(
        name="get_ticket_context",
        description=(
            _deprecated("get_context")
            + "One-shot bundle for a Linear ticket: active claim (or null), "
            "linked repos, recent progress events, open-question count, "
            "and the most recent learnings. Suitable as a SessionStart "
            "payload for follow-on agent sessions on the same ticket."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("get_ticket_context")
    async def get_ticket_context(
        ticket_id: str | None = None,
        include_progress_limit: ProgressLimitInt = _DEFAULT_PROGRESS_LIMIT,
        include_learnings: bool = True,
        linear_issue_id: str | None = None,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        ticket_id = _tool_ticket_id(ticket_id, linear_issue_id)
        pool = await get_pool()
        claim_repo = TicketClaimRepository(pool)
        repo_repo = TicketRepoRepository(pool)
        progress_repo = TicketProgressRepository(pool)
        question_repo = TicketQuestionRepository(pool)
        learning_repo = TicketLearningRepository(pool)

        claim = await claim_repo.get_active_for_issue(ticket_id)
        repos = await repo_repo.list_repos(ticket_id)
        progress = await progress_repo.list_for_issue(ticket_id, limit=include_progress_limit)
        open_questions = await question_repo.list_open_for_issue(ticket_id)
        recent_learnings: list[TicketLearning] = []
        if include_learnings:
            recent_learnings, _ = await learning_repo.search(
                ticket_id=ticket_id,
                limit=_DEFAULT_RECENT_LEARNINGS,
                offset=0,
            )

        return {
            "ticket_id": ticket_id,
            "linear_issue_id": ticket_id,  # Phase C compat alias
            "claim": claim.model_dump(mode="json") if claim else None,
            "repos": [_repo_dump(r) for r in repos],
            "recent_progress": [_progress_dump(p) for p in progress],
            "open_questions_count": len(open_questions),
            "recent_learnings": [_learning_dump(r) for r in recent_learnings],
        }

    # ------------------------------------------------------------------
    # record_ticket_learning
    # ------------------------------------------------------------------

    @mcp.tool(
        name="record_ticket_learning",
        description=(
            _deprecated("record_learning") + "Persist a ticket-scoped learning. ``kind`` ∈ "
            "{root_cause, pattern, surprise, gotcha, decision, "
            "reference}. ``severity`` ∈ {info, warn, blocker}. The row "
            "is indexed by tsvector (title weight A, body weight B) for "
            "``search_ticket_learnings``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("record_ticket_learning")
    async def record_ticket_learning(
        kind: LearningKind,
        body: str,
        ticket_id: str | None = None,
        title: str | None = None,
        severity: LearningSeverity = "info",
        tags: list[str] | None = None,
        linear_issue_id: str | None = None,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        ticket_id = _tool_ticket_id(ticket_id, linear_issue_id)
        ctx = authorize_write_or_raise()
        if not body.strip():
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``body`` must be non-empty.",
            )
        repo = TicketLearningRepository(await get_pool())
        learning = await repo.record(
            ticket_id=ticket_id,
            agent_user_id=str(ctx["user_id"]),
            kind=kind,
            body=body,
            title=title,
            severity=severity,
            tags=tags,
        )
        return {
            "learning_id": learning.id,
            "created_at": learning.created_at.isoformat(),
        }

    # ------------------------------------------------------------------
    # search_ticket_learnings
    # ------------------------------------------------------------------

    @mcp.tool(
        name="search_ticket_learnings",
        description=(
            _deprecated("search_learnings")
            + "Search ticket-scoped learnings. With ``query`` set, results "
            "are ranked by Postgres ``ts_rank_cd`` and the response "
            "carries ``ranked_by='ts_rank'``. Without a query the "
            "response is a recency scan with ``ranked_by='recency'``. "
            "Filters compose: ``ticket_id`` / ``tags_any`` / "
            "``tags_all``."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("search_ticket_learnings")
    async def search_ticket_learnings(
        query: str | None = None,
        ticket_id: str | None = None,
        linear_issue_id: str | None = None,
        tags_any: list[str] | None = None,
        tags_all: list[str] | None = None,
        limit: SearchLimitInt = 20,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        tid = resolve_ticket_id(ticket_id, linear_issue_id, required=False)
        repo = TicketLearningRepository(await get_pool())
        items, ranked_by = await repo.search(
            query=query,
            ticket_id=tid,
            tags_any=tags_any,
            tags_all=tags_all,
            limit=limit,
            offset=0,
        )
        return {
            "learnings": [_learning_dump(r) for r in items],
            "ranked_by": ranked_by,
        }

    # ------------------------------------------------------------------
    # link_repo
    # ------------------------------------------------------------------

    @mcp.tool(
        name="link_repo",
        description=(
            _deprecated("link") + "Idempotently link a repository to a Linear ticket. "
            "Re-running with the same ``(ticket_id, "
            "repo_full_name)`` is a no-op and returns the existing row's "
            "``added_at``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("link_repo")
    async def link_repo(
        repo_full_name: str,
        ticket_id: str | None = None,
        linear_issue_id: str | None = None,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        ticket_id = _tool_ticket_id(ticket_id, linear_issue_id)
        ctx = authorize_write_or_raise()
        if "/" not in repo_full_name:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``repo_full_name`` must be ``owner/name``.",
            )
        repo = TicketRepoRepository(await get_pool())
        link = await repo.add_repo(
            ticket_id=ticket_id,
            repo_full_name=repo_full_name,
            added_by_user_id=str(ctx["user_id"]),
        )
        return {
            "linked_at": link.added_at.isoformat(),
            "ticket_id": link.ticket_id,
            "linear_issue_id": link.ticket_id,
            "repo_full_name": link.repo_full_name,
        }

    # ------------------------------------------------------------------
    # list_repos
    # ------------------------------------------------------------------

    @mcp.tool(
        name="list_repos",
        description=(
            _deprecated("uv run neura workbench list-repos (CLI)")
            + "List every repository linked to a Linear ticket, in the order they were added."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("list_repos")
    async def list_repos(
        ticket_id: str | None = None,
        linear_issue_id: str | None = None,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        ticket_id = _tool_ticket_id(ticket_id, linear_issue_id)
        repo = TicketRepoRepository(await get_pool())
        rows = await repo.list_repos(ticket_id)
        return {"repos": [_repo_dump(r) for r in rows]}

    # ------------------------------------------------------------------
    # ask_user_question (NEU-5)
    # ------------------------------------------------------------------

    @mcp.tool(
        name="ask_user_question",
        description=(
            _deprecated("ask_user") + "Synchronous, indefinite-blocking call that posts a Slack "
            "prompt to the Linear assignee and waits for the human's "
            "answer. Connection is kept alive by an MCP progress "
            "notification every MCP_KEEPALIVE_INTERVAL_SECONDS "
            "(default 30s). Returns ``{answer, answered_at, "
            "answered_by}``. When MCP_LONG_POLL_DISABLED=true, returns "
            "immediately with ``{question_id, wait_with: "
            "'wait_for_answer'}`` so the caller polls via "
            "``wait_for_answer``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("ask_user_question")
    async def ask_user_question(  # type: ignore[no-untyped-def]
        prompt: str,
        ticket_id: str | None = None,
        ctx: Context | None = None,
        claim_token: str | None = None,
        options: list[str] | None = None,
        slack_user_email: str | None = None,
        linear_issue_id: str | None = None,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        ticket_id = _tool_ticket_id(ticket_id, linear_issue_id)
        auth_ctx = authorize_write_or_raise()
        if not prompt.strip():
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``prompt`` must be non-empty.",
            )

        pool = await get_pool()
        repo = TicketQuestionRepository(pool)
        question_id = str(uuid.uuid4())
        await repo.create(
            question_id=question_id,
            claim_token=claim_token,
            ticket_id=ticket_id,
            asker_user_id=str(auth_ctx["user_id"]),
            prompt=prompt,
            options=list(options) if options else None,
        )

        # Resolve the recipient email.
        recipient_email = slack_user_email or await _resolve_assignee_email(ticket_id)

        # Post the Slack prompt (best-effort — failure does not break
        # the blocking contract; the human can still answer via the
        # kanban once we ship NEU-6).
        deps = _get_fanout_deps()
        slack_message_ts: str | None = None
        if deps.slack_client is not None and recipient_email:
            try:
                slack_message_ts = await _post_question_to_slack(
                    slack_client=deps.slack_client,
                    assignee_email=recipient_email,
                    ticket_id=ticket_id,
                    question_id=question_id,
                    prompt=prompt,
                    options=options,
                )
            except Exception as exc:  # noqa: BLE001 — fan-out resilient
                logger.warning(
                    "orchestrator_mcp.ask_user_question_slack_failed",
                    question_id=question_id,
                    error=f"{type(exc).__name__}: {exc}",
                )
        else:
            # NEURA-617: explicit log for the silent pre-condition skip so
            # operators can grep for "why didn't the DM fire" without
            # poking at the DB. Two distinct reasons get distinct codes.
            reason = "no_slack_client" if deps.slack_client is None else "no_recipient_email"
            logger.warning(
                "orchestrator_mcp.ask_user_question_slack_skipped",
                reason=reason,
                question_id=question_id,
                ticket_id=ticket_id,
                email=recipient_email,
            )
        if slack_message_ts:
            await repo.set_slack_message_ts(question_id, slack_message_ts)

        # Short-poll fallback — env-gated per ADR-0018 §Decision 3.
        if _long_poll_disabled():
            return {
                "question_id": question_id,
                "wait_with": "wait_for_answer",
            }

        # Indefinite-blocking long-poll mode. Wrap the wait in
        # ``await_with_keepalive`` so Cloudflare/Railway see chunked
        # progress notifications every interval and never close the
        # connection idle.
        return await _block_until_answered(
            question_id=question_id,
            ctx=ctx,
            repo=repo,
            timeout_seconds=None,
        )

    # ------------------------------------------------------------------
    # wait_for_answer (NEU-5)
    # ------------------------------------------------------------------

    @mcp.tool(
        name="wait_for_answer",
        description=(
            _deprecated("wait_for_answer")
            + "Bounded-wait companion to ``ask_user_question``. Re-binds "
            "to an existing ``question_id`` and either returns the "
            "cached answer immediately (idempotent), waits up to "
            "``max_wait_seconds`` for a fresh answer (with keep-alive "
            "progress notifications), or returns ``{status: 'timeout'}`` "
            "when the wait expires."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("wait_for_answer")
    async def wait_for_answer(  # type: ignore[no-untyped-def]
        question_id: str,
        ctx: Context | None = None,
        max_wait_seconds: int = 1800,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        authorize_write_or_raise()
        if max_wait_seconds <= 0:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``max_wait_seconds`` must be > 0.",
            )

        pool = await get_pool()
        repo = TicketQuestionRepository(pool)
        existing = await repo.get(question_id)
        if existing is None:
            raise MCPToolError(
                category="client",
                code="not_found",
                message=f"No question with question_id={question_id}.",
            )
        # Idempotent — cached answer wins.
        if existing.answered_at is not None and existing.answer is not None:
            return {
                "answer": existing.answer,
                "answered_at": existing.answered_at.isoformat(),
                "answered_by": str(existing.answered_by_user_id or ""),
            }

        return await _block_until_answered(
            question_id=question_id,
            ctx=ctx,
            repo=repo,
            timeout_seconds=max_wait_seconds,
        )

    return mcp


# ---------------------------------------------------------------------------
# ask_user_question helpers (NEU-5)
# ---------------------------------------------------------------------------


def _long_poll_disabled() -> bool:
    """Return True iff ``MCP_LONG_POLL_DISABLED`` is set to a truthy string."""
    val = os.environ.get("MCP_LONG_POLL_DISABLED", "").strip().lower()
    return val in ("1", "true", "yes", "on")


def _keepalive_interval_seconds() -> float:
    """Resolve the keep-alive cadence from env (or fall back to the default)."""
    raw = os.environ.get("MCP_KEEPALIVE_INTERVAL_SECONDS", "").strip()
    if not raw:
        return DEFAULT_KEEPALIVE_INTERVAL_SECONDS
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_KEEPALIVE_INTERVAL_SECONDS
    return value if value > 0 else DEFAULT_KEEPALIVE_INTERVAL_SECONDS


def _question_blocks(
    *, question_id: str, prompt: str, options: list[str] | None
) -> list[dict[str, Any]]:
    """Build a Slack Block Kit message body for a question.

    Short option lists become button actions; longer lists or
    unstructured questions become a "Reply" button that opens a modal
    (the modal itself is opened by the Slack interactivity webhook,
    so the button's ``value`` carries the bare question_id without
    an answer).
    """
    body = f":question: *Agent needs your input* — question for ticket\n\n>{prompt[:2000]}"
    blocks: list[dict[str, Any]] = [{"type": "section", "text": {"type": "mrkdwn", "text": body}}]
    if options and len(options) <= 5:
        action_blocks = [
            {
                "type": "button",
                "text": {"type": "plain_text", "text": opt[:75], "emoji": True},
                "value": f"{question_id}:{opt[:75]}",
                "action_id": f"answer_option_{i}",
            }
            for i, opt in enumerate(options)
        ]
        blocks.append(
            {
                "type": "actions",
                "block_id": f"question:{question_id}",
                "elements": action_blocks,
            }
        )
    else:
        # Encourage the user to reply in-thread; the interactivity
        # webhook treats a thread reply via Reply button as a modal.
        blocks.append(
            {
                "type": "actions",
                "block_id": f"question:{question_id}",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Reply", "emoji": True},
                        "value": question_id,
                        "action_id": "open_answer_modal",
                    }
                ],
            }
        )
    return blocks


async def _post_question_to_slack(
    *,
    slack_client: Any,
    assignee_email: str,
    ticket_id: str,
    question_id: str,
    prompt: str,
    options: list[str] | None,
) -> str | None:
    """Post the question to the assignee's Slack DM. Returns the message ts.

    Every early-return branch emits a ``logger.warning`` (NEURA-617) so a
    misconfigured email, a deactivated Slack user, or a closed DM channel
    is greppable in Railway logs instead of silently producing a
    ``ticket_question`` row with ``slack_message_ts IS NULL``.
    """
    user_id = await slack_client.lookup_user_by_email(assignee_email)
    if not user_id:
        logger.warning(
            "orchestrator_mcp.ask_user_question_slack_skipped",
            reason="lookup_user_by_email_returned_none",
            question_id=question_id,
            ticket_id=ticket_id,
            email=assignee_email,
        )
        return None
    channel = await slack_client.open_dm(user_id)
    if not channel:
        logger.warning(
            "orchestrator_mcp.ask_user_question_slack_skipped",
            reason="open_dm_returned_none",
            question_id=question_id,
            ticket_id=ticket_id,
            email=assignee_email,
            slack_user_id=user_id,
        )
        return None
    blocks = _question_blocks(question_id=question_id, prompt=prompt, options=options)
    resp = await slack_client.post_blocks(
        channel=channel,
        text=f"Question on {ticket_id}: {prompt[:200]}",
        blocks=blocks,
        thread_ts=None,
    )
    if isinstance(resp, dict):
        ts = resp.get("ts")
        if ts:
            return str(ts)
        logger.warning(
            "orchestrator_mcp.ask_user_question_slack_skipped",
            reason="post_blocks_response_missing_ts",
            question_id=question_id,
            ticket_id=ticket_id,
            email=assignee_email,
            slack_user_id=user_id,
            channel=channel,
            resp_keys=sorted(resp.keys()),
        )
        return None
    logger.warning(
        "orchestrator_mcp.ask_user_question_slack_skipped",
        reason="post_blocks_returned_non_dict",
        question_id=question_id,
        ticket_id=ticket_id,
        email=assignee_email,
        slack_user_id=user_id,
        channel=channel,
        resp_type=type(resp).__name__,
    )
    return None


async def _block_until_answered(
    *,
    question_id: str,
    ctx: Context | None,
    repo: TicketQuestionRepository,
    timeout_seconds: int | None,
) -> dict[str, Any]:
    """Wait for the question's answer with keep-alive progress notifications.

    ``timeout_seconds=None`` blocks indefinitely (long-poll mode).
    A positive integer caps the wait and returns
    ``{"status": "timeout"}`` on expiry (``wait_for_answer`` semantics).

    On client disconnect, the row is released with
    ``released_reason='client_disconnect'`` and ``CancelledError``
    is re-raised so the MCP layer surfaces the cancellation.
    """
    event = question_waiter.register_waiter(question_id)
    interval = _keepalive_interval_seconds()

    async def _send_progress(tick: int) -> None:
        if ctx is None:
            return
        try:
            await ctx.report_progress(progress=float(tick))
        except Exception as exc:  # noqa: BLE001 — never let progress kill us
            logger.warning(
                "orchestrator_mcp.progress_failed",
                question_id=question_id,
                tick=tick,
                error=f"{type(exc).__name__}: {exc}",
            )

    async def _is_disconnected() -> bool:
        # FastMCP does not expose a stable disconnect predicate; the
        # session itself raises CancelledError when the transport
        # closes. We probe the request meta as a best-effort signal —
        # most clients keep a stable progressToken across the call, so
        # its disappearance is a reliable disconnect indicator.
        if ctx is None:
            return False
        try:
            request_ctx = ctx.request_context
        except Exception:  # noqa: BLE001
            return False
        # ``request_context`` may raise if the session is gone.
        return request_ctx is None

    async def _wait_for_event() -> dict[str, Any]:
        if timeout_seconds is None:
            await event.wait()
        else:
            try:
                await asyncio.wait_for(event.wait(), timeout=timeout_seconds)
            except TimeoutError:
                return {"status": "timeout"}
        payload = question_waiter.get_pending_answer(question_id)
        if payload is None:
            # Event fired without payload — fall back to DB.
            row = await repo.get(question_id)
            if row is not None and row.answered_at is not None:
                payload = {
                    "answer": row.answer or "",
                    "answered_at": row.answered_at.isoformat(),
                    "answered_by": str(row.answered_by_user_id or ""),
                }
            else:
                payload = {"status": "timeout"}
        question_waiter.discard(question_id)
        return dict(payload)

    try:
        return await await_with_keepalive(
            _wait_for_event(),
            send_progress=_send_progress,
            interval_seconds=interval,
            is_disconnected=_is_disconnected,
        )
    except asyncio.CancelledError:
        # Client disconnect — release the question row with the right
        # reason so the audit trail records why the wait ended.
        try:
            await repo.release(question_id, "client_disconnect")
        except Exception as exc:  # noqa: BLE001 — never mask the cancel
            logger.warning(
                "orchestrator_mcp.disconnect_release_failed",
                question_id=question_id,
                error=f"{type(exc).__name__}: {exc}",
            )
        question_waiter.discard(question_id)
        raise


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _repo_dump(row: TicketRepoLink) -> dict[str, Any]:
    return row.model_dump(mode="json")


def _progress_dump(row: TicketProgress) -> dict[str, Any]:
    return row.model_dump(mode="json")


def _learning_dump(row: TicketLearning) -> dict[str, Any]:
    return row.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Public registration entrypoint
# ---------------------------------------------------------------------------


def register_agent_orchestrator_mcp(app: FastAPI) -> FastMCP:
    """Wire the agent-orchestrator MCP server onto ``app``.

    Side effects mirror :func:`neura.agent_workbench.evidence_mcp.register_pr_evidence_mcp`:

    - Mount an ASGI sub-app at ``/mcp/agent-orchestrator`` behind
      :class:`BearerAuthASGIMiddleware`.
    - Register ``/mcp/agent-orchestrator/health`` and
      ``/mcp/agent-orchestrator/ready`` JSON probes behind the same
      bearer-auth requirement.
    - Register ``/mcp/agent-orchestrator/setup`` and
      ``/.well-known/mcp/agent-orchestrator`` as public unauthenticated
      markdown routes.
    - Wire ``mcp.session_manager.run()`` into the FastAPI lifespan via
      ``app.state.mcp_session_starters`` so the Streamable HTTP transport
      task group is alive before any JSON-RPC request lands.
    """
    mcp = _build_mcp()
    tool_count = len(mcp._tool_manager.list_tools())  # type: ignore[attr-defined]

    # NEU-4 / NEURA-617: stash the FastAPI app reference so the fan-out
    # deps can be resolved lazily on every call. The original
    # implementation snapshotted ``app.state.ctx`` into a module-level
    # ``FanoutDeps`` *here*, but ``main.py`` mounts the four
    # ``register_*_mcp(application)`` calls BEFORE
    # ``application.state.ctx = ctx`` lands — so the snapshot was always
    # an empty :class:`FanoutDeps`, silently disabling Slack DMs from
    # ``ask_user_question`` and Linear fan-out from ``post_progress`` /
    # ``claim_ticket``. Looking up ``app.state.ctx`` on every call
    # (see :func:`_get_fanout_deps`) makes the ordering moot.
    global _FANOUT_APP
    _FANOUT_APP = app

    @app.get(f"{_MOUNT_PATH}/health", include_in_schema=False)
    async def agent_orchestrator_mcp_health(request: Request) -> Response:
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
    async def agent_orchestrator_mcp_ready(request: Request) -> Response:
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
    def agent_orchestrator_mcp_public_setup() -> Response:
        return _public_setup_response()

    @app.get(
        "/.well-known/mcp/agent-orchestrator",
        response_class=PlainTextResponse,
        include_in_schema=False,
    )
    def agent_orchestrator_mcp_public_setup_well_known() -> Response:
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

    # Pool close is idempotent — registering on multiple servers is harmless.
    @app.on_event("shutdown")
    async def _close_agent_orchestrator_pool() -> None:
        await close_pool()

    logger.info(
        "agent_orchestrator_mcp.registered",
        mount_path=_MOUNT_PATH,
        transport="streamable_http",
        tool_count=tool_count,
    )
    return mcp


# ---------------------------------------------------------------------------
# Health snapshot
# ---------------------------------------------------------------------------


async def _build_health_snapshot(tool_count: int) -> dict[str, Any]:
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
    """SELECT 1 with a 2s timeout, plus a pool-state snapshot."""
    import asyncio

    try:
        pool = await get_pool()
    except AgentWorkbenchNotConfiguredError as exc:
        return {
            "status": "degraded",
            "pool_status": await pool_status(),
            "error": str(exc),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "degraded",
            "pool_status": await pool_status(),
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


# ---------------------------------------------------------------------------
# Setup-doc loader (mirrors pr_evidence_setup + agent_memory_setup)
# ---------------------------------------------------------------------------


_SETUP_DOC_PATH = Path(__file__).resolve().parent / "docs" / "agent_orchestrator_setup.md"


def _load_setup_doc() -> tuple[str | None, str | None]:
    try:
        return _SETUP_DOC_PATH.read_text(encoding="utf-8"), None
    except FileNotFoundError:
        return None, "setup-doc file missing on disk"
    except Exception as exc:  # noqa: BLE001 — startup resilience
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


__all__ = [
    "ASK_USER_QUESTION_CONTRACT",
    "register_agent_orchestrator_mcp",
]
