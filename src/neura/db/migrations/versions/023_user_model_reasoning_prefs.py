"""Add sticky chat model and reasoning preferences to users.

Revision ID: 023_user_model_reasoning_prefs
Revises: 022_conversations_messages
Create Date: 2026-05-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "023_user_model_reasoning_prefs"
down_revision = "022_conversations_messages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "model_reasoning_prefs",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "model_reasoning_prefs")
