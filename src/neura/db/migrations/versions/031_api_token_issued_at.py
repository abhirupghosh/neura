"""Add api_token_issued_at column to users for self-service API key page.

Revision ID: 031_api_token_issued_at
Revises: 030_meeting_user_preferences
Create Date: 2026-05-14
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "031_api_token_issued_at"
down_revision = "030_meeting_user_preferences"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("api_token_issued_at", sa.DateTime, nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "api_token_issued_at")
