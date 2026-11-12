"""Drop the payload of finished review launcher requests.

Revision ID: 092_launcher_prune_payload
Revises: 091_outreach_leads

``review_launcher_requests.payload`` holds the prepared job as
``neura_review.launcher.wire`` JSON, PR checkout included (often 100 MB or
more). Only a claim of a pending row reads it, but migration 090 kept it on
every row forever, which grew the main database by gigabytes a day. The
repository now replaces it with ``{"pruned": true}`` in the same UPDATE that
moves a row to ``succeeded``, ``failed`` or ``cancelled``; this migration does
the same for rows that finished earlier.

Idempotent: rows that already hold the marker (either spelling, since ops
blanked production by hand on 2026-11-11) are skipped. ``text`` equality
compares lengths before detoasting, so the check does not read the old
payloads. The table has ``FORCE ROW LEVEL SECURITY``, so the tenant GUC is
bound first; a role that bypasses RLS updates every tenant's rows anyway. Space is returned to the
operating system only by ``VACUUM FULL``, which takes an exclusive lock and so
is an ops step, not part of this migration.

Postgres-only. Downgrade is a no-op: the dropped payloads cannot be restored and
no code reads them.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "092_launcher_prune_payload"
down_revision = "091_outreach_leads"
branch_labels = None
depends_on = None

TABLE = "review_launcher_requests"
TENANT_SETTING = "app.current_tenant_id"
DEFAULT_TENANT_ID = "platform"
TERMINAL = ("succeeded", "failed", "cancelled")
PRUNED_PAYLOAD = '{"pruned": true}'
ALREADY_PRUNED = (PRUNED_PAYLOAD, '{"pruned":true}')


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"SELECT set_config('{TENANT_SETTING}', '{DEFAULT_TENANT_ID}', true)")
    # The markers are bound, not inlined: ``:true`` in SQL text is a bind name.
    op.execute(
        sa.text(
            f"UPDATE {TABLE} SET payload = :marker "
            "WHERE status IN :terminal AND payload NOT IN :pruned"
        ).bindparams(
            sa.bindparam("marker", PRUNED_PAYLOAD),
            sa.bindparam("terminal", list(TERMINAL), expanding=True),
            sa.bindparam("pruned", list(ALREADY_PRUNED), expanding=True),
        )
    )


def downgrade() -> None:
    return
