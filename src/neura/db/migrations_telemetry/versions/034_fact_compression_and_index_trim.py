"""Compress old ``telemetry_fact_events`` chunks, drop two dead indexes, slow CAGG refresh.

Revision ID: 034_fact_compression
Revises: 033_efficiency_inputs

Why. On 2026-11-12 the telemetry database was 82 GB and growing about
0.65 GB a day with no retention. ``telemetry_fact_events`` was 11 GB in
weekly chunks with compression off, and its indexes (6.3 GB) were larger than
its data. Two indexes on other tables were dead weight:

* ``ix_telemetry_events_session_seq`` (1.4 GB) on ``(session_id, seq)``
  duplicates the unique index behind ``uq_telemetry_events_seq``, which has
  the same columns in the same order. Every query that used one can use the
  other.
* ``ix_telemetry_fact_transitions_node_pair_time`` (323 MB) had
  ``idx_scan = 0``. The only reader that filters on the node pair
  (``TelemetryParallelismRepository`` transitions aggregate) joins
  ``telemetry_fact_events`` and groups the whole window, and never chose it.

And the five continuous aggregates' live refresh policies ran every minute.
Their ``end_offset`` is 1 hour, so the newest bucket already trails ``now``
by 60 to 120 minutes; refreshing every 10 minutes adds at most 10 minutes to
that and does a tenth of the refresh work.

What.

1. ``telemetry_fact_events`` gets Timescale compression, segmented by
   ``session_id`` and ordered by ``occurred_at DESC, source_event_id``, with a
   policy that compresses chunks once they are older than
   :data:`COMPRESS_AFTER` (30 days, not 14: see "Late writes" below). The
   ALTER and the policy are metadata only; the background job compresses the
   chunks later, one chunk per transaction. A new policy's first run starts
   as soon as it commits (seen on 2.27.1), which would put the first ~10 GB
   pass at deploy time, so the policy runs on a fixed daily schedule at
   :data:`COMPRESS_HOUR_UTC` (04:00 UTC, inside the quiet 03:00 to 16:00 UTC
   window) and its first run is the next such time after the deploy.
2. The live (sub-hourly) refresh policy of each of the five ``agg_*_hourly``
   CAGGs moves to a 10 minute ``schedule_interval``. The daily historical
   policies are untouched.
3. The two indexes are dropped ``CONCURRENTLY`` in an autocommit block,
   bounded and non-fatal like 014: a drop that loses its lock wait is logged
   and the schema stays valid (the index is still there, which is harmless).

Late writes into compressed chunks (checked in code before choosing 30 days).

* **Inserts.** Facts are inserted once per newly accepted raw event
  (``EventRepository._insert_fact_events``, ``ON CONFLICT (source_event_id,
  occurred_at) DO NOTHING``), and the fact's ``occurred_at`` is the raw
  event's. A laptop's daemon walks its whole transcript history once on first
  run (docs/telemetry-ingest.md section 2) and catches up after being
  offline, so events months old do arrive and their facts land in old
  chunks. Timescale 2.11+ accepts inserts into compressed chunks and checks
  the unique constraint by decompressing only the batches that could
  conflict. Neither unique key (``pk (event_id, occurred_at)``,
  ``uq (source_event_id, occurred_at)``) contains the ``segmentby`` column,
  so only the ``occurred_at`` min/max of each batch narrows them: a history
  walk over a busy old window can decompress every overlapping session batch
  and exceed ``timescaledb.max_tuples_decompressed_per_dml_transaction``
  (default 100000). Measure that on the staging copy. If such a check fails,
  the error stays inside the ``telemetry_fact_insert`` SAVEPOINT: the raw
  events still land, ``telemetry.fact.insert_failed`` is logged, ``/health``'s
  ``derivation_gap_count`` shows the gap, and ``scripts/backfill_fact_events.py``
  closes it after the window is decompressed (the path below). No ingest
  batch fails because of compression.
* **Updates.** Repository attribution re-stamps a session's facts
  (``UPDATE telemetry_fact_events SET repo_name = … WHERE session_id = …``,
  :mod:`neura.telemetry.repo_attribution_write`) when a session gains a
  better repo, at ingest, in the hourly sweep and in the backfills. The
  filter is on the ``segmentby`` column, so only that session's batches are
  decompressed (they are recompressed by the next policy run). The ingest
  call sits in a SAVEPOINT too.
* **Deletes.** Only by cascade from ``telemetry_events`` /
  ``telemetry_sessions`` (admin purge), which is rare and operator-driven;
  no application path deletes those rows. The cascade filters on
  ``source_event_id``, not the ``segmentby`` column, so deleting one old
  session decompresses its whole chunk: on a 1.2M-row chunk it fails at the
  100000 decompression limit (even with the facts deleted by ``session_id``
  first), and with the limit at 0 it succeeds after about two minutes and
  leaves the chunk decompressed until the next policy run. Purge old
  sessions in a quiet window with
  ``SET LOCAL timescaledb.max_tuples_decompressed_per_dml_transaction = 0``.

All of that is safe at 14 days. 30 days keeps the common cases (a laptop
off for a two to four week holiday, a session resumed weeks later, the
sweep re-stamping recently active sessions) out of compressed chunks for
about 1 GB less saving. Lower :data:`COMPRESS_AFTER` later if wanted:
``SELECT remove_compression_policy('telemetry_fact_events');`` then
``add_compression_policy`` with the new interval.

Decompress path for operators. A script that rewrites old facts in bulk
(``scripts/rederive_token_usage.py``,
``scripts/restamp_task_notification_speaker.py``,
``scripts/backfill_telemetry_repo_attribution.py``) on compressed chunks
either works batch by batch or hits the per-transaction decompression limit.
Then, in a quiet window, decompress the window first and let the policy
recompress it::

    SELECT decompress_chunk(c, if_compressed => true)
    FROM show_chunks('telemetry_fact_events',
                     newer_than => '<from>', older_than => '<to>') c;
    -- run the script, then either wait for the policy or:
    SELECT compress_chunk(c, if_not_compressed => true)
    FROM show_chunks('telemetry_fact_events', older_than => INTERVAL '30 days') c;

Or ``SET timescaledb.max_tuples_decompressed_per_dml_transaction = 0`` in
that script's session. A future CHECK widening on this table (the 030
pattern) must be tried against a staging copy with compressed chunks first.

Rehearsed on 2026-11-12 against the production schema and Timescale catalog
(timescale/timescaledb:2.30.1-pg17 image, extension 2.27.1) with sampled and
synthetic fact rows: the ALTER is accepted with the STORED generated column
(``is_error``, 002) in place and ``is_error`` reads back unchanged from
compressed chunks; late inserts, ``ON CONFLICT`` replays and the per-session
re-stamp work on compressed chunks; the downgrade and a second upgrade round
trip cleanly. There is still no TimescaleDB in CI, so the tests pin the SQL
statically and the DB-backed test needs ``TELEMETRY_TEST_DATABASE_URL``.

Boot budget. The container gives the whole tree ``timeout 90``. The ALTER,
policy and ``alter_job`` calls are catalog changes under a 5 s lock wait;
each index drop gets 5 s of lock wait and 20 s of work.

Downgrade restores all three: the refresh policies go back to 1 minute, the
policy is removed, every compressed chunk is decompressed (needs free disk
about the size of the uncompressed data, and time; run it by hand, not at
boot), compression is turned off and both indexes are rebuilt
``CONCURRENTLY`` with no lock or statement timeout. It is rerunnable: the
compression half is skipped once compression is already off.
"""

