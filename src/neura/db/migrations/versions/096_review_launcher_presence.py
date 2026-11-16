"""Review launcher presence: what each host launcher advertised on its last poll.

Revision ID: 096_review_launcher_presence
Revises: 095_lead_research

neura-review LIVE-CONTRACT amendment A5. ``sr-launcher`` sends
``caps=<comma-separated>`` on every ``GET /api/reviews/launcher/next`` poll; a
launcher that can build a whole replay bundle from a shallow wire mirror sends
``shallow-mirror``. The endpoint upserts one row per launcher here on every poll,
claim or not, and a heartbeat refreshes ``last_seen_at``. The review worker
ships a shallow mirror only when a launcher seen in the last 120 seconds
advertised it, so a rollback to an older launcher is seen on its first poll
and a launcher that went quiet stops counting.

One row per launcher (``launcher:<review-bot token id>``), so the table stays a
handful of rows. Tenant-scoped with forced row-level security, like
``review_launcher_requests``. Postgres-only. Downgrade drops the table.
"""

from __future__ import annotations

from alembic import op

revision = "096_review_launcher_presence"
down_revision = "095_lead_research"
branch_labels = None
depends_on = None

TABLE = "review_launcher_presence"
TENANT_SETTING = "app.current_tenant_id"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"""
        CREATE TABLE {TABLE} (
            tenant_id VARCHAR(64) NOT NULL DEFAULT 'platform',
            launcher TEXT NOT NULL,
            caps TEXT[] NOT NULL DEFAULT '{{}}',
            last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, launcher)
        )
    """)
    clause = f"tenant_id = current_setting('{TENANT_SETTING}', true)"
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY rls_{TABLE}_tenant_isolation ON {TABLE} "
        f"USING ({clause}) WITH CHECK ({clause})"
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
