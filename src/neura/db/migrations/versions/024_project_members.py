"""Add project members.

Revision ID: 024_project_members
Revises: 023_user_model_reasoning_prefs
Create Date: 2026-05-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "024_project_members"
down_revision = "023_user_model_reasoning_prefs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_members",
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column(
            "role",
            sa.Enum("owner", "editor", "viewer", name="project_member_role"),
            nullable=False,
        ),
        sa.Column("added_by", sa.String(36), nullable=False),
        sa.Column(
            "added_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.PrimaryKeyConstraint("project_id", "user_id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_foreign_key(
        "fk_project_members_project",
        "project_members",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_project_members_user",
        "project_members",
        "users",
        ["user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_project_members_added_by",
        "project_members",
        "users",
        ["added_by"],
        ["id"],
    )
    # Backfill: every admin user owns every existing project. The boolean
    # comparison literal differs by dialect (MySQL TINYINT(1) vs Postgres BOOL).
    is_active_literal = "TRUE" if op.get_bind().dialect.name == "postgresql" else "1"
    op.execute(
        "INSERT INTO project_members (project_id, user_id, role, added_by) "
        "SELECT p.project_id, u.id, 'owner', u.id "
        "FROM projects p "
        f"JOIN users u ON u.role = 'admin' AND u.is_active = {is_active_literal}"
    )
    op.create_index("idx_members_user", "project_members", ["user_id"])
    op.create_index("idx_members_role", "project_members", ["project_id", "role"])


def downgrade() -> None:
    op.drop_constraint("fk_project_members_added_by", "project_members", type_="foreignkey")
    op.drop_constraint("fk_project_members_user", "project_members", type_="foreignkey")
    op.drop_constraint("fk_project_members_project", "project_members", type_="foreignkey")
    existing_indexes = {
        index["name"] for index in sa.inspect(op.get_bind()).get_indexes("project_members")
    }
    if "idx_members_role" in existing_indexes:
        op.drop_index("idx_members_role", table_name="project_members")
    if "idx_members_user" in existing_indexes:
        op.drop_index("idx_members_user", table_name="project_members")
    op.drop_table("project_members")
    # Postgres-only: drop the named ENUM type SQLAlchemy auto-created.
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TYPE IF EXISTS project_member_role")
