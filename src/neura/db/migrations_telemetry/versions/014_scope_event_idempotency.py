"""Scope event idempotency to the session — EXPAND phase only.

Revision ID: 014
Revises: 013

The bug. 001 created ``uq_telemetry_events_idempotency UNIQUE
(idempotency_key)`` — a **global** constraint. But the daemon's
``idempotency_key`` is a SHA-256 over
``(external_session_id, type, occurred_at, intrinsic_id)`` (see the
design note in the main tree's ``053_telemetry_ingestion``); it carries
no user id and no tool. The key is therefore only unique *per Claude/
Codex session UUID*, not per tenant.

So whenever two users' daemons see the same ``external_session_id`` —
a copied ``~/.claude`` directory, a restored machine image, a shared
pair-programming host — the second user's events collide with the
first's on a global key that was never meant to be global. The
repository's duplicate prefetch counted them as ``deduped`` and the
constraint would have rejected them anyway: silent, unlogged,
unrecoverable data loss that cross-contaminates tenants.

The fix, and why no new column. ``telemetry_sessions`` is already
uniquely keyed on ``(user_id, tool, external_session_id)``, so two
users *always* land on different ``session_id`` values. Scoping
uniqueness to ``(session_id, idempotency_key)`` therefore closes the
cross-user hole completely without adding ``user_id`` to
``telemetry_events`` — the session row is the owner of record, and
re-denormalising the user onto every event row would just be a second
copy of the truth to keep in sync.

Expand/contract — why this migration does NOT drop the old constraint
=====================================================================

An earlier draft of 014 dropped ``uq_telemetry_events_idempotency`` in
the same block that created the replacement. Two independent
adversarial reviews reproduced the same failure and both called it a
blocker (see
``docs/reviews/2026-09-21-feat-transcripts-1c-ingest-hardening-adversarial.md``):

* The **currently deployed** code — ``origin/main``'s
  ``TelemetryEventRepository._insert_session_batch`` — emits
  ``INSERT … ON CONFLICT (idempotency_key) DO NOTHING``. That is a
  *targeted* clause: Postgres has to infer an arbiter index on
  ``idempotency_key`` alone. Drop the global constraint and the
  statement stops being plannable at all —
  ``InvalidColumnReferenceError: there is no unique or exclusion
  constraint matching the ON CONFLICT specification`` (SQLSTATE 42P10),
  verified against a migrated database.
* Railway keeps the previous deployment serving until the new one
  passes ``/health`` (``healthcheckTimeout = 300`` in ``railway.toml``)
  and Alembic runs at *new*-container start. So there is a guaranteed
  window — longer still on a multi-replica service — in which the OLD
  code serves ingest against the NEW schema. Every
  ``POST /api/telemetry/events`` in that window 500s.
* Worse, the rollback was broken. Redeploying the previous image with
  the migration already applied leaves ingest failing *indefinitely*,
  and the old ``downgrade()`` was documented to raise as soon as any
  cross-user duplicate had been ingested — i.e. exactly the data this
  migration exists to admit. There was no automated way back.

So 014 is now **expand-only**: it adds the session-scoped unique index
and leaves ``uq_telemetry_events_idempotency`` exactly where it is.
Both coexist, and the shipped code's *untargeted*
``ON CONFLICT DO NOTHING`` (no column list — it absorbs whichever
arbiter fires) is plannable under either schema shape, old or new.

The contract step — dropping the global constraint — is an operator
action, run by hand against the live database once this release is
confirmed stable and rolling back past it is off the table. It is a
single statement, documented in ``docs/telemetry-analytics.md`` §7.3:

    ALTER TABLE telemetry_events
        DROP CONSTRAINT IF EXISTS uq_telemetry_events_idempotency;

Until it is run, cross-user idempotency-key collisions are still
suppressed — the global constraint is still there. They are suppressed
*silently* rather than as a 500, because the new untargeted
``ON CONFLICT DO NOTHING`` absorbs them. That is the pre-existing
behaviour of this substrate, not a new regression, and it ends the
moment the contract statement runs.

Why the index build is bounded and non-fatal
============================================

``CREATE INDEX CONCURRENTLY`` is unbounded in wall time. It makes two
full heap passes and, between them, waits for every concurrent
snapshot holder to finish — a ``pg_dump``, a
``scripts/backfill_fact_events.py`` run, a rollup job. The container
CMD (``Dockerfile``) runs this tree under ``timeout 90``; if the budget
is exceeded ``timeout`` SIGTERMs the *client* while the *server-side*
backend keeps building, uvicorn is never started, and the restart
rebuilds from zero behind the previous attempt's orphaned
``ShareUpdateExclusiveLock``. Reproduced by review: two boot attempts,
two orphaned DDL backends, ``alembic_version`` still 013, deploy dead
at ``restartPolicyMaxRetries``.

Two changes stop that:

1. ``lock_timeout`` and ``statement_timeout`` are set for the build, so
   the *server* aborts a wedged DDL on its own schedule instead of
   parking until the client is killed. No orphaned backend, no lock
   queue for the next attempt to pile into.
2. A build that does not fit the budget is **logged and skipped**, not
   raised. Because 014 drops nothing, a skipped build leaves a fully
   consistent schema: the old global constraint still enforces
   uniqueness, the shipped untargeted ``ON CONFLICT`` still has an
   arbiter, and the session-scoped duplicate prefetch still returns
   correct answers (the index is a performance aid for it, never a
   correctness precondition). The deploy proceeds; the operator
   finishes the build from the runbook.

On a table large enough to blow the budget the intended path is that
the operator has already built both indexes *before* the deploy, with
the runbook's ``CREATE … CONCURRENTLY`` statements. This migration then
sees them valid and does nothing at all.

An interrupted ``CONCURRENTLY`` build leaves an INVALID index under the
target name; a plain ``IF NOT EXISTS`` retry would skip the rebuild and
report success. :func:`_drop_if_invalid` sweeps that leftover before
each build, and again after a failed one. ``CONCURRENTLY`` cannot run
inside a transaction block and Alembic wraps every migration in one, so
the build goes through ``op.get_context().autocommit_block()`` — the
supported escape hatch.

The same block also adds ``ix_telemetry_events_ingested_at``, which is
what keeps the ``/health`` vendor-drift scans off a full sequential
scan of the hot ingest table.

Downgrade drops both indexes. It does not touch
``uq_telemetry_events_idempotency`` because this migration never did.
"""

