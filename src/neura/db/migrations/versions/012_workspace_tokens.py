"""Add workspace-level token columns to OAuth config tables.

linear_oauth_config  -> workspace_api_key  (fallback Linear API key for agents)
slack_oauth_config   -> bot_access_token   (workspace bot token replacing SLACK_BOT_TOKEN env)
slack_oauth_config   -> app_token          (app token replacing SLACK_APP_TOKEN env)

Revision ID: 012
Revises: 011
Create Date: 2026-04-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "012"
down_revision = "011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "linear_oauth_config",
        sa.Column("workspace_api_key", sa.Text, nullable=True),
    )
    op.add_column(
        "slack_oauth_config",
        sa.Column("bot_access_token", sa.Text, nullable=True),
    )
    op.add_column(
        "slack_oauth_config",
        sa.Column("app_token", sa.Text, nullable=True),
    )


def downgrade() -> None:
    op.drop_column("slack_oauth_config", "app_token")
    op.drop_column("slack_oauth_config", "bot_access_token")
    op.drop_column("linear_oauth_config", "workspace_api_key")
