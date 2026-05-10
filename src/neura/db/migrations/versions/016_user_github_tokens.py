"""Create user_github_tokens table for per-user GitHub OAuth tokens.

Revision ID: 016
Revises: 015
Create Date: 2026-04-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from neura.db.migrations.dialect_helpers import (
    drop_updated_at_trigger,
    install_updated_at_trigger,
    updated_at_default,
)

revision = "016"
down_revision = "015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_github_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("github_user_id", sa.String(100), nullable=True),
        sa.Column("github_login", sa.String(100), nullable=False, server_default=""),
        sa.Column("access_token", sa.Text, nullable=False),
        sa.Column("scopes", sa.String(500), nullable=False, server_default=""),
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
    install_updated_at_trigger("user_github_tokens")
    op.create_index("idx_ugt_user_id", "user_github_tokens", ["user_id"], unique=True)
    # Non-unique index on github_user_id — unique constraint enforced at app
    # level to avoid collisions when github_user_id is NULL (API call failed).
    op.create_index(
        "idx_ugt_github_user_id",
        "user_github_tokens",
        ["github_user_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_ugt_user",
        "user_github_tokens",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    drop_updated_at_trigger("user_github_tokens")
    op.drop_constraint("fk_ugt_user", "user_github_tokens", type_="foreignkey")
    op.drop_index("idx_ugt_github_user_id", table_name="user_github_tokens")
    op.drop_index("idx_ugt_user_id", table_name="user_github_tokens")
    op.drop_table("user_github_tokens")
