"""Add user_devin_tokens table for per-user Devin API keys.

Revision ID: 013
Revises: 012
Create Date: 2026-04-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "013"
down_revision = "012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_devin_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("devin_org_id", sa.String(100), nullable=False, server_default=""),
        sa.Column("api_key", sa.Text, nullable=False),
        sa.Column("devin_principal_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("devin_principal_type", sa.String(50), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
    )
    op.create_index("idx_udt_user_id", "user_devin_tokens", ["user_id"], unique=True)
    op.create_foreign_key(
        "fk_udt_user",
        "user_devin_tokens",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("fk_udt_user", "user_devin_tokens", type_="foreignkey")
    op.drop_index("idx_udt_user_id", "user_devin_tokens")
    op.drop_table("user_devin_tokens")
