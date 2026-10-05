"""Two job-support indexes on the 024 (L1 session text) tables, built CONCURRENTLY.

Revision ID: 026_session_digest_indexes
Revises: 025_session_digests

What. The hourly digest job (:mod:`neura.telemetry.session_digest_derivation`)
asks two questions of the large, live L1 tables every run:

* ``ix_telemetry_session_text_state_family`` — a family's members, through
  their state rows (``telemetry_session_text_state.family_root_session_id``).
* ``ix_telemetry_session_text_family_human`` — a partial index answering
  "does this family hold a human prompt?" in one lookup; without it every
  headless family (most of them) scans all its units each run.

Neither changes an answer, but the job does not run without the first: its
candidate query looks up every touched family's members, and without
``ix_telemetry_session_text_state_family`` each lookup scans the whole state
table, so the job checks for the index and ends each run with status
``index_missing`` (after its no-model upkeep) until it is valid. The second
only makes the job slower when missing. A build this migration cannot finish
is still a warning rather than a failed deploy — the boot budget is not the
place to wait for it — and the runbook's out-of-band build finishes it.

Why a revision of its own. ``CREATE INDEX CONCURRENTLY`` cannot run inside a
transaction, so it goes through ``autocommit_block()``, which commits the
migration transaction first. When these builds lived at the end of 025 that
commit carried 025's tables while ``alembic_version`` still read 024; a build
that hit its lock or statement timeout — or a boot SIGTERMed by the
container's ``timeout 90`` — left the tables committed and the stamp behind,
and every later boot died on ``DuplicateTable`` in ``create_table``. Here,
025's DDL and stamp have committed together before anything below runs, and
the builds below never raise.

Why the builds are bounded and non-fatal (the 014 incident). A ``CONCURRENTLY``
build is unbounded in wall time: two heap passes and, between them, a wait for
every concurrent snapshot holder. If the client is killed the server-side
backend keeps building and holds ``SHARE UPDATE EXCLUSIVE``, so the next boot's
attempt queues behind it. So:

1. ``statement_timeout`` (:data:`_DDL_STATEMENT_TIMEOUT`) and ``lock_timeout``
   are set so the *server* aborts a slow build well inside the boot budget —
   no orphaned backend.
2. An index that already exists and is valid is left alone (an operator may
   have pre-built it); an INVALID leftover of an interrupted build is dropped
   before the build and again after a failed one, so a retry never mistakes it
   for done.
3. A build that fails is logged and skipped. The deploy proceeds; finish the
   build out of band per ``docs/telemetry-analytics.md`` §7.4.

On a large L1 corpus, pre-build both indexes before deploying (the runbook's
``CREATE INDEX CONCURRENTLY`` statements); this migration then finds them
valid and does nothing.

Downgrade drops both (``IF EXISTS``) under ``lock_timeout``.
"""

from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

revision = "026_session_digest_indexes"
down_revision = "025_session_digests"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

#: Per-statement ceilings. The container CMD gives the whole telemetry tree
#: ``timeout 90``; two builds plus their invalid-index sweeps have to fit with
#: room for the connection and the other migrations (same budget as 014).
_DDL_STATEMENT_TIMEOUT = "25s"
_DDL_LOCK_TIMEOUT = "5s"

#: ``name -> CREATE statement`` built concurrently on the 024 tables.
INDEXES: dict[str, str] = {
    "ix_telemetry_session_text_state_family": (
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_telemetry_session_text_state_family "
        "ON telemetry_session_text_state (family_root_session_id)"
    ),
    "ix_telemetry_session_text_family_human": (
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_telemetry_session_text_family_human "
        "ON telemetry_session_text (family_root_session_id) WHERE speaker = 'human'"
    ),
}


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def index_validity(name: str) -> bool | None:
    """``True`` valid, ``False`` INVALID, ``None`` absent."""
    return (
        op.get_bind()
        .exec_driver_sql(
            "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
            f"WHERE c.relname = '{name}'"
        )
        .scalar()
    )


def _drop_if_invalid(name: str) -> None:
    """Drop an INVALID leftover of an interrupted build (caller is in autocommit)."""
    if index_validity(name) is False:
        op.execute(sa.text(f"DROP INDEX CONCURRENTLY IF EXISTS {name}"))


def _reason(exc: BaseException) -> str:
    """The server's first line (``canceling statement due to lock timeout``), else the class."""
    detail = str(getattr(exc, "orig", None) or "").strip().splitlines()
    return detail[0] if detail else type(exc).__name__


def build_index(name: str, ddl: str) -> bool:
    """Best-effort bounded build; ``True`` when the index is valid afterwards. Never raises."""
    if index_validity(name) is True:
        return True
    try:
        _drop_if_invalid(name)
        op.execute(sa.text(ddl))
    except Exception as exc:  # noqa: BLE001 — deliberately non-fatal, see the docstring
        log.warning(
            "telemetry migration 026: could not build %s inside the boot budget (%s). "
            "The digest job will not digest until it is built (status index_missing for "
            "the state-family index). Finish the build out of band per "
            "docs/telemetry-analytics.md 7.4.",
            name,
            _reason(exc),
        )
        try:
            _drop_if_invalid(name)
        except Exception:  # noqa: BLE001 — cleanup is advisory
            log.warning("telemetry migration 026: leftover INVALID index %s not swept", name)
        return False
    return index_validity(name) is True


def upgrade() -> None:
    if not _is_postgres():
        return
    built: dict[str, bool] = {}
    with op.get_context().autocommit_block():
        op.execute(sa.text(f"SET lock_timeout = '{_DDL_LOCK_TIMEOUT}'"))
        op.execute(sa.text(f"SET statement_timeout = '{_DDL_STATEMENT_TIMEOUT}'"))
        try:
            for name, ddl in INDEXES.items():
                built[name] = build_index(name, ddl)
        finally:
            op.execute(sa.text("SET lock_timeout = DEFAULT"))
            op.execute(sa.text("SET statement_timeout = DEFAULT"))
    missing = sorted(name for name, ok in built.items() if not ok)
    if missing:
        log.warning(
            "telemetry migration 026 applied with indexes still missing (%s); "
            "finish them per docs/telemetry-analytics.md 7.4.",
            ", ".join(missing),
        )


def downgrade() -> None:
    if not _is_postgres():
        return
    # A plain DROP INDEX takes an ACCESS EXCLUSIVE lock on the live L1 table;
    # queued behind a long reader it would block search and projection for as
    # long as it waits. Fail fast instead, and retry the rollback.
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_DDL_LOCK_TIMEOUT}'"))
    for name in INDEXES:
        op.execute(sa.text(f"DROP INDEX IF EXISTS {name}"))
