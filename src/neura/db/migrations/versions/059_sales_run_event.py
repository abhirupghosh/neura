"""Add sales_run_event — shared run-event store for the GTM sales vertical.

Revision ID: 059_sales_run_event
Revises: 058_multi_binding_integrations
Create Date: 2026-06-16

Background
----------

The per-field enrichment Neuron emits axon ``RunEvent``s as it works. In the
live deployment the runtime runs inside the Temporal worker process while the
read surface (``GET /api/sales/runs/{run_id}/events``) runs inside the API
process — two processes that an in-memory store cannot bridge. This table is
the shared, durable backing store: the runtime WRITES every event here keyed by
``run_id``, the API READS them back.

Sequences are contiguous from ``0`` per ``run_id`` (mirroring the in-memory /
JSONL stores); the unique constraint on ``(tenant_id, run_id, sequence)`` is the
cross-process backstop against two writers racing the same slot. Rows are
tenant-scoped and isolated by Postgres RLS, following migrations
``028_org_brain_schema`` / ``029_org_brain_rls``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql, postgresql

revision = "059_sales_run_event"
down_revision = "058_multi_binding_integrations"
branch_labels = None
depends_on = None

TENANT_DEFAULT = "platform"
TABLE = "sales_run_event"

TENANT_SETTING = "app.current_tenant_id"
RLS_POLICY = f"rls_{TABLE}_tenant_isolation"


def _jsonb() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _long_text() -> sa.Text:
    return sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id", sa.String(64), nullable=False, server_default=TENANT_DEFAULT
        ),
        sa.Column("run_id", sa.String(255), nullable=False),
        sa.Column("sequence", sa.Integer, nullable=False),
        sa.Column("event_id", sa.String(64), nullable=False),
        sa.Column("workflow_id", sa.String(255), nullable=True),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("message", _long_text(), nullable=False, server_default=""),
        sa.Column("payload", _jsonb(), nullable=False),
        sa.Column("usage", _jsonb(), nullable=True),
        sa.Column("artifacts", _jsonb(), nullable=True),
        sa.Column("visibility", sa.String(32), nullable=False, server_default="internal"),
        sa.Column("schema_version", sa.String(16), nullable=False, server_default="1.0"),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint(
            "tenant_id", "run_id", "sequence", name="uq_sales_run_event_run_sequence"
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    # No separate (tenant_id, run_id, sequence) index: the
    # uq_sales_run_event_run_sequence unique constraint already creates a btree
    # over those exact columns, which serves the per-run event reads.
    op.create_index(
        "idx_sales_run_event_tenant_time", TABLE, ["tenant_id", "timestamp"]
    )

    if _is_postgres():
        clause = f"tenant_id = current_setting('{TENANT_SETTING}', true)"
        op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {RLS_POLICY} ON {TABLE} "
            f"USING ({clause}) WITH CHECK ({clause})"
        )


def downgrade() -> None:
    if _is_postgres():
        op.execute(f"DROP POLICY IF EXISTS {RLS_POLICY} ON {TABLE}")
        op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {TABLE} DISABLE ROW LEVEL SECURITY")

    op.drop_index("idx_sales_run_event_tenant_time", table_name=TABLE)
    op.drop_table(TABLE)
