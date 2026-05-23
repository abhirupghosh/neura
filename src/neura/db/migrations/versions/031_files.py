"""Add scoped uploaded files.

Revision ID: 030_files
Revises: 029_org_brain_rls
Create Date: 2026-05-13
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

revision = "031_files"
down_revision = "030_meeting_user_preferences"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "files",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=True),
        sa.Column(
            "scope",
            sa.Enum("user", "project", name="file_scope"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("storage_key", sa.String(512), nullable=False),
        sa.Column(
            "content_type",
            sa.String(127),
            nullable=False,
            server_default="application/octet-stream",
        ),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("checksum_sha256", sa.String(64), nullable=True),
        sa.Column(
            "visibility",
            sa.Enum("public", "private", name="file_visibility"),
            nullable=False,
            server_default="private",
        ),
        sa.Column("public_url", sa.String(1024), nullable=True),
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
            name="ck_files_scope_project",
        ),
        sa.UniqueConstraint("storage_key", name="uq_files_storage_key"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("files")
    op.create_foreign_key(
        "fk_files_owner",
        "files",
        "users",
        ["owner_user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_files_project",
        "files",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "idx_files_user_scope",
        "files",
        ["owner_user_id", "scope"],
    )
    op.create_index("idx_files_project", "files", ["project_id"])


def downgrade() -> None:
    drop_updated_at_trigger("files")
    op.drop_constraint("fk_files_project", "files", type_="foreignkey")
    op.drop_constraint("fk_files_owner", "files", type_="foreignkey")
    op.drop_index("idx_files_project", table_name="files")
    op.drop_index("idx_files_user_scope", table_name="files")
    op.drop_table("files")
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TYPE IF EXISTS file_visibility")
        op.execute("DROP TYPE IF EXISTS file_scope")
