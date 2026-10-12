"""Repair session starts stored as the daemon's epoch-0 placeholder.

Until ingest learned to leave the placeholder out
(:mod:`neura.telemetry.timestamps`), a session whose first upload chunk held
only untimestamped lines got ``telemetry_sessions.started_at =
1970-01-01T00:00:00Z``, and the upsert's ``LEAST`` kept it there for good.
Its ``telemetry_fact_sessions`` row copied that start on insert, so its
``duration_sec`` came out at ~56 years.

Before any write, :func:`capture_preimage` copies every row this repair can
touch into two side tables (``<prefix>_sessions``: ``id, started_at``;
``<prefix>_fact_sessions``: ``session_id, started_at, duration_sec``), first
capture wins, so a re-run never overwrites the original values. The prefix
is stable across runs (:func:`resolve_preimage_prefix`: the earliest
existing pre-image unless one is named), so a resume on a later day adds to
the first capture instead of starting a new one from post-repair values.
The pre-image is also the record of what was repaired:
:func:`repaired_range` reads the repaired start range back from it. Then two
passes, both idempotent and resumable, each in short keyset batches:

1. :func:`repair_session_starts` sets every placeholder ``started_at`` to the
   session's earliest real event time, or ``NULL`` when it has none (an
   unknown start, which the API reports as ``null``). Each batch reads the
   earliest real times in one short read-only transaction, then writes them
   in a second one, so ``telemetry_sessions`` row locks (which live ingest
   takes ``FOR UPDATE``) are held only for the UPDATE itself.
2. :func:`repair_fact_session_starts` copies the repaired start onto each
   rollup row still holding the placeholder and recomputes ``duration_sec``
   from it (``NULL`` when the session still has no real start). A rollup row
   already settled (placeholder kept, no duration, session still without a
   real start) is left alone, so a re-run reports 0 updated.

Every batch runs under ``lock_timeout`` / ``statement_timeout``; a batch that
hits either is retried at half the size (down to 1) from the same cursor. Any
other database or connection error raises :class:`RepairInterruptedError`, which
carries the pass and the last committed cursor to resume from
(``scripts/repair_session_start_times.py --pass <pass> --start-after <id>``).

Pass 1 must run first; :func:`repair` runs both in order. Live ingest heals
the same rows on a session's next batch (the rollup row too, since the
dedup-only path learned to), so this only matters for sessions with no new
activity. Run it with ``scripts/repair_session_start_times.py``.

:func:`refresh_parallelism` then recomputes the parallelism rollup over the
repaired start days and only afterwards drops the ``1970-01-01`` rows, so a
refresh that stops part way leaves every row recomputable by a re-run.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

import asyncpg

from neura.telemetry.timestamps import PLACEHOLDER_FLOOR_SQL

logger = logging.getLogger(__name__)

#: Below every real uuid, so the first batch starts at the beginning.
FIRST_ID = "00000000-0000-0000-0000-000000000000"

#: Per transaction: never wait long on a row lock live ingest holds, never run long.
LOCK_TIMEOUT = "5s"
STATEMENT_TIMEOUT = "60s"
#: The pre-image copies scan both tables once; they take no row locks.
PREIMAGE_STATEMENT_TIMEOUT = "600s"

DEFAULT_SESSION_BATCH = 100
DEFAULT_FACT_BATCH = 500

#: At batch size 1, how many timeouts in a row before giving up.
_MAX_TIMEOUTS_AT_ONE = 3

PassName = Literal["sessions", "facts"]

#: A rollup row this repair can still change: a placeholder start with a
#: duration measured from it, or a session that now has a real start.
#: (``f`` / ``s``: the rollup row and its session; never NULL, so ``NOT``
#: of it is the settled rows.)
_FACT_ACTIONABLE = (
    f"f.started_at <= {PLACEHOLDER_FLOOR_SQL} "
    f"AND (f.duration_sec IS NOT NULL OR COALESCE(s.started_at > {PLACEHOLDER_FLOOR_SQL}, FALSE))"
)

COUNT_SQL = f"""
SELECT
  (SELECT count(*) FROM telemetry_sessions
     WHERE started_at <= {PLACEHOLDER_FLOOR_SQL})::int AS sessions,
  (SELECT count(*) FROM telemetry_fact_sessions f
     LEFT JOIN telemetry_sessions s ON s.id = f.session_id
     WHERE {_FACT_ACTIONABLE})::int AS fact_sessions,
  (SELECT count(*) FROM telemetry_fact_sessions f
     LEFT JOIN telemetry_sessions s ON s.id = f.session_id
     WHERE f.started_at <= {PLACEHOLDER_FLOOR_SQL}
       AND NOT ({_FACT_ACTIONABLE}))::int AS fact_sessions_settled
