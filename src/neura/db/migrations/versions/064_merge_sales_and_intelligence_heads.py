"""Merge sales and unified intelligence migration heads.

Revision ID: 064_merge_sales_and_intelligence_heads
Revises: 060_sales_connection, 063_notion_token_encryption
Create Date: 2026-06-18
"""

from __future__ import annotations

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "064_merge_sales_and_intelligence_heads"
down_revision: str | tuple[str, str] = (
    "060_sales_connection",
    "063_notion_token_encryption",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Merge-only revision; both parent branches carry their own DDL."""


def downgrade() -> None:
    """Merge-only revision; downgrades continue through the selected parent."""
