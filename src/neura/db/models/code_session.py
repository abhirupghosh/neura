"""Code-session model dataclasses (project 015 — Background Coding Harness, P1).

Mirrors the row shape of the ``code_sessions`` and ``code_session_events``
tables added by migration ``050_code_session``. See
``docs/projects/015-background-coding-harness/spec.md`` §Scope (the Data
layer row) and §Per-user Codex credentials for the source of truth, and
ADR-0022 for the binding architecture context.

Dataclass conventions follow ``src/neura/db/models/automation.py``:

* IDs are stringified UUIDs (matches the codebase convention even though
  the DB stores real ``UUID`` types on these tables).
* Enum-like columns surface as :class:`typing.Literal` aliases; the DB
  enforces them with ``CHECK`` constraints (the same posture
  ``automations.scope`` takes), not native Postgres ``ENUM`` types — this
  keeps additive value changes a one-line constraint swap rather than an
  ``ALTER TYPE`` dance.
* JSONB columns surface as ``dict[str, Any]`` after the repo decode step.
* ``cost_usd`` is :class:`decimal.Decimal` to preserve the
  ``NUMERIC(12,6)`` precision.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

# Where a session came from. Linear assign/@mention + Slack @mention/DM +
# cron are the v1 triggers; ``manual`` covers API/CLI-initiated runs.
CodeSessionTriggerSource = Literal["linear", "slack", "cron", "manual", "github"]

# In-sandbox agent runtime. Codex CLI (ChatGPT-account OAuth) is the day-1
# default; OpenCode + Pi + Claude are imaged and provider-selectable per
# task (P2 — see spec §Phased delivery).
CodeSessionRuntime = Literal["codex", "opencode", "pi", "claude"]

# Lifecycle of a single coding session. ``pending`` → ``dispatched`` (arq
# job enqueued) → ``running`` (sandbox up, agent working) → ``pushed`` (PR
# opened) → ``in_review`` (Linear moved to In Review — the autonomy stop)
# → ``released`` (orchestrator claim released, terminal). ``failed`` is the
# terminal error state from any prior state.
CodeSessionStatus = Literal[
    "pending",
    "dispatched",
    "running",
    "pushed",
    "in_review",
    "failed",
    "released",
]


@dataclass
class CodeSession:
    """Represents one row in the ``code_sessions`` table.

    See migration ``050_code_session`` for column semantics; this
    dataclass is a one-for-one mirror of the row shape after JSONB fields
    are decoded by the repository layer.

    ``actor_user_id`` is whoever triggered the session (Linear
    assignee/mentioner, Slack author, automation owner). Per spec
    §Per-user Codex credentials a session runs on the *actor's* Codex
    subscription and PRs are attributed to them.

    ``model_config`` is the per-task runtime/model selection blob;
    ``error`` is a structured failure payload (only set when
    ``status='failed'``).
    """

    id: str
    actor_user_id: str
    trigger_source: CodeSessionTriggerSource
    ticket_id: str | None
    repo_full_name: str
    branch: str | None
    runtime: CodeSessionRuntime
    status: CodeSessionStatus
    sandbox_id: str | None
    snapshot_id: str | None
    claim_token: str | None
    pr_url: str | None
    model_config: dict[str, Any] | None
    cost_usd: Decimal | None
    error: dict[str, Any] | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


@dataclass
class CodeSessionEvent:
    """Represents one row in the ``code_session_events`` table.

    Append-only per-session event log. ``seq`` is a monotonic 0-based
    counter scoped to ``session_id`` (assigned by the repository's
    :meth:`append_event` inside a transaction), giving a stable replay
    order independent of clock skew on ``ts``. ``payload`` is a free-form
    JSONB blob whose shape is keyed off ``type`` (lifecycle transition,
    tool call, progress, bridge event, …).
    """

    id: str
    session_id: str
    seq: int
    type: str
    payload: dict[str, Any]
    ts: datetime