"""

#: Pass 1, read half: the next batch of placeholder sessions and the earliest
#: real event time of each (``ix_telemetry_events_session_seq``, one
#: session's rows at a time). No row locks.
SESSIONS_READ_SQL = f"""
SELECT b.id::text AS id, (
  SELECT min(e.occurred_at) FROM telemetry_events e
  WHERE e.session_id = b.id AND e.occurred_at > {PLACEHOLDER_FLOOR_SQL}
) AS real_start
FROM (
  SELECT s.id FROM telemetry_sessions s
  WHERE s.started_at <= {PLACEHOLDER_FLOOR_SQL} AND s.id > $1::uuid
  ORDER BY s.id
  LIMIT $2
) b
ORDER BY b.id
"""

#: Pass 1, write half. The placeholder test is repeated so a row ingest
#: healed since the read is left alone.
SESSIONS_WRITE_SQL = f"""
WITH fixed AS (
  SELECT * FROM unnest($1::uuid[], $2::timestamptz[]) AS f(id, real_start)
),
upd AS (
  UPDATE telemetry_sessions s SET started_at = f.real_start
  FROM fixed f
  WHERE s.id = f.id AND s.started_at <= {PLACEHOLDER_FLOOR_SQL}
  RETURNING s.started_at
)
SELECT count(*)::int AS updated, count(started_at)::int AS real_starts,
       min(started_at) AS min_start, max(started_at) AS max_start
FROM upd
"""

#: One batch of pass 2 (no event reads, so one statement). The rollup's
#: ``started_at`` is NOT NULL, so a session that still has no real start
#: keeps the placeholder there and loses its (meaningless) duration; once
#: that is done the row is settled and skipped.
FACT_SESSIONS_BATCH_SQL = f"""
WITH batch AS (
  SELECT f.session_id FROM telemetry_fact_sessions f
  WHERE f.started_at <= {PLACEHOLDER_FLOOR_SQL} AND f.session_id > $1::uuid
  ORDER BY f.session_id
  LIMIT $2
),
upd AS (
  UPDATE telemetry_fact_sessions f SET
    started_at = CASE WHEN s.started_at > {PLACEHOLDER_FLOOR_SQL}
                      THEN s.started_at ELSE f.started_at END,
    duration_sec = CASE WHEN s.started_at > {PLACEHOLDER_FLOOR_SQL}
                         AND f.ended_at > {PLACEHOLDER_FLOOR_SQL}
                        THEN GREATEST(0, EXTRACT(EPOCH FROM (f.ended_at - s.started_at))::int)
                   END,
    updated_at = CURRENT_TIMESTAMP
  FROM batch b
  LEFT JOIN telemetry_sessions s ON s.id = b.session_id
  WHERE f.session_id = b.session_id AND {_FACT_ACTIONABLE}
  RETURNING f.session_id, f.started_at
)
SELECT
  (SELECT max(session_id::text) FROM batch) AS last_id,
  (SELECT count(*) FROM batch)::int AS scanned,
  (SELECT count(*) FROM upd)::int AS updated,
  (SELECT count(*) FROM upd WHERE started_at > {PLACEHOLDER_FLOOR_SQL})::int AS real_starts,
  (SELECT min(started_at) FROM upd WHERE started_at > {PLACEHOLDER_FLOOR_SQL}) AS min_start,
  (SELECT max(started_at) FROM upd WHERE started_at > {PLACEHOLDER_FLOOR_SQL}) AS max_start
"""


PREIMAGE_BASE = "telemetry_start_repair_preimage"

#: A table name Postgres keeps as written (lower case, no quoting needed),
#: short enough that ``<prefix>_fact_sessions`` fits in 63 bytes.
_PREFIX_RE = re.compile(r"[a-z_][a-z0-9_]{0,49}")

#: The default-named pre-images in the current schema, earliest day first.
_DATED_PREIMAGES_SQL = f"""
SELECT substring(c.relname FROM '^({PREIMAGE_BASE}_[0-9]{{8}})_sessions$') AS prefix
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r' AND n.nspname = current_schema()
  AND c.relname ~ '^{PREIMAGE_BASE}_[0-9]{{8}}_sessions$'
ORDER BY 1
"""


def preimage_prefix(on: date) -> str:
    """``telemetry_start_repair_preimage_<yyyymmdd>``: a new pre-image's prefix."""
    return f"{PREIMAGE_BASE}_{on:%Y%m%d}"


