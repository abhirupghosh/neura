"""Re-stamp ``telemetry_fact_events.speaker`` on harness task notifications.

Why this exists
===============

Claude Code writes a background task's completion notice into the transcript
as a ``type: "user"`` line opening with ``<task-notification>`` (Codex:
``<subagent_notification``), with ``userType: "external"`` like a person.
Ingest stamped those user-message fact rows ``human`` (``injected`` when the
line was ``isMeta``, ``unknown`` when it had no ``userType``). Ingest now
stamps ``task_notification`` (telemetry migration 030 widened the CHECK);
this script corrects the rows written before that.

Do not run it in production unless a reader appears
===================================================

Nothing reads the fact-table speaker today: the events API, and so the
transcript, classifies from the payload on every read. Meanwhile every
``UPDATE`` on ``telemetry_fact_events`` logs a continuous-aggregate
invalidation for the updated row's time range (confirmed on Timescale 2.30.1,
although no CAGG reads ``speaker``), and notifications are spread over the
whole history, so the next refresh of every ``agg_*_hourly`` CAGG recomputes
all of it. Run it only once something reads the stamp, in a quiet window,
accepting that one-time full refresh. See docs/telemetry-analytics.md section
9.10.

No drift by construction
========================

Each candidate is re-classified by the function ingest calls,
:func:`neura.telemetry.chat_network.classify_speaker`, with the same
``kind`` argument :func:`neura.telemetry.derivation.event.derive` passes. A row
is re-stamped only when that function now answers ``task_notification``; there
is no SQL copy of the rule. A cheap SQL substring test on the raw payload only
decides which payloads are worth fetching: every line the classifier can call a
task notification contains ``task-notification`` or ``<subagent_notification``
in its JSON text.

What it touches
===============

Fact rows with ``event_type = 'user_message'`` and ``speaker`` in
:data:`CANDIDATE_SPEAKERS`. Nothing else: rows with a NULL speaker (written
before telemetry migration 010) are classified from the payload on every read
and stay NULL, and session-level columns need nothing. ``first_speaker`` is
never written for a notification and a stored notification subject is hidden
at read time; ``telemetry_fact_sessions.user_turn_count`` counts user-message
rows whatever their speaker, so the stamp does not feed it.

Bounded
=======

The hypertable is walked in time windows (``--window-days``, default 7, the
chunk interval), so the planner can exclude every other chunk, and inside a
window in keyset pages of ``--batch-size`` rows ordered by ``(occurred_at,
event_id)``. Each page is one short transaction: read keys, fetch the few
payloads the substring test keeps, classify in Python, then one ``UPDATE`` by
primary key. Every statement runs under ``lock_timeout`` / ``statement_timeout``.
Interrupt and re-run freely: a re-stamped row is no longer a candidate.

Safety
======

* ``--dry-run`` is the default. Nothing is written without ``--apply``.
* Optimistic: the ``UPDATE`` matches only a row still holding the speaker this
  run read. A row that ingest re-derived in between is left alone and counted
  as ``lost``.
* Reversible: telemetry migration 030's downgrade clears every
  ``task_notification`` stamp back to NULL; the payload is never touched.

Usage::

    infisical run -- uv run python scripts/restamp_task_notification_speaker.py
    infisical run -- uv run python scripts/restamp_task_notification_speaker.py --apply
    infisical run -- uv run python scripts/restamp_task_notification_speaker.py \\
        --since 2026-09-01 --until 2026-10-01 --apply

``TELEMETRY_DATABASE_URL`` is required, with telemetry migration 030 applied.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

import asyncpg

from neura.telemetry.chat_network import classify_speaker, session_kind_from_payload

logger = logging.getLogger("restamp_task_notification_speaker")

NEW_SPEAKER = "task_notification"
#: What ingest stamped a notification before: ``human`` (``userType`` external),
#: ``injected`` (``isMeta``, e.g. a subagent's notice) or ``unknown`` (no
#: ``userType``: Codex).
CANDIDATE_SPEAKERS = ("human", "injected", "unknown")
DEFAULT_BATCH_SIZE = 2000
DEFAULT_WINDOW_DAYS = 7
_LOCK_TIMEOUT = "5s"
_STATEMENT_TIMEOUT = "60s"
_NIL_UUID = "00000000-0000-0000-0000-000000000000"

#: Telemetry migration 030 applied: the speaker CHECK admits the new value.
_PREFLIGHT_SQL = f"""
    SELECT position('{NEW_SPEAKER}' IN pg_get_constraintdef(oid)) > 0
    FROM pg_constraint
    WHERE conname = 'ck_telemetry_fact_events_speaker'
      AND conrelid = 'telemetry_fact_events'::regclass
