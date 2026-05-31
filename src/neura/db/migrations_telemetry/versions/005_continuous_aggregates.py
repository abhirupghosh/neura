"""Phase 4 continuous aggregates over ``telemetry_fact_events`` (NEURA-649).

Five Timescale continuous aggregates bucketed at the **hour** grain.
Downstream callers roll up to day / week with a second-pass
``time_bucket`` on the hour-bucketed materialized view — that keeps a
single CAGG per metric instead of one-per-bucket-grain, and avoids the
storage / refresh cost of materialising every bucket size up front.

Why hour-grain.

* The dashboards we plan to ship (per-user activity, per-repo tool mix,
  per-skill usage, token spend, failure heatmap) all show ≤ 7d of data
  by default — 168 hourly buckets is a small enough fan-out to render
  fast and accept-able to roll up further on the wire.
* A second-pass ``time_bucket('1 day', bucket)`` is a cheap GROUP BY
  over already-pre-aggregated rows — no need to re-scan the underlying
  hypertable. Same for ``'1 week'`` rollups.
* Hour is also the policy ``schedule_interval`` lower bound we care
  about: the live-data refresh runs every minute over the last 7d so a
  freshly-ingested event is queryable within ~60s.

ADR 0023 / Decision 4 locks the CAGG list at five — sessions / tools /
skills / tokens / failures. Anything finer (per-tool-per-error,
per-file-type, …) is a downstream query against the underlying
hypertable, not a new CAGG.

Refresh policy shape.

Each CAGG gets two policies:

1. **Live window** — ``start_offset = INTERVAL '7 days'``,
   ``end_offset = INTERVAL '1 hour'``, ``schedule_interval = INTERVAL
   '1 minute'``. Keeps the dashboard's default-view window fresh; the
   1h end-offset gives the current-hour bucket time to fill before we
   try to refresh it (a bucket refreshed mid-hour will be re-refreshed
   later — fine, but wastes work).
2. **Historical backfill** — ``start_offset = NULL`` (all time),
   ``end_offset = INTERVAL '7 days'``, ``schedule_interval = INTERVAL
   '1 day'``. Catches late-arriving rows that landed outside the live
   window (a daemon catching up on a backlog after a laptop sleep).

Backfill at deploy time, NOT inside the migration. CAGGs are created
``WITH NO DATA`` so the DDL is fast. ``CALL
refresh_continuous_aggregate(name, NULL, NULL)`` cannot run inside a
transaction block (it commits internally per chunk), so we run it
out-of-band via :mod:`scripts.refresh_telemetry_caggs` immediately
after the ``alembic upgrade``. Until that one-shot backfill runs, the
1-minute live policy still catches up the most recent 7d window for
us; only the historical (>7d) buckets stay empty until the script
runs or until the daily historical policy ticks naturally.

CAGG syntax constraints we worked around:

* ``WHERE`` clauses inside a CAGG SELECT are restricted (no subqueries,
  no non-immutable functions). Where Phase 4's metrics need a filter
  ("only tool_call rows", "only skill_name IS NOT NULL"), we use
  ``COUNT(*) FILTER (WHERE …)`` so the constraint stays a per-row
  aggregate filter — fully supported.
* CAGGs cannot reference non-immutable functions in the SELECT.
  ``time_bucket`` is the one exception (it's marked stable + parallel
  safe). Everything else is straight column references + integer
  aggregates.
* Group columns must appear in the SELECT. Each CAGG groups by the
  *natural* dimensions for its metric — bucket + (user, repo, …) —
  and projects the metrics at the end. Downstream roll-up queries
  filter / re-group by a subset.
"""

from __future__ import annotations

from alembic import op

revision = "005"
down_revision = "004"
branch_labels = None
depends_on = None


