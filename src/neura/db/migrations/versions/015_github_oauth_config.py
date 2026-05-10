"""Create github_oauth_config table for admin-configured GitHub OAuth app credentials.

Revision ID: 015
Revises: 014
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
        sa.Column("redirect_uri", sa.String(500), nullable=False, server_default=""),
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
            server_default=updated_at_default(),
        ),
    )
    install_updated_at_trigger("github_oauth_config")


def downgrade() -> None:
    drop_updated_at_trigger("github_oauth_config")
    op.drop_table("github_oauth_config")