from __future__ import annotations

import logging

from alembic import op

revision = "034_fact_compression"
down_revision = "033_efficiency_inputs"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

FACT_TABLE = "telemetry_fact_events"
COMPRESS_SEGMENTBY = "session_id"
COMPRESS_ORDERBY = "occurred_at DESC, source_event_id"
COMPRESS_AFTER = "30 days"
COMPRESS_SCHEDULE = "1 day"
#: Hour (UTC) of the policy's fixed daily run. The first run is the next one after the deploy.
COMPRESS_HOUR_UTC = 4

#: Frozen copy of 005's CAGG names (005 / 013 / 015 own them).
CAGG_NAMES = (
    "agg_sessions_hourly",
    "agg_tool_calls_hourly",
    "agg_skill_invocations_hourly",
    "agg_tokens_hourly",
    "agg_failures_hourly",
)
LIVE_INTERVAL_NEW = "10 minutes"
LIVE_INTERVAL_OLD = "1 minute"

#: ``(name, CREATE statement for the downgrade)``. The CREATEs are 001 and 006.
DROPPED_INDEXES = (
    (
        "ix_telemetry_events_session_seq",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_telemetry_events_session_seq "
        "ON telemetry_events (session_id, seq)",
    ),
    (
        "ix_telemetry_fact_transitions_node_pair_time",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_telemetry_fact_transitions_node_pair_time "
        "ON telemetry_fact_transitions (from_node, to_node, occurred_at DESC)",
    ),
)

_LOCK_TIMEOUT = "5s"
_DROP_STATEMENT_TIMEOUT = "20s"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _cagg_names_sql() -> str:
    return ", ".join(f"'{name}'" for name in CAGG_NAMES)


def live_policy_sql(*, from_interval: str, to_interval: str) -> str:
    """Re-time the live refresh job of each CAGG whose cadence is ``from_interval``.

    For a refresh policy ``timescaledb_information.jobs.hypertable_name``
    is the CAGG's view name, not its materialization hypertable (checked on
    Timescale 2.27.1 against the production catalog, where a join on the
    materialization hypertable matched no job). Matching the current cadence
    leaves the daily historical policies, and any job someone re-timed by
    hand, alone.
    """
    return (
        f"SELECT alter_job(j.job_id, schedule_interval => INTERVAL '{to_interval}') "
        "FROM timescaledb_information.jobs j "
        "JOIN timescaledb_information.continuous_aggregates c "
        "  ON c.view_schema = j.hypertable_schema "
        " AND c.view_name = j.hypertable_name "
        "WHERE j.proc_name = 'policy_refresh_continuous_aggregate' "
        f"  AND c.view_name IN ({_cagg_names_sql()}) "
        f"  AND j.schedule_interval = INTERVAL '{from_interval}'"
    )


