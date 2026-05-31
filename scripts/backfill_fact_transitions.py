"""Backfill ``telemetry_fact_transitions`` from existing ``telemetry_fact_events``.

Walks every session in ``telemetry_fact_sessions`` (the canonical
"session ever had events" set), computes the per-session adjacent-
event edges via
:func:`neura.telemetry.transitions.compute_session_transitions`, and
replaces the row set atomically per session.

Idempotency:

* Per-session: DELETE every existing transition row for the session,
  then INSERT the fresh batch inside one asyncpg transaction. A mid-
  batch failure rolls back to the pre-call state.
* Cross-session: rerunning the entire script is a no-op once the
  transitions are stable, because the rebuilt set equals the prior
  set.

Usage:

    uv run python scripts/backfill_fact_transitions.py
    uv run python scripts/backfill_fact_transitions.py --batch-size 100
    uv run python scripts/backfill_fact_transitions.py --session-id <uuid>
    uv run python scripts/backfill_fact_transitions.py --since 2026-05-01

The DSN comes from ``TELEMETRY_DATABASE_URL`` (set in Infisical for
prod / staging). Run under ``infisical run --`` so the env is injected
correctly:

    infisical run -- uv run python scripts/backfill_fact_transitions.py

Halt points for safety (matches the operational notes in the task
brief):

* This script NEVER runs implicitly. The operator (or the
  orchestrator post-merge) explicitly invokes it.
* The script DELETEs existing transition rows per session before
  re-inserting. A partial run that crashes mid-session still leaves
  that session's transitions consistent (transaction rollback); a
  partial run across sessions leaves the un-processed sessions on
  their previous rebuild.

Batching notes (asyncpg 32767-param cap):

* Per-row INSERT (10 columns / row) — the cap is irrelevant because
  each row is its own ``execute`` call. No multi-VALUES amortisation
  here; the row count per session is bounded (typically 10-500), so
  the per-row round-trip cost is comparable to the batch construction
  cost.
* ``--batch-size`` controls how many SESSIONS are processed before a
  progress log line. Default 50; tune up for shorter runs.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from urllib.parse import urlparse

import asyncpg

from neura.telemetry.transitions import (
    compute_session_transitions,
    replace_session_transitions,
)

logger = logging.getLogger("backfill_fact_transitions")


# ---------------------------------------------------------------------------
# DSN handling — mirrors scripts/backfill_fact_events.py
# ---------------------------------------------------------------------------


def _normalise_dsn(dsn: str) -> str:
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
# Session enumeration
# ---------------------------------------------------------------------------


_SESSIONS_TO_REBUILD_SQL = """
SELECT s.id::text AS session_id
FROM telemetry_sessions s
WHERE ($1::timestamptz IS NULL OR s.last_event_at >= $1)
ORDER BY s.id
"""


async def _enumerate_sessions(
    conn: asyncpg.Connection,
    since: datetime | None,
    session_id_filter: str | None,
) -> list[str]:
    if session_id_filter:
        # Bypass the enumeration query when scoped to one session.
        return [session_id_filter]
    rows = await conn.fetch(_SESSIONS_TO_REBUILD_SQL, since)
    return [r["session_id"] for r in rows]


# ---------------------------------------------------------------------------
# Backfill loop
# ---------------------------------------------------------------------------


async def _backfill(
    conn: asyncpg.Connection,
    *,
    since: datetime | None,
    session_id_filter: str | None,
    batch_size: int,
) -> dict[str, int]:
    session_ids = await _enumerate_sessions(conn, since, session_id_filter)
    logger.info("backfill.sessions.loaded count=%d", len(session_ids))

    processed = 0
    transitions_written = 0
    skipped_empty = 0
    failed = 0
    started = time.monotonic()

    for sid in session_ids:
        try:
            transitions = await compute_session_transitions(conn, sid)
            if not transitions:
                # DELETE-then-empty-INSERT is still legal but wastes a
                # round-trip; skip when nothing to write.
                skipped_empty += 1
            else:
                async with conn.transaction():
                    await replace_session_transitions(conn, sid, transitions)
                transitions_written += len(transitions)
            processed += 1
        except Exception:
            failed += 1
            logger.warning(
                "backfill.session.failed session_id=%s",
                sid,
                exc_info=True,
            )

        if processed % batch_size == 0:
            elapsed = time.monotonic() - started
            rate = processed / elapsed if elapsed > 0 else 0.0
            logger.info(
                "progress processed=%d transitions=%d skipped_empty=%d failed=%d rate=%.1f sess/s",
                processed,
                transitions_written,
                skipped_empty,
                failed,
                rate,
            )

    return {
        "sessions": len(session_ids),
        "processed": processed,
        "transitions_written": transitions_written,
        "skipped_empty": skipped_empty,
        "failed": failed,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill telemetry_fact_transitions. Idempotent per session "
            "(DELETE-then-INSERT inside one transaction)."
        ),
    )
    parser.add_argument(
        "--since",
        type=_parse_datetime,
        default=None,
        help="Only rebuild sessions with last_event_at >= this ISO-8601 timestamp.",
    )
    parser.add_argument(
        "--session-id",
        default=None,
        help="Rebuild only one session (overrides --since).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="Sessions per progress-log batch (default 50).",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
    )
    return parser.parse_args(argv)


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

    since = args.since
    if since is not None and since.tzinfo is None:
        since = since.replace(tzinfo=UTC)

    logger.info(
        "connecting host=%s db=%s since=%s session_id=%s",
        parsed.hostname,
        parsed.path,
        since,
        args.session_id or "<all>",
    )
    conn = await asyncpg.connect(bare_dsn, ssl=ssl_arg)
    try:
        stats = await _backfill(
            conn,
            since=since,
            session_id_filter=args.session_id,
            batch_size=args.batch_size,
        )
    finally:
        await conn.close()

    logger.info(
        "done sessions=%d processed=%d transitions_written=%d skipped_empty=%d failed=%d",
        stats["sessions"],
        stats["processed"],
        stats["transitions_written"],
        stats["skipped_empty"],
        stats["failed"],
    )
    return 0 if stats["failed"] == 0 else 1


def main(argv: Sequence[str] | None = None) -> None:
    exit_code = asyncio.run(_amain(argv))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
