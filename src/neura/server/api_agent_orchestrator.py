"""HTTP API for the agent-orchestrator ticket detail surface (project 013).

This router serves the human-facing read side of the agent-orchestrator
substrate: a per-ticket timeline drawer and claim-history audit log.
Writes still flow through the MCP tool surface
(``POST /mcp/agent-orchestrator``).

Two endpoints:

* ``GET /api/tickets/{linear_issue_id}/timeline`` — full timeline for
  one ticket (progress + open questions + recent learnings). Used by
  the per-ticket detail drawer.
* ``GET /api/tickets/{linear_issue_id}/claim-history`` — every claim
  row (active + released) for one ticket, newest-first, with provenance
  footer fields (``source`` + ``fetched_at``).

Auth posture: every route sits behind the shared rate-limit +
api-auth dependencies (consistent with ``api_projects.py``).
Ticket-level routes do **not** require Neura project membership today —
any authenticated caller may read the orchestrator state for any
Linear issue id. Tightening this to "must own one of the linked repos"
is tracked as a follow-up.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import asyncpg
import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from neura.agent_orchestrator.repositories import (
    TicketClaimRepository,
    TicketLearningRepository,
    TicketProgressRepository,
    TicketQuestionRepository,
)
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

logger = structlog.get_logger(__name__)

agent_orchestrator_router = APIRouter(
    prefix="/api",
    tags=["agent-orchestrator"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class TimelineProgressEntry(BaseModel):
    id: str
    summary: str
    details: str | None = None
    created_at: str
    agent_user_id: str | None = None
    mirrored_to_linear: bool = False
    mirrored_to_slack: bool = False
    slack_thread_ts: str | None = None
    slack_channel: str | None = None
    linear_comment_id: str | None = None


class TimelineQuestionEntry(BaseModel):
    question_id: str
    prompt: str
    created_at: str
    slack_message_ts: str | None = None


class TimelineLearningEntry(BaseModel):
    id: str
    kind: str
    severity: str
    title: str | None = None
    body: str
    tags: list[str] = Field(default_factory=list)
    created_at: str


class TimelineResponse(BaseModel):
    linear_issue_id: str
    progress: list[TimelineProgressEntry] = Field(default_factory=list)
    open_questions: list[TimelineQuestionEntry] = Field(default_factory=list)
    learnings: list[TimelineLearningEntry] = Field(default_factory=list)


class ClaimHistoryEntry(BaseModel):
    """One claim row (active or released) for the per-ticket history view.

    Mirrors the columns the drawer renders: who held it, when, when /
    why they released. ``claimed_by_user_name`` is best-effort hydrated
    from the ``users`` table; absent name falls back to the bare uuid on
    the client so legacy agent ids don't blank out the row.
    """

    id: str
    claim_token: str
    claimed_by_user_id: str
    claimed_by_user_name: str | None = None
    claimed_at: str
    last_heartbeat_at: str
    released_at: str | None = None
    released_reason: str | None = None
    claim_ttl_seconds: int = 1800


class ClaimHistoryResponse(BaseModel):
    """Response shape for ``GET /api/tickets/{linear_issue_id}/claim-history``.

    ``entries`` is newest-first (matches the repo's ``ORDER BY claimed_at
    DESC``). ``source`` is a fixed string callers can render as a
    "source: Postgres" provenance footer so users can verify at a glance
    that the numbers are coming from the canonical state, not a stale
    proxy. ``fetched_at`` is the server-side timestamp at which the rows
    were read, also for the provenance line.
    """

    linear_issue_id: str
    entries: list[ClaimHistoryEntry] = Field(default_factory=list)
    source: str = "agent_orchestrator.ticket_claim"
    fetched_at: str = ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_user_repo(request: Request) -> Any | None:
    ctx = getattr(request.app.state, "ctx", None)
    return getattr(ctx, "user_repo", None) if ctx else None


async def _get_orchestrator_pool(request: Request) -> asyncpg.Pool:
    """Return the agent-orchestrator asyncpg pool.

    Resolution order: ``ctx.orchestrator_pool`` for tests, then the
    dedicated ``agent_orchestrator.pool`` (resolves DSN from
    ``AGENT_ORCHESTRATOR_DATABASE_URL`` → ``DATABASE_URL``). When
    neither is wired we 503 — timeline / claim-history can't render
    without DB access.

    Note: this used to fall back to ``agent_workbench.pool``, but that
    pool resolves to ``DESIGN_SYSTEM_DATABASE_URL`` (the design_system
    database). The ``agent_orchestrator`` schema lives in the main app
    database (where Alembic ran), not the design_system one. PR #189
    landed the dedicated pool for the MCP path; this function was
    missed in that diff and surfaced the same
    ``relation "agent_orchestrator.ticket_claim" does not exist`` on
    every kanban request.
    """
    ctx = getattr(request.app.state, "ctx", None)
    pool = getattr(ctx, "orchestrator_pool", None) if ctx else None
    if pool is not None:
        return pool
    try:
        from neura.agent_orchestrator.pool import get_pool

        return await get_pool()
    except Exception as exc:  # noqa: BLE001 — surface clean 503
        logger.warning("agent_orchestrator.pool_unavailable", exc_info=True)
        raise HTTPException(503, "Agent-orchestrator database not configured") from exc


def _isoformat(dt: Any) -> str | None:
    """Best-effort isoformat that handles ``None`` and naïve datetimes."""
    if dt is None:
        return None
    iso = getattr(dt, "isoformat", None)
    if callable(iso):
        return iso()
    return str(dt)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@agent_orchestrator_router.get(
    "/tickets/{linear_issue_id}/timeline",
    response_model=TimelineResponse,
)
async def get_ticket_timeline(
    linear_issue_id: str,
    request: Request,
) -> TimelineResponse:
    """Return the per-ticket detail drawer payload.

    Three lists:

    * ``progress`` — latest 50 ``ticket_progress`` rows, newest first,
      including the mirror-state flags so the UI can render a "✅ mirrored"
      vs "⚠️ skipped" indicator next to each entry.
    * ``open_questions`` — every unanswered, unreleased
      ``ticket_question`` for this ticket (ordered oldest-first so the
      assignee sees the original ask).
    * ``learnings`` — latest 10 ``ticket_learning`` rows for context.
    """
    pool = await _get_orchestrator_pool(request)

    progress_repo = TicketProgressRepository(pool)
    question_repo = TicketQuestionRepository(pool)
    learning_repo = TicketLearningRepository(pool)

    progress_rows = await progress_repo.list_for_issue(linear_issue_id, limit=50)
    open_qs = await question_repo.list_open_for_issue(linear_issue_id)
    learning_rows = await learning_repo.list_recent_for_issue(linear_issue_id, limit=10)

    return TimelineResponse(
        linear_issue_id=linear_issue_id,
        progress=[
            TimelineProgressEntry(
                id=p.id,
                summary=p.summary,
                details=p.details,
                created_at=_isoformat(p.created_at) or "",
                agent_user_id=p.agent_user_id,
                mirrored_to_linear=p.mirrored_to_linear,
                mirrored_to_slack=p.mirrored_to_slack,
                slack_thread_ts=p.slack_thread_ts,
                slack_channel=p.slack_channel,
                linear_comment_id=p.linear_comment_id,
            )
            for p in progress_rows
        ],
        open_questions=[
            TimelineQuestionEntry(
                question_id=q.question_id,
                prompt=q.prompt,
                created_at=_isoformat(q.created_at) or "",
                slack_message_ts=q.slack_message_ts,
            )
            for q in open_qs
        ],
        learnings=[
            TimelineLearningEntry(
                id=lr.id,
                kind=lr.kind,
                severity=lr.severity,
                title=lr.title,
                body=lr.body,
                tags=list(lr.tags or []),
                created_at=_isoformat(lr.created_at) or "",
            )
            for lr in learning_rows
        ],
    )


@agent_orchestrator_router.get(
    "/tickets/{linear_issue_id}/claim-history",
    response_model=ClaimHistoryResponse,
)
async def get_ticket_claim_history(
    linear_issue_id: str,
    request: Request,
    limit: int = 50,
) -> ClaimHistoryResponse:
    """Return every claim row (active + released) for one Linear ticket.

    Sources directly from ``agent_orchestrator.ticket_claim`` — the
    canonical state of "who holds this ticket". A new row is inserted on
    every successful ``claim_ticket`` because the unique partial index
    ``uq_ticket_claim_active`` only covers ``released_at IS NULL``;
    released rows live forever, so the table is the natural per-ticket
    audit log.

    The response carries a ``source`` + ``fetched_at`` pair so the
    frontend can render a "source: Postgres @ <ts>" provenance footer.
    """
    pool = await _get_orchestrator_pool(request)
    claim_repo = TicketClaimRepository(pool)
    user_repo = _get_user_repo(request)

    # Cap to a defensive upper bound — the partial index protects writes
    # but the UI is happy with the most-recent 200 even on a hot ticket.
    bounded_limit = max(1, min(int(limit), 200))
    history = await claim_repo.list_all_for_issue(linear_issue_id, limit=bounded_limit)

    # Best-effort name resolution. We cache by user_id so re-claims by
    # the same user only hit the user_repo once.
    name_cache: dict[str, str] = {}
    if user_repo is not None:
        for claim in history:
            uid = claim.claimed_by_user_id
            if uid and uid not in name_cache:
                try:
                    user = await user_repo.get_by_id(uid)
                except Exception:  # noqa: BLE001 — name lookup is non-fatal
                    user = None
                if user is not None:
                    name_cache[uid] = (
                        getattr(user, "name", None) or getattr(user, "email", None) or uid
                    )

    entries = [
        ClaimHistoryEntry(
            id=claim.id,
            claim_token=claim.claim_token,
            claimed_by_user_id=claim.claimed_by_user_id,
            claimed_by_user_name=name_cache.get(claim.claimed_by_user_id),
            claimed_at=_isoformat(claim.claimed_at) or "",
            last_heartbeat_at=_isoformat(claim.last_heartbeat_at) or "",
            released_at=_isoformat(claim.released_at),
            released_reason=claim.released_reason,
            claim_ttl_seconds=claim.claim_ttl_seconds,
        )
        for claim in history
    ]

    return ClaimHistoryResponse(
        linear_issue_id=linear_issue_id,
        entries=entries,
        source="agent_orchestrator.ticket_claim",
        fetched_at=datetime.now(UTC).isoformat(),
    )


__all__ = ["agent_orchestrator_router"]