"""

_BOUNDS_SQL = """
    SELECT min(occurred_at) AS lo, max(occurred_at) AS hi
    FROM telemetry_fact_events
    WHERE event_type = 'user_message'
"""

_PAGE_SQL = """
    SELECT event_id::text AS event_id, occurred_at, speaker,
           source_event_id::text AS source_event_id
    FROM telemetry_fact_events
    WHERE event_type = 'user_message'
      AND speaker = ANY($1::text[])
      AND occurred_at >= $2 AND occurred_at < $3
      AND (occurred_at, event_id) > ($4::timestamptz, $5::uuid)
    ORDER BY occurred_at, event_id
    LIMIT $6
"""

#: A superset of what :func:`classify_speaker` can call a task notification:
#: ``origin.kind`` and Claude's tag both contain ``task-notification``; Codex's
#: envelope is ``<subagent_notification``. Fetching only these keeps the page's
#: payload traffic to the rows that matter.
_PAYLOADS_SQL = """
    SELECT id::text AS id, payload
    FROM telemetry_events
    WHERE id = ANY($1::uuid[])
      AND (strpos(payload::text, 'task-notification') > 0
           OR strpos(payload::text, '<subagent_notification') > 0)
"""

_UPDATE_SQL = f"""
    UPDATE telemetry_fact_events f
    SET speaker = '{NEW_SPEAKER}'
    FROM unnest($1::uuid[], $2::timestamptz[], $3::text[]) AS u(event_id, occurred_at, previous)
    WHERE f.event_id = u.event_id
      AND f.occurred_at = u.occurred_at
      AND f.speaker = u.previous
      AND f.occurred_at >= $4 AND f.occurred_at < $5
