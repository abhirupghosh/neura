"""Create github_oauth_config table for admin-configured GitHub OAuth app credentials.

Revision ID: 015
Revises: 014
Create Date: 2026-04-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "015"
down_revision = "014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "github_oauth_config",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("client_id", sa.String(255), nullable=False),
        sa.Column("client_secret", sa.Text, nullable=False),
        sa.Column(
            "redirect_uri", sa.String(500), nullable=False, server_default=""
        ),
        sa.Column(
            "scopes",
            sa.String(500),
            nullable=False,
            server_default="repo,read:user,user:email",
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
            server_default=sa.text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
        ),
    )


def downgrade() -> None:
    op.drop_table("github_oauth_config")