# Five CAGG names in the order they're created. Listed here once so the
# refresh-policy + manual-refresh loops + downgrade() walk the same set.
_CAGG_NAMES = (
    "agg_sessions_hourly",
    "agg_tool_calls_hourly",
    "agg_skill_invocations_hourly",
    "agg_tokens_hourly",
    "agg_failures_hourly",
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    # ------------------------------------------------------------------
    # 1. agg_sessions_hourly — distinct session / user counts per hour.
    #
    # ``COUNT(DISTINCT user_id)`` looks redundant given the GROUP BY on
    # user_id, but it lets the downstream day/week rollup compute
    # distinct-active-users via ``SUM(distinct_users)`` over the
    # smaller bucketed view rather than re-scanning the hypertable.
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE MATERIALIZED VIEW agg_sessions_hourly
        WITH (timescaledb.continuous) AS
        SELECT
            time_bucket(INTERVAL '1 hour', occurred_at) AS bucket,
            user_id,
            repo_name,
            COUNT(DISTINCT session_id) AS sessions,
            COUNT(DISTINCT user_id) AS distinct_users
        FROM telemetry_fact_events
        GROUP BY bucket, user_id, repo_name
        WITH NO DATA
        """
    )

    # ------------------------------------------------------------------
    # 2. agg_tool_calls_hourly — per-tool call counts + error counts.
    #
    # FILTER (WHERE tool_name_canonical IS NOT NULL) on the count keeps
    # the metric clean (only rows that actually carry a tool name
    # contribute). The GROUP BY includes tool_name_canonical so each
    # tool gets its own bucket — null tool_names collapse into a single
    # "no-tool" bucket per (user, repo, hour), which is the closest
    # CAGG-compatible analog to a WHERE clause without a sub-query.
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE MATERIALIZED VIEW agg_tool_calls_hourly
        WITH (timescaledb.continuous) AS
        SELECT
            time_bucket(INTERVAL '1 hour', occurred_at) AS bucket,
            user_id,
            repo_name,
            tool_name_canonical,
            COUNT(*) FILTER (WHERE tool_name_canonical IS NOT NULL) AS tool_calls,
            COUNT(*) FILTER (WHERE error_type IS NOT NULL) AS tool_errors
        FROM telemetry_fact_events
        GROUP BY bucket, user_id, repo_name, tool_name_canonical
        WITH NO DATA
        """
    )

    # ------------------------------------------------------------------
    # 3. agg_skill_invocations_hourly — skill_name × skill_source.
    #
    # Same FILTER-instead-of-WHERE pattern as agg_tool_calls. Group key
    # carries skill_source so downstream rollups can distinguish
    # tool-invoked skills from slash-command-invoked ones without a
    # join.
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE MATERIALIZED VIEW agg_skill_invocations_hourly
        WITH (timescaledb.continuous) AS
        SELECT
            time_bucket(INTERVAL '1 hour', occurred_at) AS bucket,
            user_id,
            repo_name,
            skill_name,
            skill_source,
            COUNT(*) FILTER (WHERE skill_name IS NOT NULL) AS invocations
        FROM telemetry_fact_events
        GROUP BY bucket, user_id, repo_name, skill_name, skill_source
        WITH NO DATA
        """
    )

    # ------------------------------------------------------------------
    # 4. agg_tokens_hourly — token spend rolled up by model.
    #
    # COALESCE(SUM(...), 0) so NULL token columns (any event_type other
    # than assistant_message) don't propagate. BIGINT-shaped totals —
    # the CAGG view inherits the source column type (INTEGER per
    # migration 002), which is fine for the per-hour bucket (an
    # individual hour ≤ 2^31 tokens by orders of magnitude).
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE MATERIALIZED VIEW agg_tokens_hourly
        WITH (timescaledb.continuous) AS
        SELECT
            time_bucket(INTERVAL '1 hour', occurred_at) AS bucket,
            user_id,
            repo_name,
            gen_ai_request_model,
            COALESCE(SUM(input_tokens), 0) AS input_tokens,
            COALESCE(SUM(output_tokens), 0) AS output_tokens,
            COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
            COALESCE(SUM(cache_create_tokens), 0) AS cache_create_tokens
        FROM telemetry_fact_events
        GROUP BY bucket, user_id, repo_name, gen_ai_request_model
        WITH NO DATA
        """
    )

    # ------------------------------------------------------------------
    # 5. agg_failures_hourly — hook blocks / tool denials / interruptions
    #    / tool errors, four parallel counters per (user, repo, hour).
    #
    # Stored as four columns rather than one bucket per failure kind
    # because dashboards always want all four at once ("show me this
    # user's failure mix this week"). Single GROUP BY → one row per
    # (user, repo, hour) instead of four.
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE MATERIALIZED VIEW agg_failures_hourly
        WITH (timescaledb.continuous) AS
        SELECT
            time_bucket(INTERVAL '1 hour', occurred_at) AS bucket,
            user_id,
            repo_name,
            COUNT(*) FILTER (WHERE hook_outcome = 'blocking_error') AS hook_blocks,
            COUNT(*) FILTER (WHERE event_type = 'tool_denial') AS tool_denials,
            COUNT(*) FILTER (WHERE event_type = 'interruption') AS interruptions,
            COUNT(*) FILTER (WHERE error_type = 'tool_error') AS tool_errors
        FROM telemetry_fact_events
        GROUP BY bucket, user_id, repo_name
        WITH NO DATA
        """
    )

    # ------------------------------------------------------------------
    # Refresh policies. Two per CAGG: live window (1-minute cadence
    # over the last 7d) + historical backfill (daily cadence over
    # everything older than 7d). ``if_not_exists => TRUE`` makes a
    # re-run of the migration against a partially-applied DB a no-op.
    #
    # NB: backfilling the existing rows is a one-shot out-of-band step
    # (``scripts/refresh_telemetry_caggs.py``); we can't do it here
    # because ``CALL refresh_continuous_aggregate(...)`` cannot run
    # inside a transaction block and Alembic wraps every migration in
    # one. The 1-minute live policy will keep the last 7d hot
    # immediately; the daily historical policy ticks every 24h. The
    # script is what gets us from cold to fully-backfilled at deploy.
    # ------------------------------------------------------------------
    for cagg_name in _CAGG_NAMES:
        op.execute(
            f"""
            SELECT add_continuous_aggregate_policy(
                '{cagg_name}',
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
                '{cagg_name}',
                start_offset => NULL,
                end_offset => INTERVAL '7 days',
                schedule_interval => INTERVAL '1 day',
                if_not_exists => TRUE
            )
            """
        )


def downgrade() -> None:
    if not _is_postgres():
        return

    # Drop the materialized views — Timescale takes the refresh
    # policies down with the view. ``CASCADE`` lifts dependent objects
    # (the hypertable invalidation log, the continuous aggregate
    # metadata row). Walked in reverse to mirror the upgrade order.
    for cagg_name in reversed(_CAGG_NAMES):
        op.execute(f"DROP MATERIALIZED VIEW IF EXISTS {cagg_name} CASCADE")