"""


@dataclass
class Stats:
    windows: int = 0
    scanned: int = 0
    fetched: int = 0
    matched: Counter[str] = field(default_factory=Counter)
    updated: int = 0
    lost: int = 0

    def line(self) -> str:
        matched = ", ".join(f"{k}={v}" for k, v in sorted(self.matched.items())) or "none"
        return (
            f"windows={self.windows} scanned={self.scanned} fetched={self.fetched} "
            f"matched=[{matched}] updated={self.updated} lost={self.lost}"
        )


def is_restamp(payload: Any) -> bool:
    """True when ingest would now stamp this payload ``task_notification``.

    Called with the same ``kind`` :func:`neura.telemetry.derivation.event.derive`
    passes, so the answer is ingest's.
    """
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return False
    if not isinstance(payload, dict):
        return False
    return classify_speaker(payload, kind=session_kind_from_payload(payload)) == NEW_SPEAKER


def _connect_args(env: str) -> tuple[str, bool | str | None]:
    """DSN + ssl mode (same rules as ``scripts/backfill_session_text.py``)."""
    dsn = os.environ.get(env, "").strip()
    if not dsn:
        raise SystemExit(f"{env} is not set. Run under `infisical run --`.")
    dsn = dsn.replace("postgresql+asyncpg://", "postgresql://", 1)
    parsed = urlparse(dsn)
    query = parsed.query
    ssl: bool | str | None
    if "sslmode=disable" in query or "ssl=disable" in query:
        ssl = False
    elif "require" in query or parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        ssl = "require"
    else:
        ssl = None
    return parsed._replace(query="").geturl(), ssl


def _day(value: str) -> datetime:
    return datetime.combine(date.fromisoformat(value), datetime.min.time(), tzinfo=UTC)


_EPILOG = (
    "Do not run --apply in production unless something reads "
    "telemetry_fact_events.speaker (nothing does today: the events API classifies "
    "from the payload). Every UPDATE invalidates the continuous aggregates over its "
    "time range, so the next refresh recomputes the whole history. If you run it, "
    "use a quiet window and accept that one-time full refresh. "
    "See docs/telemetry-analytics.md section 9.10."
)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0], epilog=_EPILOG)
    p.add_argument(
        "--apply",
        action="store_true",
        help="Write. Without it this is a dry run. Not for production unless a reader of "
        "the fact speaker exists: every UPDATE invalidates the CAGGs over its time range.",
    )
    p.add_argument("--since", type=_day, default=None, help="First day (inclusive), UTC.")
    p.add_argument("--until", type=_day, default=None, help="Last day (exclusive), UTC.")
    p.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    p.add_argument("--window-days", type=int, default=DEFAULT_WINDOW_DAYS)
    args = p.parse_args(argv)
    if args.batch_size < 1:
        p.error("--batch-size must be at least 1")
    if args.window_days < 1:
        p.error("--window-days must be at least 1")
    if args.since and args.until and args.since >= args.until:
        p.error("--since must be before --until")
    return args


async def _page(
    conn: asyncpg.Connection,
    *,
    lo: datetime,
    hi: datetime,
    cursor: tuple[datetime, str],
    batch_size: int,
    apply: bool,
    stats: Stats,
) -> tuple[datetime, str] | None:
    """One keyset page inside ``[lo, hi)``; the next cursor, or None when done."""
    async with conn.transaction():
        rows = await conn.fetch(
            _PAGE_SQL, list(CANDIDATE_SPEAKERS), lo, hi, cursor[0], cursor[1], batch_size
        )
        if not rows:
            return None
        stats.scanned += len(rows)
        by_source = {r["source_event_id"]: r for r in rows}
        payloads = await conn.fetch(_PAYLOADS_SQL, list(by_source))
        stats.fetched += len(payloads)
        hits = [by_source[p["id"]] for p in payloads if is_restamp(p["payload"])]
        for row in hits:
            stats.matched[row["speaker"]] += 1
        if hits and apply:
            status = await conn.execute(
                _UPDATE_SQL,
                [r["event_id"] for r in hits],
                [r["occurred_at"] for r in hits],
                [r["speaker"] for r in hits],
                lo,
                hi,
            )
            updated = int(status.split()[-1])
            stats.updated += updated
            stats.lost += len(hits) - updated
    last = rows[-1]
    if len(rows) < batch_size:
        return None
    return (last["occurred_at"], last["event_id"])


async def run(
    conn: asyncpg.Connection,
    *,
    since: datetime | None,
    until: datetime | None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    window_days: int = DEFAULT_WINDOW_DAYS,
    apply: bool = False,
) -> Stats:
    await conn.execute(f"SET lock_timeout = '{_LOCK_TIMEOUT}'")
    await conn.execute(f"SET statement_timeout = '{_STATEMENT_TIMEOUT}'")
    if not await conn.fetchval(_PREFLIGHT_SQL):
        raise SystemExit(
            "ck_telemetry_fact_events_speaker does not admit 'task_notification'. Apply "
            "telemetry migration 030 first (alembic -c alembic_telemetry.ini upgrade head)."
        )
    stats = Stats()
    bounds = await conn.fetchrow(_BOUNDS_SQL)
    if bounds is None or bounds["lo"] is None:
        return stats
    start = max(since, bounds["lo"]) if since else bounds["lo"]
    # The newest row is inclusive in the data and exclusive in the walk.
    data_stop = bounds["hi"] + timedelta(microseconds=1)
    stop = min(until, data_stop) if until else data_stop
    window = timedelta(days=window_days)
    lo = start
    while lo < stop:
        hi = min(lo + window, stop)
        stats.windows += 1
        cursor: tuple[datetime, str] | None = (lo, _NIL_UUID)
        while cursor is not None:
            cursor = await _page(
                conn,
                lo=lo,
                hi=hi,
                cursor=cursor,
                batch_size=batch_size,
                apply=apply,
                stats=stats,
            )
        logger.info("window %s .. %s done: %s", lo.isoformat(), hi.isoformat(), stats.line())
        lo = hi
    return stats


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    dsn, ssl = _connect_args("TELEMETRY_DATABASE_URL")
    conn = await asyncpg.connect(dsn, ssl=ssl, command_timeout=600)
    started = time.monotonic()
    try:
        stats = await run(
            conn,
            since=args.since,
            until=args.until,
            batch_size=args.batch_size,
            window_days=args.window_days,
            apply=args.apply,
        )
    finally:
        await conn.close()
    mode = "apply" if args.apply else "dry-run (pass --apply to write)"
    logger.info("done %s in %.0fs: %s", mode, time.monotonic() - started, stats.line())
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
