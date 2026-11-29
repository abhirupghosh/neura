"""Allow ``antigravity`` in ``agent_mesh_sessions.tool``.

Revision ID: 102_agent_mesh_antigravity
Revises: 101_agent_mesh

T3 Code threads can run Antigravity alongside Claude, Codex, Grok, and Gemini.
This migration widens the ``agent_mesh_sessions_tool_check`` constraint so T3
Code Antigravity threads report with ``tool='antigravity'`` and ``surface='t3'``.
"""

from __future__ import annotations

from alembic import op

revision = "102_agent_mesh_antigravity"
down_revision = "101_agent_mesh"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "ALTER TABLE agent_mesh_sessions DROP CONSTRAINT IF EXISTS agent_mesh_sessions_tool_check"
    )
    op.execute(
        "ALTER TABLE agent_mesh_sessions ADD CONSTRAINT agent_mesh_sessions_tool_check "
        "CHECK (tool IN ('claude','codex','grok','gemini','antigravity','t3','devin'))"
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "ALTER TABLE agent_mesh_sessions DROP CONSTRAINT IF EXISTS agent_mesh_sessions_tool_check"
    )
    op.execute(
        "ALTER TABLE agent_mesh_sessions ADD CONSTRAINT agent_mesh_sessions_tool_check "
        "CHECK (tool IN ('claude','codex','grok','gemini','t3','devin'))"
    )
