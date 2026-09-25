"""Backfill the productivity dashboard fact tables (project 032).

Re-derives ``telemetry_fact_productivity_sessions`` / ``telemetry_fact_prompts`` /
``telemetry_fact_agent_questions`` for every session (keyset batches), then
rebuilds ``telemetry_productivity_hourly`` for every user touched. Idempotent:
rows are replaced per session and per hour range. An unfiltered run that is
interrupted resumes from its saved cursor on the next run (``--restart``
discards it).

Usage:

    infisical run -- uv run python scripts/backfill_productivity.py
    infisical run -- uv run python scripts/backfill_productivity.py --since 2026-06-01
    infisical run -- uv run python scripts/backfill_productivity.py --user-id <id> --user-id <id>
    infisical run -- uv run python scripts/backfill_productivity.py --incremental
    infisical run -- uv run python scripts/backfill_productivity.py --forked-only

The DSN comes from ``TELEMETRY_DATABASE_URL``. Migration 018 must be applied
(``uv run alembic -c alembic_telemetry.ini upgrade head``). The same work is
available without a shell via ``POST /api/productivity/refresh?full=true``
(admin only), which enqueues it on the worker.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime
from urllib.parse import urlparse

import asyncpg

from neura.telemetry.productivity_derivation import (
    DEFAULT_BATCH_SIZE,
    BatchResult,
    run_backfill,
    run_incremental,
    run_rederive_forks,
)

logger = logging.getLogger("backfill_productivity")


def _connect_args() -> tuple[str, bool | str | None]:
    dsn = os.environ.get("TELEMETRY_DATABASE_URL", "").strip()
    if not dsn:
        raise SystemExit("TELEMETRY_DATABASE_URL is not set. Run under `infisical run --`.")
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


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Backfill the productivity fact tables.")
    p.add_argument(
        "--since",
        type=date.fromisoformat,
        default=None,
        help="Only sessions with last_event_at on/after this day (ISO date).",
    )
    p.add_argument("--user-id", action="append", default=None, help="Repeatable user filter.")
    p.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    p.add_argument(
        "--incremental",
        action="store_true",
        help="Run the cron's incremental pass instead of a backfill.",
    )
    p.add_argument(
        "--forked-only",
        action="store_true",
        help=(
            "Re-derive only forked/branched Claude sessions (and their originals) so "
            "copied transcript lines stop double-counting, then rebuild their users' hours."
        ),
    )
    p.add_argument("--lookback-hours", type=int, default=3)
    p.add_argument(
        "--restart",
        action="store_true",
        help="Discard a saved cursor from an interrupted full backfill and start over.",
    )
    return p.parse_args(argv)


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    dsn, ssl = _connect_args()
    conn = await asyncpg.connect(dsn, ssl=ssl, command_timeout=3600)
    started = time.monotonic()

    def progress(total: BatchResult) -> None:
        logger.info(
            "progress sessions=%d prompts=%d questions=%d errors=%d elapsed=%.0fs",
            total.sessions,
            total.prompts,
            total.questions,
            total.errors,
            time.monotonic() - started,
        )

    try:
        if args.forked_only:
            stats = await run_rederive_forks(conn, batch_size=args.batch_size)
        elif args.incremental:
            stats = await run_incremental(conn, lookback_hours=args.lookback_hours)
        else:
            since = (
                datetime.combine(args.since, datetime.min.time(), tzinfo=UTC)
                if args.since
                else None
            )
            stats = await run_backfill(
                conn,
                since=since,
                user_ids=args.user_id,
                batch_size=args.batch_size,
                progress=progress,
                restart=args.restart,
            )
    finally:
        await conn.close()
    logger.info("done %s", stats)
    return 0 if stats.get("status") == "completed" and not stats.get("errors") else 1


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
