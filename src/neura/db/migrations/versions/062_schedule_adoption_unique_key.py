"""Prevent duplicate adopted schedule rows.

Revision ID: 062_schedule_adoption_unique_key
Revises: 061_web_control_events
Create Date: 2026-06-16

The schedule-adoption control path stores a paused Neura automation row with
``kind='managed_schedule_adoption'`` and a safe ``managed_schedule_key`` in
``inputs``. This partial unique index makes adoption idempotent without
constraining existing automation kinds.
"""

from __future__ import annotations

from alembic import op

revision = "062_schedule_adoption_unique_key"
down_revision = "061_web_control_events"
branch_labels = None
depends_on = None

INDEX_NAME = "uq_automations_adopted_schedule_key"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.execute(
        f"CREATE UNIQUE INDEX {INDEX_NAME} "
        "ON automations (scope, (inputs->>'managed_schedule_key')) "
        "WHERE deleted_at IS NULL "
        "AND kind = 'managed_schedule_adoption' "
        "AND inputs ? 'managed_schedule_key'"
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.execute(f"DROP INDEX IF EXISTS {INDEX_NAME}")
