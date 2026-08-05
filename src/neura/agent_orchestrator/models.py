"""Pydantic v2 models mirroring the ``agent_orchestrator`` Postgres schema.

These are the contract every MCP tool (PR 2+) and HTTP handler will
build against. Field names match the Postgres columns exactly. UUIDs
are surfaced as ``str`` (not :class:`uuid.UUID`) so JSON serialisation
is one less step and MCP tool inputs / outputs round-trip without
custom encoders.

The ``tsv`` column on ``ticket_learning`` is intentionally absent from
:class:`TicketLearning` — it's an internal index column, never part of
the API response.

Mirrors the shape of :mod:`neura.agent_workbench.models` so the two
modules stay symmetric for downstream tooling.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Enums (Literal aliases — mirror the CHECK constraints in migration 037)
# ---------------------------------------------------------------------------

ReleasedReason = Literal[
    "manual_release",
    "heartbeat_timeout",
    "workflow_terminal",
    "client_disconnect",
]
"""Allowed ``ticket_claim.released_reason`` values."""

LearningKind = Literal[
    "root_cause",
    "pattern",
    "surprise",
    "gotcha",
    "decision",
    "reference",
]
"""Allowed ``ticket_learning.kind`` values."""

LearningSeverity = Literal["info", "warn", "blocker"]
"""Allowed ``ticket_learning.severity`` values."""

RankedBy = Literal["ts_rank", "recency"]
"""Discriminator returned by :meth:`TicketLearningRepository.search`."""


class _TicketIdCompat:
    """Phase C: expose legacy ``linear_issue_id`` alias on ticket-scoped models."""

    @property
    def linear_issue_id(self) -> str:  # type: ignore[override]
        return self.ticket_id  # type: ignore[attr-defined]

    def model_dump(self, *args: Any, **kwargs: Any) -> dict[str, Any]:  # type: ignore[override]
        data = super().model_dump(*args, **kwargs)  # type: ignore[misc]
        # Keep legacy key for one release so kanban / MCP clients keep working.
        if "ticket_id" in data and "linear_issue_id" not in data:
            data["linear_issue_id"] = data["ticket_id"]
        return data



# ---------------------------------------------------------------------------
# ticket_claim
# ---------------------------------------------------------------------------


class TicketClaim(_TicketIdCompat, BaseModel):
    """An attempt to claim a Linear ticket for one agent session.

    At most one row per ``ticket_id`` has ``released_at IS NULL``
    — enforced by the ``uq_ticket_claim_active`` unique partial index
    (see ADR-0017).
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str | None = None
    ticket_id: str
    claim_token: str
    claimed_by_user_id: str
    claimed_at: datetime
    last_heartbeat_at: datetime
    released_at: datetime | None = None
    released_reason: ReleasedReason | None = None
    claim_ttl_seconds: int = 1800
    metadata: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# ticket_repos
# ---------------------------------------------------------------------------


class TicketRepoLink(_TicketIdCompat, BaseModel):
    """One repository linked to a Linear ticket.

    The same ``ticket_id`` can have many rows, one per repo the
    agents touch (e.g. ``abhirupghosh/neura`` +
    ``abhirupghosh/frontend``). ``(ticket_id, repo_full_name)``
    is unique.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    repo_full_name: str
    added_at: datetime
    added_by_user_id: str | None = None


# ---------------------------------------------------------------------------
# ticket_progress
# ---------------------------------------------------------------------------


class TicketProgress(_TicketIdCompat, BaseModel):
    """Append-only structured progress update on a Linear ticket.

    ``claim_token`` is nullable so progress can be posted even after the
    claim is released (e.g. a final "released" note). The ``slack_*`` /
    ``linear_comment_id`` / ``mirrored_to_*`` fields land in
    migration 038 (project 013 / NEU-4) so the fan-out coroutine can
    record where the row was mirrored.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    claim_token: str | None = None
    ticket_id: str
    agent_user_id: str
    summary: str
    details: str | None = None
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime
    slack_thread_ts: str | None = None
    slack_channel: str | None = None
    linear_comment_id: str | None = None
    mirrored_to_linear: bool = False
    mirrored_to_slack: bool = False


# ---------------------------------------------------------------------------
# ticket_question
# ---------------------------------------------------------------------------


class TicketQuestion(_TicketIdCompat, BaseModel):
    """A blocking ``ask_user_question`` row.

    PR 4 fills ``slack_message_ts`` when the Block Kit modal is posted
    and ``answer`` / ``answered_at`` / ``answered_by_user_id`` when the
    Slack interactivity webhook fires.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    question_id: str
    claim_token: str | None = None
    ticket_id: str
    asker_user_id: str
    prompt: str
    options: dict[str, Any] | list[Any] | None = None
    slack_message_ts: str | None = None
    answered_at: datetime | None = None
    answer: str | None = None
    answered_by_user_id: str | None = None
    released_at: datetime | None = None
    released_reason: str | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# ticket_learning
# ---------------------------------------------------------------------------


class TicketLearning(_TicketIdCompat, BaseModel):
    """Ticket-scoped agent memory row (mirrors agent_workbench.agent_learning).

    Powers the cross-PR learning carry described in project 013's
    "Carry memory across PRs on the same ticket" goal. Full-text search
    runs against the migration-managed ``tsv`` tsvector column (not
    exposed on this model).
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    agent_user_id: str
    kind: LearningKind
    severity: LearningSeverity = "info"
    title: str | None = None
    body: str
    tags: list[str] = Field(default_factory=list)
    created_at: datetime


__all__ = [
    "LearningKind",
    "LearningSeverity",
    "RankedBy",
    "ReleasedReason",
    "TicketClaim",
    "TicketLearning",
    "TicketProgress",
    "TicketQuestion",
    "TicketRepoLink",
]
