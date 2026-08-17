"""Chat-network session columns, edges table, and wider CHECKs.

Revision ID: 008
Revises: 007
Create Date: 2026-08-17

Locks the capture contract from abhirupghosh/neura#340:

* ``telemetry_sessions.tool`` / fact ``provider`` accept grok, cursor, devin.
* Event-type CHECKs accept ``raw_event`` plus workflow/Grok classes so a
  new JSONL line never rejects a batch.
* Session rows gain identity/graph columns (nullable, fill-when-present).
* ``telemetry_session_edges`` stores parent/workflow/A2A links.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "008"
down_revision = "007"
branch_labels = None
depends_on = None

_TOOLS = ("claude", "codex", "grok", "cursor", "devin")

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
    "raw_event",
    "workflow_started",
    "phase_changed",
    "permission_requested",
    "permission_resolved",
)

_SESSION_KINDS = ("human_root", "spawned_subagent", "workflow_run", "workflow_agent")
_SPEAKERS = ("human", "injected", "parent_agent", "teammate", "tool_result", "system")
_EDGE_RELS = (
    "spawned_subagent",
    "started_workflow",
    "workflow_spawned",
    "sidechain",
    "agent_message",
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


def _replace_check(table: str, constraint: str, expr: str) -> None:
    op.drop_constraint(constraint, table, type_="check")
    op.create_check_constraint(constraint, table, expr)


def upgrade() -> None:
    if not _is_postgres():
        return

    _replace_check(
        "telemetry_sessions",
        "ck_telemetry_sessions_tool",
        _in_list("tool", _TOOLS),
    )
    _replace_check(
        "telemetry_events",
        "ck_telemetry_events_type",
        _in_list("type", _EVENT_TYPES),
    )
    _replace_check(
        "telemetry_fact_events",
        "ck_telemetry_fact_events_event_type",
        _in_list("event_type", _EVENT_TYPES),
    )
    _replace_check(
        "telemetry_fact_events",
        "ck_telemetry_fact_events_provider",
        _in_list("provider", _TOOLS),
    )
    _replace_check(
        "telemetry_fact_sessions",
        "ck_telemetry_fact_sessions_provider",
        _in_list("provider", _TOOLS),
    )

    op.add_column("telemetry_sessions", sa.Column("kind", sa.Text(), nullable=True))
    op.add_column("telemetry_sessions", sa.Column("family_id", sa.Text(), nullable=True))
    op.add_column("telemetry_sessions", sa.Column("parent_external_id", sa.Text(), nullable=True))
    op.add_column("telemetry_sessions", sa.Column("workflow_id", sa.Text(), nullable=True))
    op.add_column("telemetry_sessions", sa.Column("nick", sa.Text(), nullable=True))
    op.add_column("telemetry_sessions", sa.Column("agent_path", sa.Text(), nullable=True))
    op.add_column("telemetry_sessions", sa.Column("originator", sa.Text(), nullable=True))
    op.add_column("telemetry_sessions", sa.Column("github_issue", sa.Text(), nullable=True))
    op.add_column("telemetry_sessions", sa.Column("first_speaker", sa.Text(), nullable=True))
    op.add_column("telemetry_sessions", sa.Column("first_prompt_preview", sa.Text(), nullable=True))

    op.create_check_constraint(
        "ck_telemetry_sessions_kind",
        "telemetry_sessions",
        f"kind IS NULL OR {_in_list('kind', _SESSION_KINDS)}",
    )
    op.create_check_constraint(
        "ck_telemetry_sessions_first_speaker",
        "telemetry_sessions",
        f"first_speaker IS NULL OR {_in_list('first_speaker', _SPEAKERS)}",
    )
    op.create_index(
        "ix_telemetry_sessions_family",
        "telemetry_sessions",
        ["user_id", "tool", "family_id"],
    )
    op.create_index(
        "ix_telemetry_sessions_parent",
        "telemetry_sessions",
        ["user_id", "tool", "parent_external_id"],
    )
    op.create_index(
        "ix_telemetry_sessions_github_issue",
        "telemetry_sessions",
        ["github_issue"],
    )

    op.create_table(
        "telemetry_session_edges",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("src_external_id", sa.Text(), nullable=False),
        sa.Column("dst_external_id", sa.Text(), nullable=False),
        sa.Column("rel", sa.Text(), nullable=False),
        sa.Column("via", sa.Text(), nullable=True),
        sa.Column("label", sa.Text(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(_in_list("tool", _TOOLS), name="ck_telemetry_session_edges_tool"),
        sa.CheckConstraint(_in_list("rel", _EDGE_RELS), name="ck_telemetry_session_edges_rel"),
        sa.UniqueConstraint(
            "user_id",
            "tool",
            "src_external_id",
            "dst_external_id",
            "rel",
            name="uq_telemetry_session_edges_link",
        ),
    )
    op.create_index(
        "ix_telemetry_session_edges_src",
        "telemetry_session_edges",
        ["user_id", "tool", "src_external_id"],
    )
    op.create_index(
        "ix_telemetry_session_edges_dst",
        "telemetry_session_edges",
        ["user_id", "tool", "dst_external_id"],
    )


def downgrade() -> None:
    if not _is_postgres():
        return
    op.drop_table("telemetry_session_edges")
    op.drop_index("ix_telemetry_sessions_github_issue", table_name="telemetry_sessions")
    op.drop_index("ix_telemetry_sessions_parent", table_name="telemetry_sessions")
    op.drop_index("ix_telemetry_sessions_family", table_name="telemetry_sessions")
    op.drop_constraint("ck_telemetry_sessions_first_speaker", "telemetry_sessions", type_="check")
    op.drop_constraint("ck_telemetry_sessions_kind", "telemetry_sessions", type_="check")
    for col in (
        "first_prompt_preview",
        "first_speaker",
        "github_issue",
        "originator",
        "agent_path",
        "nick",
        "workflow_id",
        "parent_external_id",
        "family_id",
        "kind",
    ):
        op.drop_column("telemetry_sessions", col)
