"""Claude workflow runs: reclassify ``wf_*`` sessions as ``workflow_run`` — data only.

Revision ID: 029_workflow_run_kind
Revises: 028_session_repo_inference

Why. The code-telemetry daemon ingests a Claude workflow's directory
(``~/.claude/projects/<proj>/<session>/subagents/workflows/wf_<id>/``:
``journal.jsonl``, ``state.json``, ``wf_<id>.json``) as one session with the
external id ``wf_<id>``. Ingest decided ``kind`` from line content alone, and
a journal line (``{"type": "started" | "result" | "launched" | "failed",
"key", "agentId"}``) names no run, so every such session landed as
``human_root``: a "human" session with no parent, no repository and no
conversation. Ingest now classifies them by external id
(:func:`neura.telemetry.chat_network.session_kind_from_external_id`); this
revision corrects the rows already stored.

What. One statement: ``telemetry_sessions.kind`` becomes ``workflow_run`` for
every Claude session whose external id starts with ``wf_`` and whose kind is
``human_root`` (or was never set), and each corrected row is recorded in
``telemetry_session_kind_corrections`` with the kind it had. Nothing else
stores a copy of ``kind``: the readers that must not show a workflow run as a
human session (the rolled-up session list, the repository facets) read
``telemetry_sessions.kind`` directly, and the derived tables need no rewrite —
see "Derived tables" below.

Bounded like 024–028: a short ``lock_timeout`` (this runs at container boot
under ``timeout 90``, against a table live ingest writes) and a statement
timeout. The predicate scans ``telemetry_sessions`` once (no index leads with
``external_session_id``); the table is tens of thousands of rows. Re-runnable:
a second run finds nothing left to correct, and the audit insert is
``ON CONFLICT DO NOTHING``.

Derived tables.

* ``telemetry_session_text`` / ``_state``: a ``wf_`` journal yields no text
  units (no line is natural language), so there are no rows to re-attribute.
  The state row's ``context_key`` changes meaning (the session is now agent
  driven), which re-projects the session — to nothing — the next time it has
  activity. Its family root stays final: the family-root walk treats a Claude
  ``wf_`` run as a final root (no link to it is ever uploaded).
* Digests and jev repository inference only consider families holding a
  ``human`` unit, so no digest or inference row exists for these sessions.
* ``telemetry_fact_productivity_sessions`` / ``telemetry_prompt_quality_sessions``
  class them ``interactive_no_prompt`` (no prompt was ever found), which no
  human-only reader counts; the classifier does not read ``workflow_run``, so
  a re-derivation produces the same class.
* ``telemetry_fact_sessions`` and the continuous aggregates carry no ``kind``.

Downgrade restores the recorded kind on exactly the rows this revision
corrected (and that are still ``workflow_run``), then drops the audit table.
It does not touch ``wf_`` sessions ingested after the upgrade: new ingest
writes them as ``workflow_run`` from the start, and the previous release
never lowers a kind either, so those rows stay ``workflow_run`` — correct, and
nothing the previous release reads breaks on them. The audit table has no
foreign key on purpose: adding one would take ``SHARE ROW EXCLUSIVE`` on
``telemetry_sessions``, and an id whose session was purged simply matches
nothing on the way down.
"""

from __future__ import annotations

from collections.abc import Callable

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "029_workflow_run_kind"
down_revision = "028_session_repo_inference"
branch_labels = None
depends_on = None

AUDIT_TABLE = "telemetry_session_kind_corrections"
#: Names the correction in the audit table, so a later one can share it.
REASON = "claude_workflow_journal"
#: ``LIKE`` pattern of a Claude workflow run's external id: the backslash (the
#: default ``LIKE`` escape) makes the underscore literal.
_WF_PATTERN = r"wf\_%"

# Same budgets as 028.
_LOCK_TIMEOUT = "5s"
_STATEMENT_TIMEOUT = "60s"

_RECLASSIFY_SQL = f"""
WITH corrected AS (
    UPDATE telemetry_sessions s
    SET kind = 'workflow_run'
    FROM (
        SELECT id, kind AS previous_kind FROM telemetry_sessions
        WHERE tool = 'claude'
          AND external_session_id LIKE :pattern
          AND (kind = 'human_root' OR kind IS NULL)
        FOR UPDATE
    ) old
    WHERE s.id = old.id
    RETURNING s.id, old.previous_kind
)
INSERT INTO {AUDIT_TABLE} (session_id, previous_kind, new_kind, reason)
SELECT id, previous_kind, 'workflow_run', :reason FROM corrected
ON CONFLICT (session_id, reason) DO NOTHING
"""

_RESTORE_SQL = f"""
UPDATE telemetry_sessions s
SET kind = c.previous_kind
FROM {AUDIT_TABLE} c
WHERE c.session_id = s.id
  AND c.reason = :reason
  AND s.kind = c.new_kind
"""


def _bounded(apply: Callable[[], None]) -> None:
    """Run ``apply`` under the budgets, then reset them (see 028).

    ``SET`` + reset rather than ``SET LOCAL``: every revision of one
    ``alembic upgrade`` shares a transaction, and a later revision must not
    inherit this one's statement timeout.
    """
    op.execute(f"SET lock_timeout = '{_LOCK_TIMEOUT}'")
    op.execute(f"SET statement_timeout = '{_STATEMENT_TIMEOUT}'")
    # Reset only on success. After a failure the transaction is aborted, so a
    # reset would raise InFailedSQLTransactionError and hide the real error
    # (a LockNotAvailable, say); the rollback reverts these non-LOCAL SETs.
    apply()
    op.execute("SET lock_timeout = DEFAULT")
    op.execute("SET statement_timeout = DEFAULT")


def _create_audit_table() -> None:
    op.create_table(
        AUDIT_TABLE,
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
            comment="telemetry_sessions.id (no foreign key: see migration 029).",
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "previous_kind",
            sa.Text(),
            nullable=True,
            comment="Kind before the correction; NULL when it was never set.",
        ),
        sa.Column("new_kind", sa.Text(), nullable=False),
        sa.Column(
            "corrected_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.PrimaryKeyConstraint(
            "session_id", "reason", name="pk_telemetry_session_kind_corrections"
        ),
        comment="Session kinds a data migration corrected, so its downgrade can restore them.",
        if_not_exists=True,
    )


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return

    def _apply() -> None:
        _create_audit_table()
        op.execute(sa.text(_RECLASSIFY_SQL).bindparams(pattern=_WF_PATTERN, reason=REASON))

    _bounded(_apply)


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return

    def _apply() -> None:
        op.execute(sa.text(_RESTORE_SQL).bindparams(reason=REASON))
        op.execute(f"DROP TABLE IF EXISTS {AUDIT_TABLE}")

    _bounded(_apply)