from __future__ import annotations

import logging

from alembic import op

revision = "014"
down_revision = "013"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")


_INDEX_NAME = "uq_telemetry_events_session_idempotency"
# Named here only so the contract statement in the docstring and the
# runbook can be grepped back to this migration. 014 never drops it.
_OLD_CONSTRAINT_NAME = "uq_telemetry_events_idempotency"
_DRIFT_INDEX_NAME = "ix_telemetry_events_ingested_at"

# Per-statement ceilings for the CONCURRENTLY builds. The container CMD
# gives this whole tree ``timeout 90``; two builds plus their
# invalid-index sweeps have to fit inside that with room for the
# connection and the other migrations, so each statement gets 25s of
# work and 5s of lock wait. Anything slower is a table big enough that
# the operator should have pre-built the index out of band.
_DDL_STATEMENT_TIMEOUT = "25s"
_DDL_LOCK_TIMEOUT = "5s"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def index_validity(name: str) -> bool | None:
    """``True`` valid, ``False`` INVALID, ``None`` absent.

    Module-level (not underscore-private) so the migration test can call
    it against a live database without reaching into private names.
    """
    return (
        op.get_bind()
        .exec_driver_sql(
            "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
            f"WHERE c.relname = '{name}'"
        )
        .scalar()
    )


