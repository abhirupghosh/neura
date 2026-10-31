"""Review launcher requests: the queue between the worker and the host launcher.

Revision ID: 090_review_launcher
Revises: 089_review_live

LIVE-CONTRACT amendment A1: the app sandbox holds no Daytona key, so the
review worker no longer creates sandboxes. ``RemoteRunnerBridge`` writes one
``review_launcher_requests`` row per review, reply or re-check run (the
prepared job as ``neura_review.launcher.wire`` JSON) and waits for its
result; the host launcher ``sr-launcher`` claims rows through
``/api/reviews/launcher/next`` with a lease, heartbeats, and posts the result.

* ``status``: ``pending -> claimed -> succeeded | failed | cancelled``; an
  expired lease returns a claimed row to ``pending`` while ``attempts`` is
  below ``max_attempts``, else ``failed`` (``lease_expired``). ``release``
  returns a claim to ``pending`` (launcher-side quota).
* ``claim_token`` changes on every claim, so a result from a stale claim is
  refused.
* ``cancel_requested`` is how the worker asks the launcher to stop; the next
  heartbeat answers ``cancel: true``.

Postgres-only. Downgrade drops the table.
"""

from __future__ import annotations

from alembic import op

revision = "090_review_launcher"
down_revision = "089_review_live"
branch_labels = None
depends_on = None

TABLE = "review_launcher_requests"
TENANT_SETTING = "app.current_tenant_id"
KINDS = ("review", "reply", "recheck")
STATUSES = ("pending", "claimed", "succeeded", "failed", "cancelled")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"""
        CREATE TABLE {TABLE} (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id VARCHAR(64) NOT NULL DEFAULT 'platform',
            job_id UUID REFERENCES review_jobs(id) ON DELETE SET NULL,
            kind TEXT NOT NULL CHECK ({_in("kind", KINDS)}),
            repo TEXT NOT NULL CHECK (repo ~ '^[^/[:space:]]+/[^/[:space:]]+$'),
            pr_number INTEGER NOT NULL CHECK (pr_number >= 1),
            labels JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            payload TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK ({_in("status", STATUSES)}),
            status_reason TEXT,
            attempts SMALLINT NOT NULL DEFAULT 0,
            max_attempts SMALLINT NOT NULL DEFAULT 2,
            claim_token UUID,
            claimed_by TEXT,
            lease_expires_at TIMESTAMPTZ,
            cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
            result TEXT,
            error JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute(f"CREATE INDEX {TABLE}_pending ON {TABLE} (created_at) WHERE status = 'pending'")
    op.execute(f"CREATE INDEX {TABLE}_job ON {TABLE} (job_id)")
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
