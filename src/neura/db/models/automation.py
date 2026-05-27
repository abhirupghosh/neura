"""Automation model dataclasses (project 014).

Mirrors the row shape of the ``automations`` and ``automation_runs``
tables added by migration ``041_automations``. See
``docs/projects/014-automations/spec.md`` §Data model for the source of
truth and ADRs ``0019-automation-run-is-a-chat`` (§1) +
``0020-hybrid-automation-recipe-storage`` (§3) for the binding context.

Dataclass conventions follow ``src/neura/db/models/conversation.py``:

* IDs are stringified UUIDs (matches the codebase convention even
  though the DB stores real ``UUID`` types on these tables).
* JSONB columns surface as ``dict[str, Any]`` after the repo decode
  step.
* ``cost_usd`` is :class:`decimal.Decimal` to preserve the
  ``NUMERIC(12,6)`` precision.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

AutomationScope = Literal["org", "user"]
AutomationStatus = Literal[
    "queued",
    "running",
    "succeeded",
    "failed",
    "cancelled",
    "succeeded_with_truncation",
    "succeeded_with_fallback",
]


@dataclass
class Automation:
    """Represents one row in the ``automations`` table.

    See migration ``041_automations`` for column semantics; this
    dataclass is a one-for-one mirror of the row shape after JSONB
    fields are decoded by the repository layer.
    """

    id: str
    kind: str
    kind_version: int
    scope: AutomationScope
    owner_user_id: str
    name: str
    description: str | None
    schedule_cron: str
    schedule_tz: str
    next_run_at: datetime
    paused: bool
    inputs: dict[str, Any]
    model_config: dict[str, Any]
    tool_grants: dict[str, Any]
    fan_out: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


@dataclass
class AutomationRun:
    """Represents one row in the ``automation_runs`` table.

    ``fan_out_key`` is the empty string ``''`` for leaf (non-fan-out)
    runs so the natural-key unique constraint works without a partial
    index — see migration ``041_automations`` and ADR-0019 §1.

    ``chat_id`` back-references ``conversations.id`` (BIGINT
    autoincrement), the persistent thread that holds the run's tool
    calls and the final structured brief per ADR-0019 §1.
    """

    id: str
    automation_id: str
    parent_run_id: str | None
    fan_out_key: str
    scheduled_for: datetime
    started_at: datetime | None
    finished_at: datetime | None
    status: AutomationStatus
    chat_id: int | None
    langfuse_trace_id: str | None
    inputs_resolved: dict[str, Any]
    fan_out_context: dict[str, Any] | None
    cost_usd: Decimal
    tokens_in: int
    tokens_out: int
    error: dict[str, Any] | None
    created_at: datetime
