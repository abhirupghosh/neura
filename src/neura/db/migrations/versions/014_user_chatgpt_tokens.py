"""Add user_chatgpt_tokens table for per-user ChatGPT subscription tokens.

Revision ID: 014
Revises: 013
Create Date: 2026-04-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "014"
down_revision = "013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_chatgpt_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("chatgpt_user_id", sa.String(100), nullable=True),
        sa.Column("id_token", sa.Text, nullable=False),
        sa.Column("access_token", sa.Text, nullable=False),
        sa.Column("token_expires_at", sa.DateTime, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
    )
    op.create_index("idx_uct_user_id", "user_chatgpt_tokens", ["user_id"], unique=True)
    op.create_index(
        "idx_uct_chatgpt_user_id", "user_chatgpt_tokens", ["chatgpt_user_id"], unique=False
    )
    op.create_foreign_key(
        "fk_uct_user",
        "user_chatgpt_tokens",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("fk_uct_user", "user_chatgpt_tokens", type_="foreignkey")
    op.drop_index("idx_uct_chatgpt_user_id", "user_chatgpt_tokens")
    op.drop_index("idx_uct_user_id", "user_chatgpt_tokens")
    op.drop_table("user_chatgpt_tokens")
