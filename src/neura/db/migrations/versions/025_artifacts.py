"""Add scoped artifacts.

Revision ID: 025_artifacts
Revises: 024_project_members
Create Date: 2026-05-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql, postgresql

from neura.db.migrations.dialect_helpers import (
    drop_updated_at_trigger,
    install_updated_at_trigger,
    updated_at_default,
)

revision = "025_artifacts"
down_revision = "024_project_members"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "artifacts",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column(
            "scope",
            sa.Enum("user", "project", name="artifact_scope"),
            nullable=False,
        ),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=True),
        sa.Column(
            "kind",
            sa.Enum("file", "prompt", name="artifact_kind"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column(
            "content",
            sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql"),
            nullable=False,
        ),
        sa.Column(
            "metadata",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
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
        sa.CheckConstraint(
            "(scope = 'user' AND project_id IS NULL) "
            "OR (scope = 'project' AND project_id IS NOT NULL)",
            name="ck_artifacts_scope_project",
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("artifacts")
    op.create_foreign_key(
        "fk_artifacts_owner",
        "artifacts",
        "users",
        ["owner_user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_artifacts_project",
        "artifacts",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "idx_artifacts_user_scope",
        "artifacts",
        ["owner_user_id", "scope", "kind"],
    )
    op.create_index("idx_artifacts_project", "artifacts", ["project_id", "kind"])


def downgrade() -> None:
    drop_updated_at_trigger("artifacts")
    op.drop_constraint("fk_artifacts_project", "artifacts", type_="foreignkey")
    op.drop_constraint("fk_artifacts_owner", "artifacts", type_="foreignkey")
    op.drop_index("idx_artifacts_project", table_name="artifacts")
    op.drop_index("idx_artifacts_user_scope", table_name="artifacts")
    op.drop_table("artifacts")
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TYPE IF EXISTS artifact_kind")
        op.execute("DROP TYPE IF EXISTS artifact_scope")
