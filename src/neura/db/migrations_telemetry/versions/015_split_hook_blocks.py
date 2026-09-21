"""Split ``agg_failures_hourly.hook_blocks`` into blocking / non-blocking.

Revision ID: 015
Revises: 014

Slotted above 014. This migration was authored as ``014`` and re-slotted
to ``015`` when Phase 1C's ``014_scope_event_idempotency`` landed on
``013`` first. 014 is orthogonal to this one: it rescopes the
``telemetry_events`` idempotency key and adds
``ix_telemetry_events_ingested_at``, and never reads, drops or recreates
``agg_failures_hourly``. So the definition this migration recreates
from is still 013's, exactly as when it was written.

What 013 left on the table. ``_extract_claude_hook`` copies Claude's
``attachment.type`` verbatim onto ``FactEvent.hook_outcome``, and the
extractor treats *two* values as "the hook errored":
``'hook_blocking_error'`` and ``'hook_non_blocking_error'`` (see
:data:`neura.telemetry.derivation.event.HOOK_OUTCOME_BLOCKING_ERROR`
and its non-blocking sibling). 013 fixed the literal the ``hook_blocks``
filter matches on, but deliberately kept the column set byte-identical
to 005 — so the non-blocking half was derived, stored, and then
aggregated by nobody. A hook that warns and lets the tool through is
just as interesting to failure mining as one that blocks it; they are
simply different signals and want different counters.

This migration adds ``hook_non_blocking_errors`` beside ``hook_blocks``.
Neither counter can see the other's rows: the two filters are on
disjoint literals.

Why a new migration instead of editing 013. Same constraint 013 and
005 both record: a continuous aggregate's defining SELECT cannot be
``ALTER``-ed — Timescale has no ``ALTER MATERIALIZED VIEW … AS``. The
only way to widen the column set is to drop the view and recreate it,
which is what this migration does. Editing 013 in place would silently
do nothing on any already-migrated database.

Post-deploy step (same constraint 005 and 013 record). The view comes
back ``WITH NO DATA``, so **the historical buckets are empty until they
are re-materialised**. ``CALL refresh_continuous_aggregate(...)``
commits per chunk and cannot run inside a transaction block, and
Alembic wraps every migration in one — so the backfill is out-of-band::

    infisical run -- uv run alembic -c alembic_telemetry.ini upgrade head
    infisical run -- uv run python scripts/refresh_telemetry_caggs.py

The 1-minute live policy re-added below catches the last 7d on its own
within ~60s; only the >7d history waits on the script (or on the daily
historical policy ticking naturally).

The metric column set of this CAGG is mirrored by
``_CAGG_SPECS["failures"].metrics`` in
:mod:`neura.db.repositories.telemetry_agg_repo` and consumed by the
frontend failure-mining preset; both move with this migration.
"""

from __future__ import annotations

from alembic import op

revision = "015"
down_revision = "014"
branch_labels = None
depends_on = None


# The two hook-error literals — mirror
# ``neura.telemetry.derivation.event.HOOK_OUTCOME_BLOCKING_ERROR`` and
# ``HOOK_OUTCOME_NON_BLOCKING_ERROR``. Interpolated into the SQL below:
# trusted module constants, never user input.
# ``tests/test_telemetry_hook_vocabulary.py`` pins the two sides
# together so neither can drift alone.
_HOOK_BLOCKING_OUTCOME = "hook_blocking_error"
_HOOK_NON_BLOCKING_OUTCOME = "hook_non_blocking_error"

_CAGG_NAME = "agg_failures_hourly"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _recreate(*, include_split: bool) -> None:
    """Drop + recreate ``agg_failures_hourly``.

    ``include_split=True`` adds the ``hook_non_blocking_errors``
    counter; ``False`` restores exactly the four-column view 013
    shipped. Select list, GROUP BY and column names are otherwise
    verbatim from 013. ``CASCADE`` on the drop also takes down the two
    refresh policies, so both are re-added afterwards.
    """
    select_columns = [
        "time_bucket(INTERVAL '1 hour', occurred_at) AS bucket",
        "user_id",
        "repo_name",
        f"COUNT(*) FILTER (WHERE hook_outcome = '{_HOOK_BLOCKING_OUTCOME}') AS hook_blocks",
    ]
    if include_split:
        select_columns.append(
            f"COUNT(*) FILTER (WHERE hook_outcome = '{_HOOK_NON_BLOCKING_OUTCOME}') "
            "AS hook_non_blocking_errors"
        )
    select_columns += [
        "COUNT(*) FILTER (WHERE event_type = 'tool_denial') AS tool_denials",
        "COUNT(*) FILTER (WHERE event_type = 'interruption') AS interruptions",
        "COUNT(*) FILTER (WHERE error_type = 'tool_error') AS tool_errors",
    ]
    select_list = ",\n            ".join(select_columns)

    op.execute(f"DROP MATERIALIZED VIEW IF EXISTS {_CAGG_NAME} CASCADE")
    op.execute(
        f"""
        CREATE MATERIALIZED VIEW {_CAGG_NAME}
        WITH (timescaledb.continuous) AS
        SELECT
            {select_list}
        FROM telemetry_fact_events
        GROUP BY bucket, user_id, repo_name
        WITH NO DATA
        """
    )
    # Both policies verbatim from 005/013: live window (1-minute
    # cadence over the last 7d) + historical backfill (daily cadence
    # over everything older than 7d).
    op.execute(
        f"""
        SELECT add_continuous_aggregate_policy(
            '{_CAGG_NAME}',
            start_offset => INTERVAL '7 days',
            end_offset => INTERVAL '1 hour',
            schedule_interval => INTERVAL '1 minute',
            if_not_exists => TRUE
        )
        """
    )
    op.execute(
        f"""
        SELECT add_continuous_aggregate_policy(
            '{_CAGG_NAME}',
            start_offset => NULL,
            end_offset => INTERVAL '7 days',
            schedule_interval => INTERVAL '1 day',
            if_not_exists => TRUE
        )
        """
    )


def upgrade() -> None:
    if not _is_postgres():
        return
    _recreate(include_split=True)


def downgrade() -> None:
    if not _is_postgres():
        return
    _recreate(include_split=False)