def check_prefix(prefix: str) -> str:
    """``prefix`` if it is a safe table-name prefix, else :class:`ValueError`."""
    if not _PREFIX_RE.fullmatch(prefix):  # trusted, but it is an identifier
        raise ValueError(f"bad pre-image table prefix {prefix!r}")
    return prefix


async def resolve_preimage_prefix(conn: Any, explicit: str | None, today: date) -> tuple[str, bool]:
    """``(prefix, exists)``: where this run's pre-image goes.

    ``explicit`` (``--preimage-prefix``) wins. Otherwise the earliest
    existing default-named pre-image, so a run resumed on a later day adds
    the rows it has not captured yet to the first capture instead of opening
    a new table that would only hold post-repair values; failing that, a
    new one dated ``today``.
    """
    if explicit is not None:
        prefix = check_prefix(explicit)
        return prefix, await _preimage_exists(conn, prefix)
    rows = await conn.fetch(_DATED_PREIMAGES_SQL)
    if rows:
        return str(rows[0]["prefix"]), True
    return preimage_prefix(today), False


async def _preimage_exists(conn: Any, prefix: str) -> bool:
    check_prefix(prefix)
    return bool(
        await conn.fetchval(
            "SELECT to_regclass($1) IS NOT NULL AND to_regclass($2) IS NOT NULL",
            f"{prefix}_sessions",
            f"{prefix}_fact_sessions",
        )
    )


async def repaired_range(conn: Any, prefix: str) -> tuple[datetime, datetime] | None:
    """Earliest and latest real start now held by a row the pre-image captured.

    Every repaired row is in the pre-image (it is captured before any
    write), so this is the repaired range across every run, including one
    that stopped: the days the parallelism rollup must be recomputed for.
    ``None`` when there is no such pre-image or none of its rows has a real
    start yet.
    """
    if not await _preimage_exists(conn, prefix):
        return None
    row = await conn.fetchrow(
        f"""
SELECT min(at) AS lo, max(at) AS hi FROM (
  SELECT s.started_at AS at FROM {prefix}_sessions p
  JOIN telemetry_sessions s ON s.id = p.id
  WHERE s.started_at > {PLACEHOLDER_FLOOR_SQL}
  UNION ALL
  SELECT f.started_at FROM {prefix}_fact_sessions p
  JOIN telemetry_fact_sessions f ON f.session_id = p.session_id
  WHERE f.started_at > {PLACEHOLDER_FLOOR_SQL}
) r
"""
    )
    if row is None or row["lo"] is None:
        return None
    return row["lo"], row["hi"]


def _preimage_sql(prefix: str) -> list[str]:
    check_prefix(prefix)
    return [
        f"CREATE TABLE IF NOT EXISTS {prefix}_sessions ("
        "id uuid PRIMARY KEY, started_at timestamptz, "
        "captured_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP)",
        f"INSERT INTO {prefix}_sessions (id, started_at) "
        "SELECT id, started_at FROM telemetry_sessions "
        f"WHERE started_at <= {PLACEHOLDER_FLOOR_SQL} "
        "ON CONFLICT (id) DO NOTHING",
        f"CREATE TABLE IF NOT EXISTS {prefix}_fact_sessions ("
        "session_id uuid PRIMARY KEY, started_at timestamptz NOT NULL, duration_sec integer, "
        "captured_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP)",
        f"INSERT INTO {prefix}_fact_sessions (session_id, started_at, duration_sec) "
        "SELECT session_id, started_at, duration_sec FROM telemetry_fact_sessions "
        f"WHERE started_at <= {PLACEHOLDER_FLOOR_SQL} "
        "ON CONFLICT (session_id) DO NOTHING",
    ]


@dataclass
class Preimage:
    """Where the pre-image went and how many rows this run added to it."""

    prefix: str
    sessions_added: int
    fact_sessions_added: int


@dataclass
class PassResult:
    """What one pass did: rows looked at, rows written, rows given a real start."""

    scanned: int = 0
    updated: int = 0
    real_starts: int = 0
    batches: int = 0
    #: Range of the real starts written (``None`` when none were).
    min_start: datetime | None = None
    max_start: datetime | None = None
    #: The last id this pass committed (its resume point).
    cursor: str = FIRST_ID
    #: Batch size the pass ended at (smaller than asked after timeouts).
    batch_size: int = 0

    def _add(self, row: Any) -> None:
        self.batches += 1
        self.updated += int(row["updated"])
        self.real_starts += int(row["real_starts"])
        for at in (row["min_start"], row["max_start"]):
            if at is None:
                continue
            self.min_start = at if self.min_start is None else min(self.min_start, at)
            self.max_start = at if self.max_start is None else max(self.max_start, at)


