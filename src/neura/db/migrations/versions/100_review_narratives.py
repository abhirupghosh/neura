"""Review narratives: the narrate job kind and the table its documents land in.

Revision ID: 100_review_narratives
Revises: 099_review_run_pack_inputs

neura-review LIVE-CONTRACT amendment A7.1 (approved 2026-11-19): after a review run ingests,
Neura dispatches a ``narrate`` job that writes a plain-language narrative of the PR (behavior
changes, risk, tour, diagram) as a ``narrative-1`` document.

* ``review_jobs.kind`` and ``review_launcher_requests.kind`` gain ``narrate``.
* ``review_narratives``: one row per review run (``run_id`` unique), the validated document in
  ``doc``, who wrote it in ``generator``. A failed narrate job writes no row.

Tenant-scoped with forced row-level security, like the other review tables. Postgres-only.
Downgrade drops the table and restores the 089/090 kind CHECKs (after deleting narrate rows,
which the old CHECKs reject).
"""

from __future__ import annotations

from alembic import op

revision = "100_review_narratives"
down_revision = "099_review_run_pack_inputs"
branch_labels = None
depends_on = None

TENANT_SETTING = "app.current_tenant_id"
TENANT_DEFAULT = "platform"
TABLE = "review_narratives"
OLD_KINDS = ("review", "reply", "recheck")
KINDS = OLD_KINDS + ("narrate",)
KIND_CHECKS = (
    ("review_jobs", "review_jobs_kind_check"),
    ("review_launcher_requests", "review_launcher_requests_kind_check"),
)
STATUSES = ("completed", "partial")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _set_kinds(kinds: tuple[str, ...]) -> None:
    for table, check in KIND_CHECKS:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {check}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {check} CHECK ({_in('kind', kinds)})")


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    _set_kinds(KINDS)
    op.execute(f"""
        CREATE TABLE {TABLE} (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id VARCHAR(64) NOT NULL DEFAULT '{TENANT_DEFAULT}',
            run_id UUID NOT NULL UNIQUE REFERENCES review_runs(id) ON DELETE CASCADE,
            repo TEXT NOT NULL CHECK (repo ~ '^[^/[:space:]]+/[^/[:space:]]+$'),
            pr_number INTEGER NOT NULL CHECK (pr_number >= 1),
            head_sha TEXT NOT NULL CHECK (head_sha ~ '^[0-9a-f]{{40}}$'),
            status TEXT NOT NULL CHECK ({_in("status", STATUSES)}),
            doc JSONB NOT NULL,
            generator JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        f"CREATE INDEX ix_{TABLE}_pr ON {TABLE} (tenant_id, repo, pr_number, created_at DESC)"
    )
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
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
    # Both tables have forced RLS: bind the default tenant (v1 is single-tenant) so a role that
    # does not bypass RLS can delete the rows the old CHECKs reject.
    op.execute(f"SELECT set_config('{TENANT_SETTING}', '{TENANT_DEFAULT}', true)")
    for table, _check in KIND_CHECKS:
        op.execute(f"DELETE FROM {table} WHERE kind = 'narrate'")
    _set_kinds(OLD_KINDS)
