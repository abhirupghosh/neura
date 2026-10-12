"""Backfill ``telemetry_fact_sessions`` from existing telemetry data (NEURA-648).

Walks ``telemetry_sessions`` and, for each row, runs:

1. A single aggregate query against ``telemetry_fact_events`` to
   compute the shape rollup (16 counters + 4 token totals +
   dominant_model + max(occurred_at)). Authoritative — no per-batch
   under-counting on ``distinct_*`` columns the live path
   acknowledges. ``COUNT(DISTINCT)`` over the session's full event
   history is the truth.
2. A LAG-window query over the session's ``fact_events`` to detect
   the ≥3 consecutive identical-tool or shell-error streak that
   trips the stuck-loop flag. The SQL is bounded to one session at
   a time so the worst case is "scan one session's fact rows" — no
   global table scan.
3. An UPSERT into ``telemetry_fact_sessions`` with ``ON CONFLICT
   (session_id) DO UPDATE`` that writes the absolute aggregate (not a
   delta). Re-running is idempotent: every column gets the same value
   on every pass given the same source data.

Usage:

    uv run python scripts/backfill_fact_sessions.py
    uv run python scripts/backfill_fact_sessions.py --chunk-size 200
    uv run python scripts/backfill_fact_sessions.py --since 2026-05-01
    uv run python scripts/backfill_fact_sessions.py --until 2026-05-20

DSN comes from ``TELEMETRY_DATABASE_URL`` (Infisical). Run under
``infisical run --``:

    infisical run -- uv run python scripts/backfill_fact_sessions.py

Operationally bounded: chunk size defaults to 100 sessions; progress
logs every 500 sessions. Safe to ``Ctrl-C`` and re-run.

ADR-0023 Decision 4 locks this as the canonical "recompute the rollup"
path. After a SessionShapeService logic change, run the script across
the affected window to refresh the rollup; the live path picks up the
new logic for new batches automatically.

Halt points (matches scripts/backfill_fact_events.py):

* NEVER runs implicitly. The operator (or the orchestrator post-merge)
  explicitly invokes it.
* DOES write absolute aggregates (UPSERT with column = EXCLUDED.column)
  — unlike the live path which deltas. This means a stale row from a
  prior backfill is *replaced* by the current truth.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

import asyncpg

from neura.telemetry.timestamps import (
    EPOCH_PLACEHOLDER,
    PLACEHOLDER_FLOOR_SQL,
    real_time_or_none,
)

logger = logging.getLogger("backfill_fact_sessions")


# ---------------------------------------------------------------------------
# DSN handling (shared shape with backfill_fact_events.py)
# ---------------------------------------------------------------------------


def _normalise_dsn(dsn: str) -> str:
    """Strip ``+asyncpg`` driver suffix so asyncpg accepts the DSN."""
    return dsn.replace("postgresql+asyncpg://", "postgresql://", 1)


def _resolve_dsn() -> str:
    dsn = os.environ.get("TELEMETRY_DATABASE_URL", "").strip()
    if not dsn:
        raise SystemExit(
            "TELEMETRY_DATABASE_URL is not set. Run under `infisical run --` "
            "to inject the prod / staging DSN."
        )
    return _normalise_dsn(dsn)


# ---------------------------------------------------------------------------
# SQL — session selection
# ---------------------------------------------------------------------------


_SELECT_SESSIONS_SQL = """
    SELECT
        s.id              AS session_id,
        s.user_id         AS user_id,
        s.tool            AS provider,
        s.repo_name       AS repo_name,
        s.branch          AS branch,
        s.started_at      AS started_at,
        s.last_event_at   AS last_event_at
    FROM telemetry_sessions s
    WHERE ($1::timestamptz IS NULL OR s.started_at >= $1::timestamptz)
      AND ($2::timestamptz IS NULL OR s.started_at <  $2::timestamptz)
      AND ($3::text IS NULL OR s.id::text >  $3::text)
    ORDER BY s.started_at ASC NULLS FIRST, s.id ASC
    LIMIT $4::int
