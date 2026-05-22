"""Add slack_oauth_config table for admin-configured OAuth app.

Revision ID: 010
Revises: 009
Create Date: 2026-03-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "slack_oauth_config",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("client_id", sa.String(255), nullable=False),
        sa.Column("client_secret", sa.Text, nullable=False),
        sa.Column("signing_secret", sa.String(500), nullable=False, server_default=""),
        sa.Column("redirect_uri", sa.String(500), nullable=False, server_default=""),
        sa.Column(
            "bot_scopes",
            sa.String(1000),
            nullable=False,
            server_default="channels:read,chat:write,groups:read,im:history,im:read,im:write,mpim:read,reactions:read,reactions:write,users:read,users:read.email",
        ),
        sa.Column(
            "user_scopes",
            sa.String(1000),
            nullable=False,
            server_default="",
        ),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
    )


def downgrade() -> None:
    op.drop_table("slack_oauth_config")
