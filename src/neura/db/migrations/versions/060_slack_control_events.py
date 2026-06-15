"""Add metadata-only Slack control activity events.

Revision ID: 060_slack_control_events
Revises: 059_memory_mcp_credentials
Create Date: 2026-06-15

Stores a tenant-scoped, owner-scoped audit trail for explicit Neura Slack
control commands. The table intentionally stores only command class metadata,
safe action/status values, and a SHA-256 target hash for correlation. It does
not store Slack command text, Slack channel/thread ids, raw automation ids,
review item ids, source refs, payloads, prompts, URLs, paths, or credentials.

Postgres-only — guarded by ``_is_postgres()``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "060_slack_control_events"
down_revision = "059_memory_mcp_credentials"
branch_labels = None
depends_on = None

TENANT_DEFAULT = "platform"
TENANT_SETTING = "app.current_tenant_id"
TABLE_NAME = "slack_control_events"
POLICY_NAME = "rls_slack_control_events_tenant_isolation"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        TABLE_NAME,
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("tenant_id", sa.String(64), nullable=False, server_default=TENANT_DEFAULT),
        sa.Column("actor_user_id", sa.String(36), nullable=True),
        sa.Column("surface", sa.Text(), nullable=False, server_default=sa.text("'slack'")),
        sa.Column("intent", sa.String(80), nullable=False),
        sa.Column("action", sa.String(80), nullable=True),
        sa.Column("target_kind", sa.String(80), nullable=True),
        sa.Column("target_hash", sa.String(64), nullable=True),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint("surface IN ('slack')", name="ck_slack_control_events_surface"),
        sa.CheckConstraint(
            "status IN ('responded','denied','failed','unavailable')",
            name="ck_slack_control_events_status",
        ),
    )
    op.create_index(
        "idx_slack_control_events_actor_time",
        TABLE_NAME,
        ["tenant_id", "actor_user_id", "created_at"],
    )
    op.create_index(
        "idx_slack_control_events_target_hash",
        TABLE_NAME,
        ["tenant_id", "target_hash"],
    )
    op.create_foreign_key(
        "fk_slack_control_events_actor_user",
        TABLE_NAME,
        "users",
        ["actor_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute(f"ALTER TABLE {TABLE_NAME} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE_NAME} FORCE ROW LEVEL SECURITY")
    clause = f"tenant_id = current_setting('{TENANT_SETTING}', true)"
    op.execute(
        f"CREATE POLICY {POLICY_NAME} ON {TABLE_NAME} USING ({clause}) WITH CHECK ({clause})"
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.execute(f"DROP POLICY IF EXISTS {POLICY_NAME} ON {TABLE_NAME}")
    op.execute(f"ALTER TABLE {TABLE_NAME} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE_NAME} DISABLE ROW LEVEL SECURITY")
    op.drop_constraint("fk_slack_control_events_actor_user", TABLE_NAME, type_="foreignkey")
    op.drop_index("idx_slack_control_events_target_hash", table_name=TABLE_NAME)
    op.drop_index("idx_slack_control_events_actor_time", table_name=TABLE_NAME)
    op.drop_table(TABLE_NAME)