"""


# ---------------------------------------------------------------------------
# SQL — per-session shape aggregate
# ---------------------------------------------------------------------------
#
# One round-trip per session. Reads only the session's fact_events rows
# (indexed by the ``ix_telemetry_fact_events_session_time`` index from
# migration 002). Returns one row with every counter + token total + a
# dominant_model picked by token weight.
#
# Counter semantics mirror SessionShapeService.compute_shape_increment:
#
# * user_turn_count excludes user_message rows where error_type =
#   'tool_error' (those are tool_result roll-ups, not real user turns).
# * hook_block_count only counts hook_event rows where hook_outcome =
#   'hook_blocking_error'.
# * distinct_tools_used / distinct_skills_used / files_touched_count use
#   COUNT(DISTINCT) — authoritative, unlike the per-batch path which
#   under-counts when a value crosses batch boundaries.
#
_AGGREGATE_SHAPE_SQL = """
    WITH base AS (
        SELECT *
        FROM telemetry_fact_events
        WHERE session_id = $1
    ),
    model_weights AS (
        SELECT
            COALESCE(gen_ai_response_model, gen_ai_request_model) AS model,
            SUM(
                COALESCE(input_tokens, 0)
                + COALESCE(output_tokens, 0)
                + 1
            ) AS weight
        FROM base
        WHERE COALESCE(gen_ai_response_model, gen_ai_request_model) IS NOT NULL
        GROUP BY 1
    ),
    dominant AS (
        SELECT model
        FROM model_weights
        ORDER BY weight DESC, model ASC
        LIMIT 1
    )
    SELECT
        COUNT(*)::int                                          AS total_events,
        COUNT(*) FILTER (WHERE event_type = 'user_message')::int
                                                                AS user_msgs,
        COUNT(*) FILTER (
            WHERE event_type = 'user_message'
              AND (error_type IS NULL OR error_type <> 'tool_error')
        )::int                                                 AS user_turn_count,
        COUNT(*) FILTER (WHERE event_type = 'assistant_message')::int
                                                                AS asst_msgs,
        COUNT(*) FILTER (WHERE event_type = 'tool_call')::int   AS tool_calls,
        COUNT(*) FILTER (WHERE event_type = 'tool_result')::int AS tool_results,
        COUNT(DISTINCT file_path) FILTER (WHERE file_path IS NOT NULL)::int
                                                                AS files_touched_count,
        0::int                                                  AS lines_edited_total,
        COUNT(DISTINCT tool_name_canonical) FILTER (
            WHERE tool_name_canonical IS NOT NULL
        )::int                                                 AS distinct_tools_used,
        COUNT(DISTINCT skill_name) FILTER (WHERE skill_name IS NOT NULL)::int
                                                                AS distinct_skills_used,
        COUNT(*) FILTER (WHERE event_type = 'subagent_spawn')::int
                                                                AS subagent_count,
        COUNT(*) FILTER (WHERE hook_outcome = 'hook_blocking_error')::int
                                                                AS hook_block_count,
        COUNT(*) FILTER (WHERE event_type = 'tool_denial')::int
                                                                AS tool_denial_count,
        COUNT(*) FILTER (WHERE event_type = 'interruption')::int
                                                                AS interruption_count,
        COUNT(*) FILTER (WHERE event_type = 'plan_update')::int
                                                                AS plan_update_count,
        COUNT(*) FILTER (WHERE slash_command IS NOT NULL)::int  AS slash_commands_count,
        COALESCE(SUM(input_tokens), 0)::bigint                  AS total_input_tokens,
        COALESCE(SUM(output_tokens), 0)::bigint                 AS total_output_tokens,
        COALESCE(SUM(cache_read_tokens), 0)::bigint             AS total_cache_read_tokens,
        COALESCE(SUM(cache_create_tokens), 0)::bigint           AS total_cache_create_tokens,
        (SELECT model FROM dominant)                            AS dominant_model,
        -- The earliest *real* time: the daemon's epoch-0 placeholder
        -- (neura.telemetry.timestamps) is never a start.
        MIN(occurred_at) FILTER (
            WHERE occurred_at > {floor}
        )                                                       AS min_occurred_at,
        MAX(occurred_at)                                        AS max_occurred_at
    FROM base
