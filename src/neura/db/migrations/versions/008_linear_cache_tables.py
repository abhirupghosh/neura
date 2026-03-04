"""Add Linear cache tables: teams, workflow_states, issues.

Revision ID: 008
Revises: 007
Create Date: 2026-03-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "008"
down_revision = "007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # linear_teams
    op.create_table(
        "linear_teams",
        sa.Column("id", sa.String(100), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("key", sa.String(50), nullable=False, server_default=""),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
    )

    # linear_workflow_states
    op.create_table(
        "linear_workflow_states",
        sa.Column("id", sa.String(100), primary_key=True),
        sa.Column("team_id", sa.String(100), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("type", sa.String(50), nullable=False, server_default="unstarted"),
        sa.Column("position", sa.Float, nullable=False, server_default=sa.text("0")),
        sa.Column("color", sa.String(50), nullable=False, server_default=""),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
    )
    op.create_index("idx_lws_team_id", "linear_workflow_states", ["team_id"])

    # linear_issues
    op.create_table(
        "linear_issues",
        sa.Column("id", sa.String(100), primary_key=True),
        sa.Column("identifier", sa.String(50), nullable=False, server_default=""),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("state_id", sa.String(100), nullable=True),
        sa.Column("state_name", sa.String(255), nullable=True),
        sa.Column("state_type", sa.String(50), nullable=True),
        sa.Column("assignee_id", sa.String(100), nullable=True),
        sa.Column("assignee_name", sa.String(255), nullable=True),
        sa.Column("priority", sa.SmallInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("project_id", sa.String(100), nullable=True),
        sa.Column("team_id", sa.String(100), nullable=True),
        sa.Column("labels_json", sa.Text, nullable=True),
        sa.Column("url", sa.String(500), nullable=False, server_default=""),
        sa.Column("sort_order", sa.Float, nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
        sa.Column("synced_at", sa.DateTime, nullable=True),
    )
    op.create_index("idx_li_project_id", "linear_issues", ["project_id"])
    op.create_index("idx_li_team_id", "linear_issues", ["team_id"])
    op.create_index("idx_li_state_id", "linear_issues", ["state_id"])


def downgrade() -> None:
    op.drop_index("idx_li_state_id", "linear_issues")
    op.drop_index("idx_li_team_id", "linear_issues")
    op.drop_index("idx_li_project_id", "linear_issues")
    op.drop_table("linear_issues")
    op.drop_index("idx_lws_team_id", "linear_workflow_states")
    op.drop_table("linear_workflow_states")
    op.drop_table("linear_teams")
