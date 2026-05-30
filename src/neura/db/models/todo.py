"""To-do layer model dataclasses (project 016 — Neura To-Do Layer, v1).

Mirrors the row shape of the four tables added by migration
``051_todo_layer``: ``todos``, ``todo_events``, ``todo_sources``, and
``todo_priority_factors``. See
``docs/projects/016-neura-todo-layer/spec.md`` §The schema (the "aha")
for the source of truth, and the in-tree ``code_session`` +
``code_session_events`` pair (project 015, migration 050) for the
projection + append-only-log precedent this schema mirrors.

Dataclass conventions follow ``src/neura/db/models/code_session.py`` and
``src/neura/db/models/automation.py``:

* IDs are stringified UUIDs (matches the codebase convention even though
  the DB stores real ``UUID`` types on these tables).
* Enum-like columns surface as :class:`typing.Literal` aliases; the DB
  enforces them with ``CHECK`` constraints — never native Postgres
  ``ENUM`` types — so an additive value is a one-line constraint swap
  rather than an ``ALTER TYPE`` dance.
* JSONB columns (``todo_events.payload``) surface as ``dict[str, Any]``
  after the repo decode step.
* ``priority_score`` is :class:`decimal.Decimal` to preserve the
  ``NUMERIC`` precision; it is **computed at read time** as a fold over
  ``todo_priority_factors`` (deadline-proximity in v1) and is never
  persisted on the ``todos`` row — see the repository's read path.
* ``confidence`` (for inferred to-dos) is also :class:`decimal.Decimal`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

# Lifecycle of a to-do. ``suggested`` = inferred, awaiting confirmation;
# ``active`` = a live commitment ('confirmed' folds into 'active');
# ``snoozed`` = deferred until ``defer_until`` (reads as ``active`` once
# that instant has elapsed); ``done`` / ``dismissed`` are terminal.
TodoStatus = Literal["suggested", "active", "snoozed", "done", "dismissed"]

# Append-only event kinds on ``todo_events``. The full target set from the
# spec; v1 emits the lifecycle subset (captured/inferred/confirmed/edited/
# due_set/snoozed/factor_observed/completed/dismissed). The remaining kinds
# (reprioritized/attachment_added/promoted_to_linear/action_taken) are
# reserved so later additive features need no new constraint churn beyond a
# one-line swap.
TodoEventKind = Literal[
    "captured",
    "inferred",
    "confirmed",
    "edited",
    "due_set",
    "reprioritized",
    "snoozed",
    "factor_observed",
    "attachment_added",
    "promoted_to_linear",
    "action_taken",
    "completed",
    "dismissed",
]

# Who caused an event. ``user`` = the owner acting; ``neura`` = the agent
# acting on the owner's behalf (the PA endgame); ``system`` = automated
# bookkeeping (e.g. the 7-day auto-dismiss).
TodoActor = Literal["user", "neura", "system"]

# Where a captured commitment came from. v1 ships ``slack`` + ``manual``;
# the remaining values are reserved for future sources without a migration.
TodoSourceType = Literal["slack", "notion", "linear", "manual", "gmail", "calendar"]

# Urgency × importance inputs. v1 populates only ``deadline_proximity``;
# the rest are reserved so a smarter priority model reads more factor rows
# and re-derives without overwriting history or touching the schema.
TodoFactorType = Literal[
    "deadline_proximity",
    "requester_seniority",
    "explicit_urgency",
    "blocking_others",
]


@dataclass
class Todo:
    """Represents one row in the ``todos`` current-state projection.

    See migration ``051_todo_layer`` for column semantics; this dataclass
    is a one-for-one mirror of the row shape after the repository layer
    decodes JSONB and folds the read-time fields.

    ``priority_score`` is **not** a stored column — it is computed at read
    time by the repository as a fold over ``todo_priority_factors`` (so a
    time-dependent deadline-proximity factor never goes stale). It is
    ``None`` on a row that has no factors.

    ``completed_at`` / ``completed_by`` are **derived** from the terminal
    ``completed`` / ``dismissed`` event (its ``occurred_at`` and its
    ``actor_user_id``), not written directly — the append-only log stays
    the source of truth.

    ``parent_todo_id`` and ``project_id`` are nullable forward-compat
    columns; sub-tasks (``todo_links``) and projects (``todo_projects``)
    are deferred, so v1 always leaves them ``None``.
    """

    id: str
    owner_user_id: str
    title: str
    notes: str | None
    status: TodoStatus
    due_at: datetime | None
    due_is_inferred: bool
    defer_until: datetime | None
    confidence: Decimal | None
    parent_todo_id: str | None
    project_id: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    completed_by: str | None
    priority_score: Decimal | None


@dataclass
class TodoEvent:
    """Represents one row in the ``todo_events`` append-only log.

    This log is the source of truth for history, audit, and re-derivation.
    ``seq`` is a monotonic 0-based counter scoped to ``todo_id`` (assigned
    by the repository inside the same transaction as the projection write),
    giving a stable replay order independent of clock skew on
    ``occurred_at``. ``payload`` is a free-form JSONB blob keyed off
    ``kind`` (e.g. ``{"confidence": 0.7}`` on ``inferred``, the diff on
    ``edited``).

    ``actor`` is the event class (user/neura/system); ``actor_user_id`` is
    the concrete Neura user when one is known (``None`` for ``system``).
    """

    id: str
    todo_id: str
    seq: int
    kind: TodoEventKind
    actor: TodoActor
    actor_user_id: str | None
    payload: dict[str, Any]
    occurred_at: datetime


@dataclass
class TodoSource:
    """Represents one row in the ``todo_sources`` table.

    MANY per todo — the same commitment captured from Slack *and* a Notion
    minute is two ``todo_sources`` rows on one ``todos`` row, so provenance
    is never lost (this is the dedup key when future sources land; no dedup
    algorithm ships in v1 — single source per todo).

    ``raw_excerpt`` is owner-scoped (the verbatim snippet that triggered the
    capture). ``source_ref`` is a deep link back to the origin (e.g. a Slack
    permalink). ``captured_via`` records the capture path (e.g. ``@mention``,
    ``manual``).
    """

    id: str
    todo_id: str
    source_type: TodoSourceType
    source_ref: str | None
    raw_excerpt: str | None
    captured_via: str | None
    captured_at: datetime


@dataclass
class TodoPriorityFactor:
    """Represents one row in the ``todo_priority_factors`` table.

    Recomputable urgency × importance inputs. v1 populates only
    ``deadline_proximity``. ``value`` and ``weight`` are
    :class:`decimal.Decimal` (``NUMERIC``) inputs to the read-time fold the
    repository performs to derive ``Todo.priority_score`` — historical rows
    are never overwritten; a smarter model simply observes more factors.
    """

    id: str
    todo_id: str
    factor_type: TodoFactorType
    value: Decimal
    weight: Decimal
    observed_at: datetime
