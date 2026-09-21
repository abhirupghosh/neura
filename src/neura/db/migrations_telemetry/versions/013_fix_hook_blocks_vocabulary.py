"""Fix ``agg_failures_hourly.hook_blocks`` — wrong ``hook_outcome`` literal.

Revision ID: 013
Revises: 012

The bug. Migration 005 built ``agg_failures_hourly`` with
``COUNT(*) FILTER (WHERE hook_outcome = 'blocking_error')``, but
``hook_outcome`` is only ever written by
:func:`neura.telemetry.derivation.event._extract_claude_hook`, which
copies Claude's ``attachment.type`` verbatim — and the blocking value
there is ``'hook_blocking_error'``, never the bare ``'blocking_error'``.
The filter therefore matches nothing and ``hook_blocks`` is
structurally always 0. Every other reader of the same vocabulary
already spells it correctly (``scripts/backfill_fact_sessions.py``,
:mod:`neura.telemetry.session_shape`), so 005 is the odd one out.

Why a new migration instead of editing 005. 005 is applied in prod, and
a continuous aggregate's defining SELECT cannot be ``ALTER``-ed —
Timescale has no ``ALTER MATERIALIZED VIEW … AS``. The only way to
change the filter is to drop the view and recreate it, which is exactly
what this migration does. Editing 005 in place would silently do
nothing on any already-migrated database.

Post-deploy step (same constraint 005 records). The view comes back
``WITH NO DATA``, so **the historical buckets are empty until they are
re-materialised**. ``CALL refresh_continuous_aggregate(...)`` commits
per chunk and cannot run inside a transaction block, and Alembic wraps
every migration in one — so the backfill is out-of-band::

    infisical run -- uv run alembic -c alembic_telemetry.ini upgrade head
    infisical run -- uv run python scripts/refresh_telemetry_caggs.py

The 1-minute live policy re-added below catches the last 7d on its own
within ~60s; only the >7d history waits on the script (or on the daily
historical policy ticking naturally).

Deliberately NOT done here: splitting ``hook_blocks`` into blocking /
non-blocking counters. The metric column set of this CAGG is mirrored
by ``_CAGG_SPECS["failures"].metrics`` in
:mod:`neura.db.repositories.telemetry_agg_repo` and consumed by the
frontend failure-mining preset; widening it is a separate change. This
migration keeps the column set byte-identical to 005 and fixes only the
filter literal.
"""

from __future__ import annotations

from alembic import op

revision = "013"
down_revision = "012"
branch_labels = None
depends_on = None


# The one true blocking-hook literal — mirrors
# ``neura.telemetry.derivation.event.HOOK_OUTCOME_BLOCKING_ERROR``.
# Interpolated into the SQL below: a trusted module constant, never
# user input. ``tests/test_telemetry_hook_vocabulary.py`` pins the two
# sides together so neither can drift alone.
_HOOK_BLOCKING_OUTCOME = "hook_blocking_error"

# What 005 shipped, kept here so ``downgrade()`` restores the tree
# exactly as it was.
_HOOK_BLOCKING_OUTCOME_LEGACY = "blocking_error"

_CAGG_NAME = "agg_failures_hourly"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _recreate(hook_outcome_literal: str) -> None:
    """Drop + recreate ``agg_failures_hourly`` with the given filter.

    Select list, GROUP BY and column names are verbatim from
    005; only the ``hook_blocks`` filter literal varies. ``CASCADE``
    on the drop also takes down the two refresh policies 005 attached,
    so both are re-added afterwards.
    """
    op.execute(f"DROP MATERIALIZED VIEW IF EXISTS {_CAGG_NAME} CASCADE")
    op.execute(
        f"""
        CREATE MATERIALIZED VIEW {_CAGG_NAME}
        WITH (timescaledb.continuous) AS
        SELECT
            time_bucket(INTERVAL '1 hour', occurred_at) AS bucket,
            user_id,
            repo_name,
            COUNT(*) FILTER (WHERE hook_outcome = '{hook_outcome_literal}') AS hook_blocks,
            COUNT(*) FILTER (WHERE event_type = 'tool_denial') AS tool_denials,
            COUNT(*) FILTER (WHERE event_type = 'interruption') AS interruptions,
            COUNT(*) FILTER (WHERE error_type = 'tool_error') AS tool_errors
        FROM telemetry_fact_events
        GROUP BY bucket, user_id, repo_name
        WITH NO DATA
        """
    )
    # Both policies verbatim from 005: live window (1-minute cadence
    # over the last 7d) + historical backfill (daily cadence over
    # everything older than 7d).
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
    _recreate(_HOOK_BLOCKING_OUTCOME)


def downgrade() -> None:
    if not _is_postgres():
        return
    _recreate(_HOOK_BLOCKING_OUTCOME_LEGACY)
