"""Add project_id FK to agent_sessions and tasks; drop deprecated project columns.

Revision ID: 018
Revises: 017
Create Date: 2026-04-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "018"
down_revision = "017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add project_id to agent_sessions
    op.add_column(
        "agent_sessions",
        sa.Column("project_id", sa.String(36), nullable=True),
    )
    op.create_index(
        "idx_as_project_id", "agent_sessions", ["project_id"]
    )
    op.create_foreign_key(
        "fk_as_project",
        "agent_sessions",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="SET NULL",
    )

    # Add project_id to tasks
    op.add_column(
        "tasks",
        sa.Column("project_id", sa.String(36), nullable=True),
    )
    op.create_index("idx_tasks_project_id", "tasks", ["project_id"])
    op.create_foreign_key(
        "fk_tasks_project",
        "tasks",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="SET NULL",
    )

    # Drop deprecated columns from projects
    op.drop_column("projects", "repo_bindings")
    op.drop_column("projects", "allowed_notion_page_ids")


def downgrade() -> None:
    # Restore deprecated columns on projects
    op.add_column(
        "projects",
        sa.Column(
            "repo_bindings", sa.Text, nullable=False, server_default="[]"
        ),
    )
    op.add_column(
        "projects",
        sa.Column(
            "allowed_notion_page_ids",
            sa.Text,
            nullable=False,
            server_default="[]",
        ),
    )

    # Remove project_id from tasks
    op.drop_constraint("fk_tasks_project", "tasks", type_="foreignkey")
    op.drop_index("idx_tasks_project_id", table_name="tasks")
    op.drop_column("tasks", "project_id")

    # Remove project_id from agent_sessions
    op.drop_constraint(
        "fk_as_project", "agent_sessions", type_="foreignkey"
    )
    op.drop_index("idx_as_project_id", table_name="agent_sessions")
    op.drop_column("agent_sessions", "project_id")
