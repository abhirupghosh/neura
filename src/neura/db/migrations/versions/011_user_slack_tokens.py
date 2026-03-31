"""Add user_slack_tokens table for per-user Slack OAuth tokens.

Revision ID: 011
Revises: 010
Create Date: 2026-03-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "011"
down_revision = "010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_slack_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("slack_user_id", sa.String(100), nullable=False, server_default=""),
        sa.Column("slack_team_id", sa.String(100), nullable=False, server_default=""),
        sa.Column("slack_team_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("bot_access_token", sa.Text, nullable=False),
        sa.Column("user_access_token", sa.Text, nullable=False),
        sa.Column("bot_scopes", sa.String(1000), nullable=False, server_default=""),
        sa.Column("user_scopes", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
    )
    op.create_index("idx_ust_user_id", "user_slack_tokens", ["user_id"], unique=True)
    op.create_index("idx_ust_slack_user_id", "user_slack_tokens", ["slack_user_id"], unique=True)
    op.create_foreign_key(
        "fk_ust_user",
        "user_slack_tokens",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("fk_ust_user", "user_slack_tokens", type_="foreignkey")
    op.drop_index("idx_ust_slack_user_id", "user_slack_tokens")
    op.drop_index("idx_ust_user_id", "user_slack_tokens")
    op.drop_table("user_slack_tokens")
