"""Drop legacy GitHub OAuth tables (NEURA-485 phase 6).

Migration 019 added the GitHub App tables alongside the OAuth tables. Once all
OAuth code paths are removed (this PR), the OAuth tables themselves are dead
storage and can be dropped. Single-user system in production, no data loss
concern beyond the operator re-installing the App.

Revision ID: 020
Revises: 019
Create Date: 2026-04-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from neura.db.migrations.dialect_helpers import (
    drop_updated_at_trigger,
    install_updated_at_trigger,
    updated_at_default,
)

revision = "020"
down_revision = "019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    drop_updated_at_trigger("user_github_tokens")
    drop_updated_at_trigger("github_oauth_config")
    op.drop_constraint("fk_ugt_user", "user_github_tokens", type_="foreignkey")
    op.drop_index("idx_ugt_github_user_id", table_name="user_github_tokens")
    op.drop_index("idx_ugt_user_id", table_name="user_github_tokens")
    op.drop_table("user_github_tokens")
    op.drop_table("github_oauth_config")


def downgrade() -> None:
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
    op.create_index("idx_ugt_user_id", "user_github_tokens", ["user_id"], unique=True)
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
    install_updated_at_trigger("github_oauth_config")
    install_updated_at_trigger("user_github_tokens")
