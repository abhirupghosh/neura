"""Per-user-per-day session-overlap rollup (NEURA-651, ADR-0023 Decision 6).

One :func:`compute_user_parallelism` call per ``(user_id, day)`` produces
a :class:`ParallelismRow` carrying:

* ``peak_concurrent_sessions`` — sweep-line maximum count of overlapping
  sessions at any instant on the day.
* ``total_overlap_minutes`` — sum of pairwise overlap durations across
  all session pairs on the day. A 3-way overlap of length L counts as
  3 pair-overlaps of L (the chosen-3 of the 3 overlapping sessions),
  not L. This is the "agent-multitasking minutes" signal the dashboard
  surfaces.
* ``longest_overlap_minutes`` — the longest single pairwise overlap.
  Tells the UI "the deepest the user got into running N agents at
  once" rather than the total.
* ``sessions_with_overlap`` — count of sessions on the day that overlap
  at least one sibling.
* ``sessions_total`` — total sessions on the day (denominator for
  ``sessions_with_overlap`` and the "% sessions parallel" UI metric).

Contract:

* **Async + DB-bound.** Uses ``asyncpg.Connection`` directly because
  the rollup is a single round-trip-per-user-day. The cron driver
  (``src/neura/queue/worker.py``) acquires a connection from the pool
  and iterates ``(user_id, day)`` pairs sequentially.
* **Pure SQL.** Three CTEs do the heavy lifting; the function is a
  thin wrapper that binds the parameters and parses the result row.
* **Session window.** A session's "window" is
  ``[started_at, COALESCE(last_event_at, started_at)]`` — when
  ``last_event_at`` is null (a session with a single event, or one
  the daemon hasn't reported activity for yet), the window collapses
  to a zero-length point so overlap math is well-defined.
* **Date semantics.** A session is "on the day" if its
  ``started_at::date = $day``. We do NOT clip sessions that span
  midnight to the day boundary — a session that starts at 23:59 and
  runs to 02:00 the next day contributes its full window to the
  start-day's rollup. The "is this overlap really happening today"
  question is downstream; the rollup measures "how often did the user
  spawn overlapping sessions on day D".

Algorithm:

1. ``ranges`` CTE: pull every session that started on ``day``, build
   each ``[started_at, COALESCE(last_event_at, started_at)]`` window.
2. ``events`` CTE: emit a (timestamp, +1) row for every session start
   and a (timestamp, -1) row for every session end. ORDER BY
   ``timestamp ASC`` then ``delta ASC`` (so a same-instant end fires
   before a same-instant start — sessions that touch but don't
   overlap don't bump the count).
3. ``running`` CTE: window function ``SUM(delta) OVER (ORDER BY …)``
   gives the running concurrent count after each event.
4. Peak = ``MAX(running)``.
5. Pairwise overlap totals come from a separate CTE that self-JOINs
   ``ranges`` on ``s1.id < s2.id`` and computes
   ``GREATEST(0, LEAST(s1.end, s2.end) - GREATEST(s1.start, s2.start))``
   in seconds, then SUMs and MAXes across pairs and projects
   ``sessions_with_overlap`` via ``count(distinct s1.id) + s2.id`` on
   the rows where the overlap is positive.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import asyncpg


# Pairwise overlap is computed in seconds at the SQL layer (cleanest
# arithmetic on a tstzrange diff) and converted to minutes here. The
# ``//`` keeps the result an integer so we don't end up storing a float
# in an INTEGER column.
def _seconds_to_minutes(seconds: int | float | None) -> int:
    if seconds is None:
        return 0
    return int(seconds) // 60


@dataclass(frozen=True)
class ParallelismRow:
    """One row of ``telemetry_fact_parallelism``.

    Returned by :func:`compute_user_parallelism`; consumed by the cron
    driver's UPSERT.
    """

    user_id: str
    day: date
    peak_concurrent_sessions: int
    total_overlap_minutes: int
    longest_overlap_minutes: int
    sessions_with_overlap: int
    sessions_total: int


# ---------------------------------------------------------------------------
# SQL
# ---------------------------------------------------------------------------


# Sweep-line peak + pairwise overlap totals in one query. We could
# split into two round-trips but the CTEs all key off the same per-day
# session set, so one query keeps the planner's index pick stable.
_PARALLELISM_SQL = """
WITH ranges AS (
    SELECT
        id,
        started_at                                       AS s,
        COALESCE(last_event_at, started_at)              AS e
    FROM telemetry_sessions
    WHERE user_id = $1
      AND started_at::date = $2
),
sessions_total AS (
    SELECT COUNT(*)::int AS n FROM ranges
),
-- Sweep-line: +1 at every session start, -1 at every session end.
-- ORDER BY (ts ASC, delta ASC) so an end that touches a start fires
-- first (sessions that touch at a single instant don't double up).
events AS (
    SELECT s AS ts,  1 AS delta FROM ranges
    UNION ALL
    SELECT e AS ts, -1 AS delta FROM ranges
),
running AS (
    SELECT SUM(delta) OVER (ORDER BY ts ASC, delta ASC ROWS UNBOUNDED PRECEDING) AS depth
    FROM events
),
peak AS (
    SELECT COALESCE(MAX(depth), 0)::int AS peak FROM running
),
-- Pairwise overlap CTE. self-JOIN on s1.id < s2.id so each pair is
-- counted once. ``GREATEST(0, LEAST(e) - GREATEST(s))`` clamps to zero
-- for non-overlapping pairs.
pairwise AS (
    SELECT
        s1.id AS s1_id,
        s2.id AS s2_id,
        GREATEST(
            0,
            EXTRACT(
                EPOCH FROM
                LEAST(s1.e, s2.e) - GREATEST(s1.s, s2.s)
            )
        )::bigint AS overlap_sec
    FROM ranges s1
    JOIN ranges s2 ON s1.id < s2.id
),
pair_totals AS (
    SELECT
        COALESCE(SUM(overlap_sec), 0)::bigint AS total_overlap_sec,
        COALESCE(MAX(overlap_sec), 0)::bigint AS longest_overlap_sec
    FROM pairwise
    WHERE overlap_sec > 0
),
-- Sessions that overlap at least one sibling: union the two halves of
-- every positive-overlap pair, then count the distinct set.
overlapping_sessions AS (
    SELECT s1_id AS sid FROM pairwise WHERE overlap_sec > 0
    UNION
    SELECT s2_id AS sid FROM pairwise WHERE overlap_sec > 0
),
overlap_count AS (
    SELECT COUNT(*)::int AS n FROM overlapping_sessions
)
SELECT
    peak.peak                            AS peak_concurrent_sessions,
    pair_totals.total_overlap_sec        AS total_overlap_sec,
    pair_totals.longest_overlap_sec      AS longest_overlap_sec,
    overlap_count.n                      AS sessions_with_overlap,
    sessions_total.n                     AS sessions_total
FROM peak, pair_totals, overlap_count, sessions_total
"""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def compute_user_parallelism(
    conn: asyncpg.Connection,
    user_id: str,
    day: date,
) -> ParallelismRow:
    """Compute the per-user-per-day overlap rollup.

    Returns a :class:`ParallelismRow` even when the user has zero
    sessions on ``day`` — the row carries all-zero counters in that
    case so the UPSERT path can stamp a "no activity" record without a
    special branch.
    """
    row = await conn.fetchrow(_PARALLELISM_SQL, user_id, day)
    if row is None:
        # Defensive: the SQL projects from CROSS-product of single-row
        # CTEs so it always returns one row, but keep the fallback so
        # a future refactor that adds an outer filter doesn't crash
        # the caller.
        return _empty_row(user_id, day)
    return ParallelismRow(
        user_id=user_id,
        day=day,
        peak_concurrent_sessions=int(row["peak_concurrent_sessions"] or 0),
        total_overlap_minutes=_seconds_to_minutes(row["total_overlap_sec"]),
        longest_overlap_minutes=_seconds_to_minutes(row["longest_overlap_sec"]),
        sessions_with_overlap=int(row["sessions_with_overlap"] or 0),
        sessions_total=int(row["sessions_total"] or 0),
    )


def _empty_row(user_id: str, day: date) -> ParallelismRow:
    return ParallelismRow(
        user_id=user_id,
        day=day,
        peak_concurrent_sessions=0,
        total_overlap_minutes=0,
        longest_overlap_minutes=0,
        sessions_with_overlap=0,
        sessions_total=0,
    )


# ---------------------------------------------------------------------------
# UPSERT (used by cron + backfill)
# ---------------------------------------------------------------------------


UPSERT_SQL = """
INSERT INTO telemetry_fact_parallelism (
    user_id,
    day,
    peak_concurrent_sessions,
    total_overlap_minutes,
    longest_overlap_minutes,
    sessions_with_overlap,
    sessions_total,
    computed_at
) VALUES ($1, $2, $3, $4, $5, $6, $7, CURRENT_TIMESTAMP)
ON CONFLICT (user_id, day) DO UPDATE SET
    peak_concurrent_sessions = EXCLUDED.peak_concurrent_sessions,
    total_overlap_minutes    = EXCLUDED.total_overlap_minutes,
    longest_overlap_minutes  = EXCLUDED.longest_overlap_minutes,
    sessions_with_overlap    = EXCLUDED.sessions_with_overlap,
    sessions_total           = EXCLUDED.sessions_total,
    computed_at              = CURRENT_TIMESTAMP
"""


async def upsert_parallelism(conn: asyncpg.Connection, row: ParallelismRow) -> None:
    """UPSERT one parallelism row into ``telemetry_fact_parallelism``.

    Idempotent — re-running for the same ``(user_id, day)`` replaces
    every counter and stamps a fresh ``computed_at``.
    """
    await conn.execute(
        UPSERT_SQL,
        row.user_id,
        row.day,
        row.peak_concurrent_sessions,
        row.total_overlap_minutes,
        row.longest_overlap_minutes,
        row.sessions_with_overlap,
        row.sessions_total,
    )


# ---------------------------------------------------------------------------
# Driver helper — list (user_id, day) pairs to recompute
# ---------------------------------------------------------------------------


_DISTINCT_USER_DAY_SQL = """
SELECT DISTINCT user_id, started_at::date AS day
FROM telemetry_sessions
WHERE started_at >= $1 AND started_at < $2
ORDER BY day, user_id
"""


async def list_user_day_pairs(
    conn: asyncpg.Connection,
    since: Any,
    until: Any,
) -> list[tuple[str, date]]:
    """Return every distinct ``(user_id, day)`` pair with sessions in [since, until)."""
    rows = await conn.fetch(_DISTINCT_USER_DAY_SQL, since, until)
    return [(r["user_id"], r["day"]) for r in rows]
