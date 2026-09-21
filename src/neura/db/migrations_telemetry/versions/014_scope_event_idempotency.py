"""Scope event idempotency to the session — fix cross-user event suppression.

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

Ordering. The new index is built *before* the old constraint is
dropped, so there is never a window in which the table is unprotected
against replayed batches. The build cannot fail on *data*: global
uniqueness implies session-scoped uniqueness, so no violating
duplicates can exist at upgrade time.

It can still fail on *infrastructure* — lock timeout, deadlock, a
dropped connection, the container being killed mid-``alembic
upgrade`` — and an interrupted ``CONCURRENTLY`` build leaves an
INVALID index sitting under the target name. A plain ``IF NOT EXISTS``
retry would skip the rebuild, report success, and then drop the old
global constraint, leaving the table with nothing enforcing
``idempotency_key`` and ``ON CONFLICT DO NOTHING`` with no arbiter to
fire. So the upgrade drops any INVALID index of that name first
(:func:`_drop_if_invalid`) and re-checks ``pg_index.indisvalid``
before issuing the ``DROP CONSTRAINT``, raising instead of proceeding
if the replacement is not enforcing.

The same block also adds ``ix_telemetry_events_ingested_at``, which is
what keeps the ``/health`` vendor-drift scans off a full sequential
scan of the hot ingest table.

``CONCURRENTLY`` cannot run inside a transaction block and Alembic
wraps every migration in one, so the index build goes through
``op.get_context().autocommit_block()`` — the supported escape hatch.
A unique *index* is a valid ``ON CONFLICT`` arbiter, so it fully
replaces the constraint for the repository's purposes.

Deploy note — code and migration must ship together. The paired change
in :meth:`neura.db.repositories.telemetry_repo.TelemetryEventRepository._insert_session_batch`
switches the events INSERT to ``ON CONFLICT DO NOTHING`` with no column
target (per ``docs/telemetry-analytics.md`` §5 scar #3), which is
compatible with *both* the old and new constraint shapes — the code is
forward- and backward-safe on its own. What is not safe on its own is
the session-scoped duplicate prefetch: it only becomes correct once
this index exists. Alembic runs at container start before the app
serves traffic, so the ordering holds on a normal deploy.

Downgrade is best-effort. Recreating the global constraint will
**raise** if cross-user duplicates were legitimately ingested while the
scoped index was live — which is precisely the data this migration
exists to let in. That error is deliberately not swallowed: an operator
rolling back must decide which tenant's events to delete first. There
is no correct automatic answer.
"""

from __future__ import annotations

from alembic import op

revision = "014"
down_revision = "013"
branch_labels = None
depends_on = None


_INDEX_NAME = "uq_telemetry_events_session_idempotency"
_OLD_CONSTRAINT_NAME = "uq_telemetry_events_idempotency"
_DRIFT_INDEX_NAME = "ix_telemetry_events_ingested_at"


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
    deadlock, connection drop, the container being killed mid-``alembic
    upgrade`` — leaves the index in place with ``pg_index.indisvalid =
    false``. It enforces nothing, but it *exists*, so a plain
    ``IF NOT EXISTS`` retry skips the rebuild and reports success.
    Verified locally: the second ``CREATE UNIQUE INDEX CONCURRENTLY IF
    NOT EXISTS`` emits ``NOTICE: relation already exists, skipping`` and
    leaves ``indisvalid = f``.

    That matters here because a later statement drops the old global
    constraint. Without this guard a single interrupted deploy ends with
    ``telemetry_events`` carrying no enforced uniqueness on
    ``idempotency_key`` at all, ``ON CONFLICT DO NOTHING`` with no
    arbiter to fire, and nothing in the schema or the logs saying so.

    The check is a client-side ``SELECT`` rather than a ``DO $$ … $$``
    block because ``DROP INDEX CONCURRENTLY`` is refused inside one — a
    ``DO`` body is a transaction block. Caller must already be inside
    :meth:`autocommit_block`.
    """
    if index_validity(name) is False:
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")


def upgrade() -> None:
    if not _is_postgres():
        return

    # Build the replacement first — never leave the table without
    # dedupe protection. CONCURRENTLY needs its own transaction.
    with op.get_context().autocommit_block():
        _drop_if_invalid(_INDEX_NAME)
        op.execute(
            f"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {_INDEX_NAME} "
            "ON telemetry_events (session_id, idempotency_key)"
        )
        # Vendor-drift probe support. ``/health`` windows the trailing
        # 24h of ingest on ``ingested_at``; without this the two drift
        # scans in ``TelemetryAggregateRepository.get_substrate_health``
        # are full sequential scans of the hot ingest table (the only
        # other indexes are the pkey, ``(session_id, seq)`` and the two
        # idempotency uniques), and the endpoint degrades to
        # ``unknown_scan="timed_out"`` in exactly the production
        # conditions the probe exists for.
        _drop_if_invalid(_DRIFT_INDEX_NAME)
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {_DRIFT_INDEX_NAME} "
            "ON telemetry_events (ingested_at)"
        )

    # Only now is it safe to drop the old constraint — and only if the
    # replacement is actually enforcing. A half-applied migration must
    # fail loudly rather than leave the table unprotected.
    if index_validity(_INDEX_NAME) is not True:
        raise RuntimeError(
            f"{_INDEX_NAME} is missing or INVALID after the CONCURRENTLY build; "
            f"refusing to drop {_OLD_CONSTRAINT_NAME} and leave telemetry_events "
            "without an idempotency arbiter. Re-run this migration."
        )

    op.execute(f"ALTER TABLE telemetry_events DROP CONSTRAINT IF EXISTS {_OLD_CONSTRAINT_NAME}")


def downgrade() -> None:
    if not _is_postgres():
        return

    op.execute(f"DROP INDEX IF EXISTS {_DRIFT_INDEX_NAME}")
    op.execute(f"DROP INDEX IF EXISTS {_INDEX_NAME}")
    # Best-effort: raises if cross-user duplicates were ingested while
    # the scoped index was live. See the module docstring — the operator
    # must de-duplicate by hand before this can succeed.
    op.execute(
        f"ALTER TABLE telemetry_events ADD CONSTRAINT {_OLD_CONSTRAINT_NAME} "
        "UNIQUE (idempotency_key)"
    )
