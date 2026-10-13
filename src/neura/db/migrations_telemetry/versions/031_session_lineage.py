"""Session lineage: parent provenance and a materialized family root. EXPAND only.

Revision ID: 031_session_lineage
Revises: 030_task_notification_speaker

Why. The transcripts pages list the sessions people started; a session another
agent or a program launched lives on its parent's page
(``neura.telemetry.session_lineage``). Two facts that decision needs were not
stored:

* *How* a parent was read. ``parent_external_id`` is first-write-wins over
  every rule ``parent_id_from_payload`` has, including a ``<source_thread_id>``
  read from free text and a Codex user fork's ``forked_from_id``. A person who
  quotes a thread id, or forks a conversation, is still a person: those links
  must not fold a session under another. ``parent_via`` records the rule.
* *Which row stands for a session* in a rolled-up list. Computing it at read
  time meant a recursive walk per request. ``lineage_root_id`` stores it.

What. ``ADD COLUMN parent_via TEXT`` and ``ADD COLUMN lineage_root_id UUID``:
nullable, no default, so a catalog change with no table rewrite, and nothing
else. No index (no reader looks a session up by its root) and no data: every
telemetry revision runs in one transaction, and a backfill here would hold
``ACCESS EXCLUSIVE`` on ``telemetry_sessions`` (and stall every ingest and
read) for as long as it took to read the sessions' edges and first events.

The data comes after deploy, in id-ranged batches that commit one at a time
under a statement timeout: the lineage sweep
(``neura.queue.jobs.lineage_roots``, hourly, not gated by a feature flag)
recovers ``parent_via`` from each session's events and edges, reclassifies
Codex agent runs an older release stored as ``human_root`` (audited in
``telemetry_session_kind_corrections``, reason ``codex_agent_source``) and
materializes ``lineage_root_id``. Ingest does the same for each uploaded
session. Until a row is reached, readers treat a ``NULL`` ``parent_via`` as
lineage and a ``NULL`` root as "probe the parent live", which is what the
previous release did.

Rolling deploy. The previous release ignores both columns; rows it writes
keep ``NULL`` in both and are picked up by the next batch for that session
or the next sweep.

Downgrade restores the kinds the sweep corrected (bounded by the audit rows),
then drops the columns.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "031_session_lineage"
down_revision = "030_task_notification_speaker"
branch_labels = None
depends_on = None

AUDIT_TABLE = "telemetry_session_kind_corrections"
#: Mirrors ``neura.telemetry.session_lineage.CODEX_KIND_REASON`` (frozen: a
#: migration never imports application code).
REASON = "codex_agent_source"

_LOCK_TIMEOUT = "5s"
_STATEMENT_TIMEOUT = "60s"

_RESTORE_KIND_SQL = f"""
UPDATE telemetry_sessions s
SET kind = c.previous_kind
FROM {AUDIT_TABLE} c
WHERE c.session_id = s.id AND c.reason = '{REASON}' AND s.kind = c.new_kind
"""


def _bounded(statements: list[str]) -> None:
    """Run ``statements`` under the budgets, then reset them (see 028 / 029)."""
    op.execute(f"SET lock_timeout = '{_LOCK_TIMEOUT}'")
    op.execute(f"SET statement_timeout = '{_STATEMENT_TIMEOUT}'")
    for statement in statements:
        op.execute(sa.text(statement))
    op.execute("SET lock_timeout = DEFAULT")
    op.execute("SET statement_timeout = DEFAULT")


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    _bounded(
        [
            "ALTER TABLE telemetry_sessions ADD COLUMN IF NOT EXISTS parent_via TEXT",
            "ALTER TABLE telemetry_sessions ADD COLUMN IF NOT EXISTS lineage_root_id UUID",
        ]
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    _bounded(
        [
            _RESTORE_KIND_SQL,
            f"DELETE FROM {AUDIT_TABLE} WHERE reason = '{REASON}'",
            "ALTER TABLE telemetry_sessions DROP COLUMN IF EXISTS lineage_root_id",
            "ALTER TABLE telemetry_sessions DROP COLUMN IF EXISTS parent_via",
        ]
    )
