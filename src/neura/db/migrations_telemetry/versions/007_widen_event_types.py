"""Allow newer code-agent telemetry event classes.

Revision ID: 007
Revises: 006
Create Date: 2026-06-02

The dedicated telemetry DB must accept newer Codex / agent-runtime
frames without rejecting an entire uploaded batch. Raw rows are kept
append-only; derivation can project unsupported classes generically and
specific extractors can evolve independently.
"""

from __future__ import annotations

from alembic import op

revision = "007"
down_revision = "006"
branch_labels = None
depends_on = None

_EVENT_TYPES = (
    "user_message",
    "assistant_message",
    "system_message",
    "tool_call",
    "tool_result",
    "subagent_spawn",
    "permission_mode_change",
    "plan_update",
    "interruption",
    "agent_question",
    "hook_event",
    "tool_denial",
    "session_meta",
    "turn_context",
    "mcp_call",
    "attachment",
    "response_item",
    "event_msg",
    "exec_command_begin",
    "exec_command_end",
    "patch_apply",
    "reasoning",
    "token_usage",
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


def _replace_check(table: str, constraint: str, column: str, values: tuple[str, ...]) -> None:
    op.drop_constraint(constraint, table, type_="check")
    op.create_check_constraint(constraint, table, _in_list(column, values))


def upgrade() -> None:
    if not _is_postgres():
        return

    _replace_check(
        "telemetry_events",
        "ck_telemetry_events_type",
        "type",
        _EVENT_TYPES,
    )
    _replace_check(
        "telemetry_fact_events",
        "ck_telemetry_fact_events_event_type",
        "event_type",
        _EVENT_TYPES,
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    original = _EVENT_TYPES[:12]
    _replace_check(
        "telemetry_fact_events",
        "ck_telemetry_fact_events_event_type",
        "event_type",
        original,
    )
    _replace_check(
        "telemetry_events",
        "ck_telemetry_events_type",
        "type",
        original,
    )
