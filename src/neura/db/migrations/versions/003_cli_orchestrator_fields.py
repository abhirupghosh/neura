"""Add CLI orchestrator fields to agent_sessions.

Revision ID: 003
Revises: 002
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "003"
down_revision = "002b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_sessions", sa.Column("agent_session_id", sa.String(255), nullable=True))
    op.add_column(
        "agent_sessions",
        sa.Column("tool", sa.String(20), nullable=False, server_default="claude"),
    )
    op.add_column("agent_sessions", sa.Column("base_commit", sa.String(40), nullable=True))
    op.add_column("agent_sessions", sa.Column("base_branch", sa.String(255), nullable=True))
    op.add_column("agent_sessions", sa.Column("exit_code", sa.Integer, nullable=True))
    op.add_column("agent_sessions", sa.Column("total_cost_usd", sa.Numeric(10, 6), nullable=True))
    op.add_column("agent_sessions", sa.Column("duration_ms", sa.Integer, nullable=True))
    op.add_column("agent_sessions", sa.Column("mcp_config_path", sa.String(512), nullable=True))
    op.add_column(
        "agent_sessions",
        sa.Column("resume_count", sa.Integer, nullable=False, server_default="0"),
    )
    op.create_index("idx_agent_sessions_agent_sid", "agent_sessions", ["agent_session_id"])
    op.create_index("idx_agent_sessions_tool", "agent_sessions", ["tool"])


def downgrade() -> None:
    op.drop_index("idx_agent_sessions_tool", table_name="agent_sessions")
    op.drop_index("idx_agent_sessions_agent_sid", table_name="agent_sessions")
    for col in (
        "resume_count",
        "mcp_config_path",
        "duration_ms",
        "total_cost_usd",
        "exit_code",
        "base_branch",
        "base_commit",
        "tool",
        "agent_session_id",
    ):
        op.drop_column("agent_sessions", col)
