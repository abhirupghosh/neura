"""Add users table for agent identity and authentication.

Revision ID: 004
Revises: 003
Create Date: 2026-03-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from neura.db.migrations.dialect_helpers import boolean_default

revision = "004"
down_revision = "003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False, unique=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("api_token", sa.String(255), unique=True, nullable=True),
        sa.Column("role", sa.String(20), nullable=False, server_default="agent"),
        sa.Column("agent_slot", sa.String(100), nullable=True),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=boolean_default(True)),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
    )
    op.create_index("idx_users_email", "users", ["email"])
    op.create_index("idx_users_api_token", "users", ["api_token"])
    op.create_index("idx_users_agent_slot", "users", ["agent_slot"])

    # Link browser_test_credentials to users
    op.add_column(
        "browser_test_credentials",
        sa.Column("user_id", sa.String(36), nullable=True),
    )
    op.create_foreign_key(
        "fk_btc_user",
        "browser_test_credentials",
        "users",
        ["user_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_btc_user", "browser_test_credentials", type_="foreignkey")
    op.drop_column("browser_test_credentials", "user_id")
    op.drop_index("idx_users_agent_slot", "users")
    op.drop_index("idx_users_api_token", "users")
    op.drop_index("idx_users_email", "users")
    op.drop_table("users")
