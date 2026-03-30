"""Add user_linear_tokens table for per-user OAuth tokens.

Revision ID: 007
Revises: 006
Create Date: 2026-03-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "007"
down_revision = "006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_linear_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("linear_user_id", sa.String(100), nullable=False, server_default=""),
        sa.Column("access_token", sa.Text, nullable=False),
        # MySQL does not allow defaults on TEXT/BLOB columns, so keep this
        # column required but let the application explicitly persist "" when
        # there is no refresh token.
        sa.Column("refresh_token", sa.Text, nullable=False),
        sa.Column("token_expires_at", sa.DateTime, nullable=True),
        sa.Column("scopes", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
    )
    op.create_index("idx_ult_user_id", "user_linear_tokens", ["user_id"], unique=True)
    op.create_foreign_key(
        "fk_ult_user",
        "user_linear_tokens",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("fk_ult_user", "user_linear_tokens", type_="foreignkey")
    op.drop_index("idx_ult_user_id", "user_linear_tokens")
    op.drop_table("user_linear_tokens")
