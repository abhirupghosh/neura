"""Store project Notion tokens as ciphertext outside integration config.

Revision ID: 063_project_integration_notion_token_encryption
Revises: 062_schedule_adoption_unique_key
Create Date: 2026-06-16

New Notion project bindings write token ciphertext into a dedicated nullable
column and keep ``project_integrations.config`` metadata-only. Existing rows
with legacy plaintext ``config.notion_token`` remain readable until a later
backfill can encrypt and scrub them in place.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "063_project_integration_notion_token_encryption"
down_revision = "062_schedule_adoption_unique_key"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.add_column(
        "project_integrations",
        sa.Column("notion_token_encrypted", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_column("project_integrations", "notion_token_encrypted")
