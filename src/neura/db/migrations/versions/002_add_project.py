"""Add projects table.

Revision ID: 002
Create Date: 2026-02-28
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "002"
down_revision = "001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("project_id", sa.String(36), primary_key=True),
        sa.Column("project_slug", sa.String(100), nullable=False),
        sa.Column("linear_project_id", sa.String(100), nullable=False),
        sa.Column("notion_root_page_id", sa.String(100), nullable=False),
        sa.Column(
            "workspace_root",
            sa.String(500),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "branch_name",
            sa.String(200),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "allowed_notion_page_ids",
            sa.Text,
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "repo_bindings",
            sa.Text,
            nullable=False,
            server_default="[]",
        ),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
    )
    op.create_index("idx_projects_slug", "projects", ["project_slug"], unique=True)
    op.create_index("idx_projects_linear", "projects", ["linear_project_id"])


def downgrade() -> None:
    op.drop_index("idx_projects_linear", "projects")
    op.drop_index("idx_projects_slug", "projects")
    op.drop_table("projects")
