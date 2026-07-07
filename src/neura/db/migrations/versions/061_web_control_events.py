"""Allow web-origin control activity events.

Revision ID: 061_web_control_events
Revises: 060_slack_control_events
Create Date: 2026-06-15

Extends the metadata-only control activity audit table so successful web/API
control actions can appear in the same Neura activity trail as Slack controls.
The table still stores only safe command metadata and target hashes.

Postgres-only — guarded by ``_is_postgres()``.
"""

from __future__ import annotations

from alembic import op

revision = "061_web_control_events"
down_revision = "060_slack_control_events"
branch_labels = None
depends_on = None

TABLE_NAME = "slack_control_events"
CONSTRAINT_NAME = "ck_slack_control_events_surface"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.drop_constraint(CONSTRAINT_NAME, TABLE_NAME, type_="check")
    op.create_check_constraint(
        CONSTRAINT_NAME,
        TABLE_NAME,
        "surface IN ('slack','web')",
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.execute(f"ALTER TABLE {TABLE_NAME} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE_NAME} DISABLE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {TABLE_NAME} WHERE surface = 'web'")
    op.drop_constraint(CONSTRAINT_NAME, TABLE_NAME, type_="check")
    op.create_check_constraint(
        CONSTRAINT_NAME,
        TABLE_NAME,
        "surface IN ('slack')",
    )
    op.execute(f"ALTER TABLE {TABLE_NAME} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE_NAME} FORCE ROW LEVEL SECURITY")