""".replace("{floor}", PLACEHOLDER_FLOOR_SQL)


# ---------------------------------------------------------------------------
# SQL — stuck-loop detection (per session)
# ---------------------------------------------------------------------------
#
# Uses LAG over the session's fact_events ordered by occurred_at + event_id.
# Two rules (ADR-0023 Decision 5):
#
# 1. Identical tool repeat — three consecutive rows with same
#    (tool_name_canonical, tool_call_input_hash); both must be non-null.
# 2. Bash error loop — three consecutive rows where
#    tool_name_canonical = 'shell' AND error_type IS NOT NULL.
#
# The trick: rather than literally checking "third row == second == first",
# we mark each row with a streak boundary marker (key change ⇒ new
# streak), then SUM(1) OVER the streak partition and surface the first
# row whose streak length hits the threshold. The earliest tripping
# canonical wins — matches the live path's "whichever rule trips first"
# semantics.
#
_STUCK_LOOP_SQL = """
    WITH ordered AS (
        SELECT
            occurred_at,
            event_id,
            tool_name_canonical,
            tool_call_input_hash,
            error_type
        FROM telemetry_fact_events
        WHERE session_id = $1
        ORDER BY occurred_at ASC, event_id ASC
    ),
    -- Rule 1: identical tool repeat. Reset the streak whenever the
    -- (canonical, hash) key changes, OR when either field is NULL
    -- (matches stuck_loop_check's "skip None rows" semantics).
    rule1_marked AS (
        SELECT
            occurred_at,
            event_id,
            tool_name_canonical,
            tool_call_input_hash,
            error_type,
            CASE
                WHEN tool_name_canonical IS NULL
                  OR tool_call_input_hash IS NULL
                THEN 1
                WHEN tool_name_canonical IS DISTINCT FROM
                     LAG(tool_name_canonical) OVER w
                  OR tool_call_input_hash IS DISTINCT FROM
                     LAG(tool_call_input_hash) OVER w
                THEN 1
                ELSE 0
            END AS rule1_break
        FROM ordered
        WINDOW w AS (ORDER BY occurred_at ASC, event_id ASC)
    ),
    rule1_grouped AS (
        SELECT
            *,
            SUM(rule1_break) OVER (ORDER BY occurred_at ASC, event_id ASC)
                AS rule1_group
        FROM rule1_marked
    ),
    rule1_streaks AS (
        SELECT
            tool_name_canonical,
            tool_call_input_hash,
            MIN(occurred_at) AS streak_start,
            COUNT(*)         AS streak_len
        FROM rule1_grouped
        WHERE tool_name_canonical IS NOT NULL
          AND tool_call_input_hash IS NOT NULL
        GROUP BY rule1_group, tool_name_canonical, tool_call_input_hash
    ),
    rule1_hit AS (
        SELECT tool_name_canonical, streak_start
        FROM rule1_streaks
        WHERE streak_len >= 3
        ORDER BY streak_start ASC
        LIMIT 1
    ),
    -- Rule 2: bash error loop. Mark every non-(shell+error) row as a
    -- break, then count run lengths.
    rule2_marked AS (
        SELECT
            occurred_at,
            event_id,
            tool_name_canonical,
            error_type,
            CASE
                WHEN tool_name_canonical = 'shell' AND error_type IS NOT NULL
                THEN 0
                ELSE 1
            END AS rule2_break
        FROM ordered
    ),
    rule2_grouped AS (
        SELECT
            *,
            SUM(rule2_break) OVER (ORDER BY occurred_at ASC, event_id ASC)
                AS rule2_group
        FROM rule2_marked
    ),
    rule2_streaks AS (
        SELECT
            MIN(occurred_at) AS streak_start,
            COUNT(*)         AS streak_len
        FROM rule2_grouped
        WHERE tool_name_canonical = 'shell' AND error_type IS NOT NULL
        GROUP BY rule2_group
    ),
    rule2_hit AS (
        SELECT 'shell'::text AS tool_name_canonical, streak_start
        FROM rule2_streaks
        WHERE streak_len >= 3
        ORDER BY streak_start ASC
        LIMIT 1
    ),
    earliest AS (
        SELECT * FROM rule1_hit
        UNION ALL
        SELECT * FROM rule2_hit
    )
    SELECT tool_name_canonical
    FROM earliest
    ORDER BY streak_start ASC
    LIMIT 1
"""


# ---------------------------------------------------------------------------
# SQL — UPSERT (writes absolute aggregate, not delta)
# ---------------------------------------------------------------------------
#
# Unlike the live path (which deltas via `col = col + EXCLUDED.col`),
# the backfill writes the absolute aggregate it just computed. Every
# UPSERT sets every column to the canonical truth. Idempotent on
# re-runs given the same source data. stuck_loop_detected is sticky-
# OR with the existing flag so a pass that doesn't observe the loop
# (e.g. partial window) doesn't reset a previously-detected one.
#
_UPSERT_FACT_SESSION_SQL = """
    INSERT INTO telemetry_fact_sessions (
        session_id, user_id, repo_name, branch, provider,
        started_at, ended_at, duration_sec,
        total_events, user_msgs, user_turn_count, asst_msgs,
        tool_calls, tool_results, files_touched_count,
        lines_edited_total, distinct_tools_used, distinct_skills_used,
        subagent_count, hook_block_count, tool_denial_count,
        interruption_count, plan_update_count, slash_commands_count,
        total_input_tokens, total_output_tokens,
        total_cache_read_tokens, total_cache_create_tokens,
        dominant_model,
        stuck_loop_detected, stuck_loop_tool,
        updated_at
    ) VALUES (
        $1, $2, $3, $4, $5,
        $6, $7,
        CASE
            WHEN $7::timestamptz IS NOT NULL AND $6::timestamptz > {floor}
            THEN GREATEST(
                0,
                EXTRACT(EPOCH FROM ($7::timestamptz - $6::timestamptz))::int
            )
            ELSE NULL
        END,
        $8, $9, $10, $11,
        $12, $13, $14,
        $15, $16, $17,
        $18, $19, $20,
        $21, $22, $23,
        $24, $25, $26, $27,
        $28,
        $29, $30,
        CURRENT_TIMESTAMP
    )
    ON CONFLICT (session_id) DO UPDATE SET
        user_id        = EXCLUDED.user_id,
        repo_name      = EXCLUDED.repo_name,
        branch         = EXCLUDED.branch,
        provider       = EXCLUDED.provider,
        started_at     = EXCLUDED.started_at,
        ended_at       = EXCLUDED.ended_at,
        duration_sec   = EXCLUDED.duration_sec,
        total_events   = EXCLUDED.total_events,
        user_msgs      = EXCLUDED.user_msgs,
        user_turn_count = EXCLUDED.user_turn_count,
        asst_msgs      = EXCLUDED.asst_msgs,
        tool_calls     = EXCLUDED.tool_calls,
        tool_results   = EXCLUDED.tool_results,
        files_touched_count    = EXCLUDED.files_touched_count,
        lines_edited_total     = EXCLUDED.lines_edited_total,
        distinct_tools_used    = EXCLUDED.distinct_tools_used,
        distinct_skills_used   = EXCLUDED.distinct_skills_used,
        subagent_count         = EXCLUDED.subagent_count,
        hook_block_count       = EXCLUDED.hook_block_count,
        tool_denial_count      = EXCLUDED.tool_denial_count,
        interruption_count     = EXCLUDED.interruption_count,
        plan_update_count      = EXCLUDED.plan_update_count,
        slash_commands_count   = EXCLUDED.slash_commands_count,
        total_input_tokens     = EXCLUDED.total_input_tokens,
        total_output_tokens    = EXCLUDED.total_output_tokens,
        total_cache_read_tokens   = EXCLUDED.total_cache_read_tokens,
        total_cache_create_tokens = EXCLUDED.total_cache_create_tokens,
        dominant_model         = COALESCE(
            EXCLUDED.dominant_model,
            telemetry_fact_sessions.dominant_model
        ),
        stuck_loop_detected = (
            telemetry_fact_sessions.stuck_loop_detected
            OR EXCLUDED.stuck_loop_detected
        ),
        stuck_loop_tool = COALESCE(
            telemetry_fact_sessions.stuck_loop_tool,
            EXCLUDED.stuck_loop_tool
        ),
        updated_at = CURRENT_TIMESTAMP
""".replace("{floor}", PLACEHOLDER_FLOOR_SQL)


# ---------------------------------------------------------------------------
# Per-session backfill
# ---------------------------------------------------------------------------


def _effective_start(
    session_started_at: datetime | None, min_real_fact_at: datetime | None
) -> datetime:
    """The rollup's ``started_at``: never the daemon's epoch-0 placeholder.

    The session row's start when it is real, else the earliest real fact
    time (the aggregate already leaves placeholders out), else the
    placeholder itself: the column is NOT NULL, live ingest replaces it with
    the first real start, and the UPSERT measures no duration from it.
    """
    return (
        real_time_or_none(session_started_at)
        or real_time_or_none(min_real_fact_at)
        or EPOCH_PLACEHOLDER
    )


async def _backfill_session(
    conn: asyncpg.Connection,
    session_row: dict[str, Any],
) -> dict[str, int]:
    """Backfill one session. Returns ``{aggregated, stuck_detected}``."""
    session_id = session_row["session_id"]

    # 1. Aggregate shape — one query.
    agg_row = await conn.fetchrow(_AGGREGATE_SHAPE_SQL, session_id)
    if agg_row is None or agg_row["total_events"] == 0:
        # No fact rows for this session yet (Phase 2 backfill hasn't
        # run, or the session is empty). Skip; nothing to write.
        return {"aggregated": 0, "stuck_detected": 0}

    # 2. Stuck-loop check — per-session SQL.
    stuck_row = await conn.fetchrow(_STUCK_LOOP_SQL, session_id)
    stuck_tool: str | None = stuck_row["tool_name_canonical"] if stuck_row else None
    stuck_detected = stuck_tool is not None

    # 3. Determine effective started_at / ended_at (see _effective_start).
    started_at = _effective_start(session_row.get("started_at"), agg_row["min_occurred_at"])
    ended_at = agg_row["max_occurred_at"]

    # 4. UPSERT.
    await conn.execute(
        _UPSERT_FACT_SESSION_SQL,
        session_id,
        session_row["user_id"],
        session_row.get("repo_name"),
        session_row.get("branch"),
        session_row["provider"],
        started_at,
        ended_at,
        agg_row["total_events"],
        agg_row["user_msgs"],
        agg_row["user_turn_count"],
        agg_row["asst_msgs"],
        agg_row["tool_calls"],
        agg_row["tool_results"],
        agg_row["files_touched_count"],
        agg_row["lines_edited_total"],
        agg_row["distinct_tools_used"],
        agg_row["distinct_skills_used"],
        agg_row["subagent_count"],
        agg_row["hook_block_count"],
        agg_row["tool_denial_count"],
        agg_row["interruption_count"],
        agg_row["plan_update_count"],
        agg_row["slash_commands_count"],
        agg_row["total_input_tokens"],
        agg_row["total_output_tokens"],
        agg_row["total_cache_read_tokens"],
        agg_row["total_cache_create_tokens"],
        agg_row["dominant_model"],
        stuck_detected,
        stuck_tool,
    )

    return {
        "aggregated": 1,
        "stuck_detected": 1 if stuck_detected else 0,
    }


# ---------------------------------------------------------------------------
# Chunked walk
# ---------------------------------------------------------------------------


async def _backfill(
    conn: asyncpg.Connection,
    *,
    since: datetime | None,
    until: datetime | None,
    chunk_size: int,
    progress_every: int,
) -> dict[str, int]:
    """Walk telemetry_sessions in chunks and backfill each row.

    Returns a stats dict: ``{scanned, aggregated, skipped, stuck, failed}``.
    """
    cursor_id: str | None = None
    total_scanned = 0
    total_aggregated = 0
    total_skipped = 0
    total_stuck = 0
    total_failed = 0
    started = time.monotonic()
    last_progress_at = 0

    while True:
        rows = await conn.fetch(
            _SELECT_SESSIONS_SQL,
            since,
            until,
            cursor_id,
            chunk_size,
        )
        if not rows:
            break

        for row in rows:
            total_scanned += 1
            try:
                result = await _backfill_session(conn, dict(row))
            except Exception:
                total_failed += 1
                logger.warning(
                    "backfill_session_failed session_id=%s",
                    row["session_id"],
                    exc_info=True,
                )
                continue
            total_aggregated += result["aggregated"]
            if result["aggregated"] == 0:
                total_skipped += 1
            total_stuck += result["stuck_detected"]

            if total_scanned - last_progress_at >= progress_every:
                elapsed = time.monotonic() - started
                rate = total_scanned / elapsed if elapsed > 0 else 0
                logger.info(
                    "progress scanned=%d aggregated=%d skipped=%d stuck=%d failed=%d rate=%.1f/s",
                    total_scanned,
                    total_aggregated,
                    total_skipped,
                    total_stuck,
                    total_failed,
                    rate,
                )
                last_progress_at = total_scanned

        # Advance the keyset cursor on the session UUID. Since the
        # ORDER BY also uses started_at, sessions sharing a started_at
        # are tie-broken on id — strict-greater on id is enough.
        cursor_id = str(rows[-1]["session_id"])
        if len(rows) < chunk_size:
            break

    return {
        "scanned": total_scanned,
        "aggregated": total_aggregated,
        "skipped": total_skipped,
        "stuck": total_stuck,
        "failed": total_failed,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill telemetry_fact_sessions from telemetry_sessions + "
            "telemetry_fact_events. Idempotent — re-runs write the same "
            "absolute aggregate."
        ),
    )
    parser.add_argument(
        "--since",
        type=_parse_datetime,
        default=None,
        help="Lower bound (inclusive) on session.started_at, ISO-8601.",
    )
    parser.add_argument(
        "--until",
        type=_parse_datetime,
        default=None,
        help="Upper bound (exclusive) on session.started_at, ISO-8601.",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=100,
        help="Sessions per round-trip (default: 100).",
    )
    parser.add_argument(
        "--progress-every",
        type=int,
        default=500,
        help="Log a progress line every N sessions scanned.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
    )
    return parser.parse_args(argv)


def _parse_datetime(value: str) -> datetime:
    """Parse an ISO-8601 string (with or without TZ) into a datetime."""
    return datetime.fromisoformat(value)


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    dsn = _resolve_dsn()
    parsed = urlparse(dsn)
    bare_dsn = parsed._replace(query="").geturl()
    ssl_arg: bool | str | None
    if "sslmode=disable" in parsed.query or "ssl=disable" in parsed.query:
        ssl_arg = False
    elif (
        "sslmode=require" in parsed.query
        or "ssl=require" in parsed.query
        or (parsed.hostname not in ("localhost", "127.0.0.1", "::1"))
    ):
        ssl_arg = "require"
    else:
        ssl_arg = None

    logger.info("connecting host=%s db=%s", parsed.hostname, parsed.path)
    conn = await asyncpg.connect(bare_dsn, ssl=ssl_arg)
    try:
        stats = await _backfill(
            conn,
            since=args.since,
            until=args.until,
            chunk_size=args.chunk_size,
            progress_every=args.progress_every,
        )
    finally:
        await conn.close()

    logger.info(
        "done scanned=%d aggregated=%d skipped=%d stuck=%d failed=%d",
        stats["scanned"],
        stats["aggregated"],
        stats["skipped"],
        stats["stuck"],
        stats["failed"],
    )
    return 0 if stats["failed"] == 0 else 1


def main(argv: Sequence[str] | None = None) -> None:
    exit_code = asyncio.run(_amain(argv))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