@dataclass
class RepairResult:
    sessions: PassResult = field(default_factory=PassResult)
    fact_sessions: PassResult = field(default_factory=PassResult)

    @property
    def real_start_range(self) -> tuple[datetime, datetime] | None:
        """Earliest and latest real start either pass wrote, if any."""
        lows = [p.min_start for p in (self.sessions, self.fact_sessions) if p.min_start]
        highs = [p.max_start for p in (self.sessions, self.fact_sessions) if p.max_start]
        return (min(lows), max(highs)) if lows and highs else None


class RepairInterruptedError(Exception):
    """A pass stopped on an error; resume it with ``start_after=cursor``."""

    def __init__(
        self, pass_name: PassName, cursor: str, partial: PassResult, cause: BaseException
    ) -> None:
        super().__init__(
            f"{pass_name} pass stopped after {cursor}: {type(cause).__name__}: {cause}"
        )
        self.pass_name = pass_name
        self.cursor = cursor
        self.partial = partial
        self.cause = cause


#: Errors a smaller batch can get past.
_TIMEOUTS = (asyncpg.exceptions.QueryCanceledError, asyncpg.exceptions.LockNotAvailableError)
#: Errors that end the pass; a re-run resumes it.
_FATAL = (asyncpg.PostgresError, asyncpg.InterfaceError, OSError)


async def count_placeholder_starts(conn: Any) -> dict[str, int]:
    """How many session and rollup rows still need repair (and settled rollups)."""
    row = await conn.fetchrow(COUNT_SQL)
    return {
        "sessions": int(row["sessions"]),
        "fact_sessions": int(row["fact_sessions"]),
        "fact_sessions_settled": int(row["fact_sessions_settled"]),
    }


async def capture_preimage(conn: Any, prefix: str) -> Preimage:
    """Copy every row the repair can touch into ``<prefix>_*``; first capture wins."""
    added: list[int] = []
    async with conn.transaction():
        await conn.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
        await conn.execute(f"SET LOCAL statement_timeout = '{PREIMAGE_STATEMENT_TIMEOUT}'")
        for sql in _preimage_sql(prefix):
            status = await conn.execute(sql)
            if sql.startswith("INSERT"):
                added.append(int(str(status).rsplit(" ", 1)[-1]))
    return Preimage(prefix=prefix, sessions_added=added[0], fact_sessions_added=added[1])


