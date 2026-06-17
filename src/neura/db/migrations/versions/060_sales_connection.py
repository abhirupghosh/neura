"""Add sales_connection — tenant-scoped LinkedIn connection roster store.

Revision ID: 060_sales_connection
Revises: 059_sales_run_event
Create Date: 2026-06-17

Background
----------

The ``POST /api/sales/exports`` endpoint stores each owner's raw LinkedIn
"Basic" export zip in object storage AND parses ``Connections.csv`` into this
table. ``GET /api/sales/roster`` then builds the roster from these rows (instead
of returning CRM-only), so the read surface (API process) and the upload writer
share one durable, tenant-scoped store — following migrations
``028_org_brain_schema`` / ``029_org_brain_rls`` / ``059_sales_run_event``.

Dedup is the table's job: the unique constraint on
``(tenant_id, owner, person_key)`` makes re-uploading the same owner's export
idempotent (an ``ON CONFLICT DO NOTHING`` upsert adds no duplicate rows), while
the *same person* known by *different* owners is preserved as distinct rows —
that's the warm-network signal (``known_via`` ≥ 2) the roster surfaces.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "060_sales_connection"
down_revision = "059_sales_run_event"
branch_labels = None
depends_on = None

TENANT_DEFAULT = "platform"
TABLE = "sales_connection"

TENANT_SETTING = "app.current_tenant_id"
RLS_POLICY = f"rls_{TABLE}_tenant_isolation"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.String(64), nullable=False, server_default=TENANT_DEFAULT),
        # owner is a bounded identifier (validated at the API); person_key is a
        # URL or "name|company". Both are kept narrow so the
        # (tenant_id, owner, person_key) unique index stays within MySQL's
        # 3072-byte index-prefix limit (64+64+255 chars). Postgres is unaffected.
        sa.Column("owner", sa.String(64), nullable=False),
        sa.Column("person_key", sa.String(255), nullable=False),
        sa.Column("name", sa.String(512), nullable=False),
        sa.Column("company", sa.String(512), nullable=False, server_default=""),
        sa.Column("title", sa.String(512), nullable=False, server_default=""),
        sa.Column("connected_on", sa.String(64), nullable=False, server_default=""),
        sa.Column("url", sa.Text, nullable=True),
        sa.Column("source_object_key", sa.String(1024), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint(
            "tenant_id", "owner", "person_key", name="uq_sales_connection_owner_person"
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_index("idx_sales_connection_tenant", TABLE, ["tenant_id"])

    if _is_postgres():
        clause = f"tenant_id = current_setting('{TENANT_SETTING}', true)"
        op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {RLS_POLICY} ON {TABLE} USING ({clause}) WITH CHECK ({clause})")


def downgrade() -> None:
    if _is_postgres():
        op.execute(f"DROP POLICY IF EXISTS {RLS_POLICY} ON {TABLE}")
        op.execute(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {TABLE} DISABLE ROW LEVEL SECURITY")

    op.drop_index("idx_sales_connection_tenant", table_name=TABLE)
    op.drop_table(TABLE)
