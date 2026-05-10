"""Create GitHub App tables: github_app_config, github_app_installations, user_github_installations.

This migration adds the tables required for the GitHub App migration (Linear NEURA-485,
Phase 2). The legacy OAuth tables (``github_oauth_config`` and ``user_github_tokens``)
are intentionally left in place — they are dropped in a follow-up migration during
Phase 6 once all OAuth code paths have been removed.

Revision ID: 019
Revises: 018
Create Date: 2026-04-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from neura.db.migrations.dialect_helpers import (
    boolean_default,
    drop_updated_at_trigger,
    install_updated_at_trigger,
    updated_at_default,
)

revision = "019"
down_revision = "018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Singleton table: admin-set credentials for the registered GitHub App.
    op.create_table(
        "github_app_config",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(50), nullable=False),
        sa.Column("app_name", sa.String(255), nullable=False),
        sa.Column("app_slug", sa.String(255), nullable=False),
        sa.Column("client_id", sa.String(255), nullable=False),
        sa.Column("client_secret", sa.Text, nullable=False),
        sa.Column("private_key", sa.Text, nullable=False),
        sa.Column("webhook_secret", sa.Text, nullable=False),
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
    install_updated_at_trigger("github_app_config")

    # One row per GitHub App installation we have observed.
    op.create_table(
        "github_app_installations",
        sa.Column("installation_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("account_login", sa.String(255), nullable=False),
        sa.Column("account_type", sa.String(20), nullable=False),
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column(
            "repository_selection",
            sa.String(20),
            nullable=False,
            server_default="all",
        ),
        sa.Column("permissions", sa.Text, nullable=False),
        sa.Column("suspended_at", sa.DateTime, nullable=True),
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
    install_updated_at_trigger("github_app_installations")
    op.create_index(
        "idx_gai_account",
        "github_app_installations",
        ["account_type", "account_id"],
        unique=False,
    )

    # Link table: which installations belong to which user.
    op.create_table(
        "user_github_installations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("installation_id", sa.BigInteger, nullable=False),
        sa.Column(
            "is_primary",
            sa.Boolean,
            nullable=False,
            server_default=boolean_default(False),
        ),
        sa.Column(
            "created_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint(
            "user_id",
            "installation_id",
            name="uq_ugi_user_installation",
        ),
    )
    op.create_index(
        "idx_ugi_user_id",
        "user_github_installations",
        ["user_id"],
    )
    op.create_foreign_key(
        "fk_ugi_user",
        "user_github_installations",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_ugi_installation",
        "user_github_installations",
        "github_app_installations",
        ["installation_id"],
        ["installation_id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("fk_ugi_installation", "user_github_installations", type_="foreignkey")
    op.drop_constraint("fk_ugi_user", "user_github_installations", type_="foreignkey")
    op.drop_index("idx_ugi_user_id", table_name="user_github_installations")
    op.drop_table("user_github_installations")

    drop_updated_at_trigger("github_app_installations")
    op.drop_index("idx_gai_account", table_name="github_app_installations")
    op.drop_table("github_app_installations")

    drop_updated_at_trigger("github_app_config")
    op.drop_table("github_app_config")