async def _in_tx(conn: Any, sql: str, *args: Any, fetch: str = "fetchrow") -> Any:
    async with conn.transaction():
        await conn.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
        await conn.execute(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'")
        return await getattr(conn, fetch)(sql, *args)


async def _sessions_batch(conn: Any, cursor: str, size: int) -> dict[str, Any] | None:
    """One pass-1 batch: read, then write in its own short transaction."""
    rows = await _in_tx(conn, SESSIONS_READ_SQL, cursor, size, fetch="fetch")
    if not rows:
        return None
    ids = [r["id"] for r in rows]
    starts = [r["real_start"] for r in rows]
    written = await _in_tx(conn, SESSIONS_WRITE_SQL, ids, starts)
    return {**dict(written), "last_id": ids[-1], "scanned": len(rows)}


async def _facts_batch(conn: Any, cursor: str, size: int) -> dict[str, Any] | None:
    row = await _in_tx(conn, FACT_SESSIONS_BATCH_SQL, cursor, size)
    if row is None or row["last_id"] is None:
        return None
    return dict(row)


async def _run_pass(
    conn: Any, pass_name: PassName, batch_size: int, start_after: str | None
) -> PassResult:
    run_batch = _sessions_batch if pass_name == "sessions" else _facts_batch
    result = PassResult(cursor=start_after or FIRST_ID, batch_size=batch_size)
    timeouts_at_one = 0
    while True:
        try:
            row = await run_batch(conn, result.cursor, result.batch_size)
        except _TIMEOUTS as exc:
            if result.batch_size > 1:
                result.batch_size = max(1, result.batch_size // 2)
                logger.warning(
                    "repair.%s.timeout cursor=%s retrying batch_size=%d (%s)",
                    pass_name,
                    result.cursor,
                    result.batch_size,
                    type(exc).__name__,
                )
                continue
            timeouts_at_one += 1
            if timeouts_at_one >= _MAX_TIMEOUTS_AT_ONE:
                raise RepairInterruptedError(pass_name, result.cursor, result, exc) from exc
            logger.warning(
                "repair.%s.timeout cursor=%s batch_size=1 attempt=%d (%s)",
                pass_name,
                result.cursor,
                timeouts_at_one,
                type(exc).__name__,
            )
            continue
        except _FATAL as exc:
            raise RepairInterruptedError(pass_name, result.cursor, result, exc) from exc
        timeouts_at_one = 0
        if row is None:
            return result
        result.scanned += int(row["scanned"])
        result._add(row)
        result.cursor = str(row["last_id"])
        logger.info(
            "repair.%s.batch cursor=%s scanned=%d updated=%d batch_size=%d",
            pass_name,
            result.cursor,
            int(row["scanned"]),
            int(row["updated"]),
            result.batch_size,
        )
        if int(row["scanned"]) < result.batch_size:
            return result


async def repair_session_starts(
    conn: Any, *, batch_size: int = DEFAULT_SESSION_BATCH, start_after: str | None = None
) -> PassResult:
    """Pass 1: placeholder ``telemetry_sessions.started_at`` → earliest real event time."""
    return await _run_pass(conn, "sessions", batch_size, start_after)


async def repair_fact_session_starts(
    conn: Any, *, batch_size: int = DEFAULT_FACT_BATCH, start_after: str | None = None
) -> PassResult:
    """Pass 2: placeholder rollup starts → the session's start, duration recomputed."""
    return await _run_pass(conn, "facts", batch_size, start_after)


async def repair(
    conn: Any,
    *,
    session_batch_size: int = DEFAULT_SESSION_BATCH,
    fact_batch_size: int = DEFAULT_FACT_BATCH,
    passes: tuple[PassName, ...] = ("sessions", "facts"),
    start_after: str | None = None,
) -> RepairResult:
    """The passes in order (sessions first: the rollup pass copies their start).

    ``start_after`` resumes the *first* pass in ``passes``; a later pass
    always starts from the beginning.
    """
    result = RepairResult()
    for i, name in enumerate(passes):
        resume = start_after if i == 0 else None
        if name == "sessions":
            result.sessions = await repair_session_starts(
                conn, batch_size=session_batch_size, start_after=resume
            )
        else:
            result.fact_sessions = await repair_fact_session_starts(
                conn, batch_size=fact_batch_size, start_after=resume
            )
    return result


#: The parallelism rollup keys a session on its start day, so a session
#: stored at the placeholder was counted on 1970-01-01.
DELETE_PLACEHOLDER_PARALLELISM_SQL = "DELETE FROM telemetry_fact_parallelism WHERE day = $1::date"
PLACEHOLDER_DAY = date(1970, 1, 1)


def parallelism_window(since: date, until: date) -> tuple[datetime, datetime]:
    """``[since 00:00 UTC, until + 1 day 00:00 UTC)``: both days inclusive."""
    lo = datetime.combine(since, datetime.min.time(), tzinfo=UTC)
    hi = datetime.combine(until, datetime.min.time(), tzinfo=UTC) + timedelta(days=1)
    return lo, hi


def backfill_parallelism_command(since: date, until: date) -> str:
    """The equivalent manual backfill (its ``--until`` is exclusive)."""
    return (
        "scripts/backfill_fact_parallelism.py "
        f"--since {since.isoformat()} --until {(until + timedelta(days=1)).isoformat()}"
    )


async def refresh_parallelism(conn: Any, since: date, until: date) -> dict[str, int]:
    """Recompute every ``(user_id, day)`` from ``since`` to ``until`` (both
    inclusive), then drop the ``1970-01-01`` parallelism rows.

    The same per-``(user_id, day)`` computation as
    :func:`backfill_parallelism_command`. The placeholder day goes last: a
    refresh that stops part way leaves it in place with the repaired range
    still readable from the pre-image (:func:`repaired_range`), so a re-run
    recomputes the days (an idempotent upsert each) and then drops it.
    """
    from neura.telemetry.parallelism import (
        compute_user_parallelism,
        list_user_day_pairs,
        upsert_parallelism,
    )

    lo, hi = parallelism_window(since, until)
    upserted = 0
    for user_id, day in await list_user_day_pairs(conn, lo, hi):
        await upsert_parallelism(conn, await compute_user_parallelism(conn, user_id, day))
        upserted += 1
    status = await conn.execute(DELETE_PLACEHOLDER_PARALLELISM_SQL, PLACEHOLDER_DAY)
    deleted = int(str(status).rsplit(" ", 1)[-1])
    return {"deleted": deleted, "upserted": upserted}
