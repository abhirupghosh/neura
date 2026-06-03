"""Allow newer code-agent telemetry event classes.

Revision ID: 054
Revises: 053
Create Date: 2026-06-02

The telemetry daemon now sees Codex / agent-runtime frames beyond the
original 12-event MVP list. Keeping the raw table CHECK constrained to
the MVP vocabulary causes one unsupported event to reject its whole
batch, which can hide otherwise valid sessions shipped in the same
request.
"""

from __future__ import annotations

from alembic import op

revision = "054"
down_revision = "053"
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


def upgrade() -> None:
    if not _is_postgres():
        return

    op.drop_constraint(
        "ck_telemetry_events_type",
        "telemetry_events",
        type_="check",
    )
    op.create_check_constraint(
        "ck_telemetry_events_type",
        "telemetry_events",
        _in_list("type", _EVENT_TYPES),
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    original = _EVENT_TYPES[:12]
    op.drop_constraint(
        "ck_telemetry_events_type",
        "telemetry_events",
        type_="check",
    )
    op.create_check_constraint(
        "ck_telemetry_events_type",
        "telemetry_events",
        _in_list("type", original),
    )
