"""Widen database-view layout CHECK constraints to allow 'board'.

Project 019 Phase 3 widened the API ``layout`` enum to ``table|board`` (the
Pydantic ``Literal`` on the saved-view request models) and shipped the Board
layout in the frontend, but migration ``055`` pinned the DB CHECK constraints
(``ck_dsv_layout`` / ``ck_dsvo_layout``) to ``'table'`` only. Saving a
Board-layout view therefore passed request validation and then violated the
CHECK constraint on INSERT/UPDATE, surfacing as an unhandled
``asyncpg.CheckViolationError`` -> HTTP 500. This migration aligns the DB with
the API contract by allowing ``'board'`` in both constraints.

Revision ID: 056_db_view_layout_board
Revises: 055_database_views
"""

from __future__ import annotations

from alembic import op

revision = "056_db_view_layout_board"
down_revision = "055_database_views"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_dsv_layout", "database_saved_views", type_="check")
    op.create_check_constraint(
        "ck_dsv_layout",
        "database_saved_views",
        "layout IN ('table', 'board')",
    )
    op.drop_constraint("ck_dsvo_layout", "database_saved_view_overrides", type_="check")
    op.create_check_constraint(
        "ck_dsvo_layout",
        "database_saved_view_overrides",
        "layout IS NULL OR layout IN ('table', 'board')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_dsv_layout", "database_saved_views", type_="check")
    op.create_check_constraint(
        "ck_dsv_layout",
        "database_saved_views",
        "layout IN ('table')",
    )
    op.drop_constraint("ck_dsvo_layout", "database_saved_view_overrides", type_="check")
    op.create_check_constraint(
        "ck_dsvo_layout",
        "database_saved_view_overrides",
        "layout IS NULL OR layout IN ('table')",
    )
