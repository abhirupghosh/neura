"""Add Phase 3 meeting user preferences.

Revision ID: 030_meeting_user_preferences
Revises: 029_org_brain_rls
Create Date: 2026-05-11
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

revision = "030_meeting_user_preferences"
down_revision = "029_org_brain_rls"
branch_labels = None
depends_on = None

TENANT_SETTING = "app.current_tenant_id"
POLICY_NAME = "rls_meeting_user_preferences_tenant_isolation"


def upgrade() -> None:
    op.create_table(
        "meeting_user_preferences",
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column(
            "briefs_enabled",
            sa.Boolean,
            nullable=False,
            server_default=boolean_default(True),
        ),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=updated_at_default()),
        sa.PrimaryKeyConstraint("tenant_id", "user_id"),
    )
    op.create_index(
        "idx_meeting_user_preferences_user",
        "meeting_user_preferences",
        ["user_id"],
    )
    op.create_foreign_key(
        "fk_meeting_user_preferences_user",
        "meeting_user_preferences",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    install_updated_at_trigger("meeting_user_preferences")
    if _is_postgres():
        clause = f"tenant_id = current_setting('{TENANT_SETTING}', true)"
        op.execute("ALTER TABLE meeting_user_preferences ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE meeting_user_preferences FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {POLICY_NAME} ON meeting_user_preferences "
            f"USING ({clause}) WITH CHECK ({clause})"
        )


def downgrade() -> None:
    if _is_postgres():
        op.execute(f"DROP POLICY IF EXISTS {POLICY_NAME} ON meeting_user_preferences")
        op.execute("ALTER TABLE meeting_user_preferences NO FORCE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE meeting_user_preferences DISABLE ROW LEVEL SECURITY")
    drop_updated_at_trigger("meeting_user_preferences")
    op.drop_constraint(
        "fk_meeting_user_preferences_user",
        "meeting_user_preferences",
        type_="foreignkey",
    )
    op.drop_index("idx_meeting_user_preferences_user", table_name="meeting_user_preferences")
    op.drop_table("meeting_user_preferences")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"