UPGRADE_SQL = (
    f"ALTER TABLE {FACT_TABLE} SET ("
    "timescaledb.compress, "
    f"timescaledb.compress_segmentby = '{COMPRESS_SEGMENTBY}', "
    f"timescaledb.compress_orderby = '{COMPRESS_ORDERBY}')",
    f"SELECT add_compression_policy('{FACT_TABLE}', "
    f"compress_after => INTERVAL '{COMPRESS_AFTER}', if_not_exists => TRUE, "
    f"schedule_interval => INTERVAL '{COMPRESS_SCHEDULE}', "
    f"initial_start => date_trunc('day', now() - INTERVAL '{COMPRESS_HOUR_UTC} hours', 'UTC') "
    f"+ INTERVAL '1 day {COMPRESS_HOUR_UTC} hours')",
)

DOWNGRADE_SQL = (
    f"SELECT remove_compression_policy('{FACT_TABLE}', if_exists => TRUE)",
    f"SELECT decompress_chunk(c, if_compressed => TRUE) FROM show_chunks('{FACT_TABLE}') c",
    f"ALTER TABLE {FACT_TABLE} SET (timescaledb.compress = false)",
)

COMPRESSION_ENABLED_SQL = (
    "SELECT compression_enabled FROM timescaledb_information.hypertables "
    f"WHERE hypertable_schema = 'public' AND hypertable_name = '{FACT_TABLE}'"
)


def _retime_live_policies(*, from_interval: str, to_interval: str) -> int:
    """Re-time the live refresh jobs; returns how many jobs matched.

    Any count other than five is not an error (someone may have re-timed a
    job by hand, or a rerun already did), but it means the change did not do
    what it says, so it is logged loudly for the post-deploy check.
    """
    rows = (
        op.get_bind()
        .exec_driver_sql(live_policy_sql(from_interval=from_interval, to_interval=to_interval))
        .fetchall()
    )
    if len(rows) != len(CAGG_NAMES):
        log.warning(
            "telemetry migration 034: re-timed %d live CAGG refresh jobs from %s to %s, "
            "expected %d. Check timescaledb_information.jobs by hand.",
            len(rows),
            from_interval,
            to_interval,
            len(CAGG_NAMES),
        )
    return len(rows)


def _drop_index(name: str) -> None:
    """Bounded ``DROP INDEX CONCURRENTLY``. Never raises."""
    try:
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
    except Exception as exc:  # noqa: BLE001 - deliberately non-fatal
        log.warning(
            "telemetry migration 034: could not drop %s inside the boot budget (%s). "
            "The schema is valid with it in place; drop it out of band with "
            "DROP INDEX CONCURRENTLY IF EXISTS %s;",
            name,
            exc,
            name,
        )


def upgrade() -> None:
    if not _is_postgres():
        return
    op.execute(f"SET lock_timeout = '{_LOCK_TIMEOUT}'")
    for statement in UPGRADE_SQL:
        op.execute(statement)
    _retime_live_policies(from_interval=LIVE_INTERVAL_OLD, to_interval=LIVE_INTERVAL_NEW)
    op.execute("SET lock_timeout = DEFAULT")

    # CONCURRENTLY cannot run in a transaction: this commits the block above.
    with op.get_context().autocommit_block():
        op.execute(f"SET lock_timeout = '{_LOCK_TIMEOUT}'")
        op.execute(f"SET statement_timeout = '{_DROP_STATEMENT_TIMEOUT}'")
        try:
            for name, _create in DROPPED_INDEXES:
                _drop_index(name)
        finally:
            op.execute("SET lock_timeout = DEFAULT")
            op.execute("SET statement_timeout = DEFAULT")


def downgrade() -> None:
    if not _is_postgres():
        return
    _retime_live_policies(from_interval=LIVE_INTERVAL_NEW, to_interval=LIVE_INTERVAL_OLD)
    # Rerunnable after a partial downgrade: skip what is already undone.
    if op.get_bind().exec_driver_sql(COMPRESSION_ENABLED_SQL).scalar():
        for statement in DOWNGRADE_SQL:
            op.execute(statement)

    # A manual, operator-run step: no lock or statement timeout, so each
    # CONCURRENTLY build waits out older transactions instead of failing after
    # the compression half has already committed.
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = 0")
        op.execute("SET statement_timeout = 0")
        try:
            for name, create in DROPPED_INDEXES:
                # An interrupted CONCURRENTLY build leaves an INVALID index that
                # IF NOT EXISTS would skip: sweep it first (014's lesson).
                valid = (
                    op.get_bind()
                    .exec_driver_sql(
                        "SELECT i.indisvalid FROM pg_index i "
                        f"JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = '{name}'"
                    )
                    .scalar()
                )
                if valid is False:
                    op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
                op.execute(create)
        finally:
            op.execute("SET lock_timeout = DEFAULT")
            op.execute("SET statement_timeout = DEFAULT")