def _drop_if_invalid(name: str) -> None:
    """Remove a leftover INVALID index of *name* before rebuilding it.

    ``CREATE INDEX CONCURRENTLY`` that is interrupted — lock timeout,
    statement timeout, deadlock, connection drop, the container being
    killed mid-``alembic upgrade`` — leaves the index in place with
    ``pg_index.indisvalid = false``. It enforces nothing, but it
    *exists*, so a plain ``IF NOT EXISTS`` retry skips the rebuild and
    reports success. Verified locally: the second ``CREATE UNIQUE INDEX
    CONCURRENTLY IF NOT EXISTS`` emits ``NOTICE: relation already
    exists, skipping`` and leaves ``indisvalid = f``.

    The check is a client-side ``SELECT`` rather than a ``DO $$ … $$``
    block because ``DROP INDEX CONCURRENTLY`` is refused inside one — a
    ``DO`` body is a transaction block. Caller must already be inside
    :meth:`autocommit_block`.
    """
    if index_validity(name) is False:
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")


def _build_index(name: str, ddl: str) -> bool:
    """Best-effort bounded ``CONCURRENTLY`` build. ``True`` if valid after.

    Never raises. See the module docstring: because 014 drops nothing, a
    build that does not fit the boot budget leaves a completely
    consistent schema, so failing the deploy over it would be strictly
    worse than logging it and letting the operator finish out of band.
    """
    if index_validity(name) is True:
        return True
    try:
        _drop_if_invalid(name)
        op.execute(ddl)
    except Exception as exc:  # noqa: BLE001 — deliberately non-fatal
        log.warning(
            "telemetry migration 014: could not build %s inside the boot budget (%s). "
            "The schema is unchanged and safe — uq_telemetry_events_idempotency still "
            "enforces uniqueness and ON CONFLICT DO NOTHING still has an arbiter. "
            "Finish the build out of band per docs/telemetry-analytics.md 7.3.",
            name,
            exc,
        )
        # An aborted CONCURRENTLY build leaves an INVALID index behind.
        # Sweep it now so the next attempt is not a silent no-op skip.
        try:
            _drop_if_invalid(name)
        except Exception:  # noqa: BLE001 — cleanup is advisory
            log.warning("telemetry migration 014: leftover INVALID index %s not swept", name)
        return False
    return index_validity(name) is True


def upgrade() -> None:
    if not _is_postgres():
        return

    # CONCURRENTLY needs its own transaction. The timeouts make the
    # SERVER abort a wedged build, which is what stops the boot-time
    # ``timeout 90`` from killing the client and orphaning the backend.
    with op.get_context().autocommit_block():
        op.execute(f"SET lock_timeout = '{_DDL_LOCK_TIMEOUT}'")
        op.execute(f"SET statement_timeout = '{_DDL_STATEMENT_TIMEOUT}'")
        try:
            built = _build_index(
                _INDEX_NAME,
                f"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {_INDEX_NAME} "
                "ON telemetry_events (session_id, idempotency_key)",
            )
            # Vendor-drift probe support. ``/health`` windows the trailing
            # 24h of ingest on ``ingested_at``; without this the two drift
            # scans in ``TelemetryAggregateRepository.get_substrate_health``
            # are full sequential scans of the hot ingest table (the only
            # other indexes are the pkey, ``(session_id, seq)`` and the two
            # idempotency uniques), and the endpoint degrades to
            # ``unknown_scan="timed_out"`` in exactly the production
            # conditions the probe exists for.
            drift_built = _build_index(
                _DRIFT_INDEX_NAME,
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {_DRIFT_INDEX_NAME} "
                "ON telemetry_events (ingested_at)",
            )
        finally:
            op.execute("SET lock_timeout = DEFAULT")
            op.execute("SET statement_timeout = DEFAULT")

    if not (built and drift_built):
        log.warning(
            "telemetry migration 014 applied with an index still missing (%s=%s, %s=%s). "
            "Ingest is unaffected; finish the builds per docs/telemetry-analytics.md 7.3.",
            _INDEX_NAME,
            built,
            _DRIFT_INDEX_NAME,
            drift_built,
        )


def downgrade() -> None:
    if not _is_postgres():
        return

    # Only the indexes this migration added. ``uq_telemetry_events_idempotency``
    # was never dropped on the way up, so there is nothing to restore and
    # no hand de-duplication for an operator to do.
    op.execute(f"DROP INDEX IF EXISTS {_DRIFT_INDEX_NAME}")
    op.execute(f"DROP INDEX IF EXISTS {_INDEX_NAME}")
