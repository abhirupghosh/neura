"""Add project_integrations table and name/description columns to projects.

Revision ID: 017
Revises: 016
Create Date: 2026-04-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from neura.db.migrations.dialect_helpers import (
    drop_updated_at_trigger,
    install_updated_at_trigger,
    updated_at_default,
)

revision = "017"
down_revision = "016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add name and description columns to projects
    op.add_column(
        "projects",
        sa.Column(
            "name",
            sa.String(200),
            nullable=False,
            server_default="",
        ),
    )
    op.add_column(
        "projects",
        sa.Column("description", sa.Text, nullable=True),
    )

    # Create project_integrations table
    op.create_table(
        "project_integrations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("integration_type", sa.String(50), nullable=False),
        sa.Column(
            "config",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=updated_at_default(),
        ),
    )
    op.create_index(
        "idx_pi_project_id",
        "project_integrations",
        ["project_id"],
    )
    op.create_index(
        "idx_pi_project_type",
        "project_integrations",
        ["project_id", "integration_type"],
        unique=True,
    )
    op.create_foreign_key(
        "fk_pi_project",
        "project_integrations",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="CASCADE",
    )

    install_updated_at_trigger("project_integrations")


def downgrade() -> None:
    drop_updated_at_trigger("project_integrations")
    op.drop_constraint("fk_pi_project", "project_integrations", type_="foreignkey")
    op.drop_index("idx_pi_project_type", table_name="project_integrations")
    op.drop_index("idx_pi_project_id", table_name="project_integrations")
    op.drop_table("project_integrations")

    op.drop_column("projects", "description")
    op.drop_column("projects", "name")
