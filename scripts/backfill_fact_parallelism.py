"""Backfill ``telemetry_fact_parallelism`` from existing ``telemetry_sessions``.

Walks every distinct ``(user_id, day)`` pair present in
``telemetry_sessions``, computes the per-user-per-day overlap rollup
via :func:`neura.telemetry.parallelism.compute_user_parallelism`, and
UPSERTs the result. Idempotent — re-running the script overwrites
every row in place.

Usage:

    uv run python scripts/backfill_fact_parallelism.py
    uv run python scripts/backfill_fact_parallelism.py --since 2026-05-01
    uv run python scripts/backfill_fact_parallelism.py --until 2026-05-31
    uv run python scripts/backfill_fact_parallelism.py --user-id user-abc

The DSN comes from ``TELEMETRY_DATABASE_URL`` (set in Infisical for
prod / staging). Run under ``infisical run --`` so the env is injected
correctly:

    infisical run -- uv run python scripts/backfill_fact_parallelism.py

ADR-0023 Decision 4 locks this as the canonical "re-derive any window"
path. After a parallelism logic change, run the script across the
affected window to refresh the rollup rows.

Halt points for safety (matches the operational notes in the task
brief):

* This script NEVER runs implicitly. The operator (or the
  orchestrator post-merge) explicitly invokes it.
* The script UPSERTs each row. To recompute against a fresh slate,
  ``TRUNCATE telemetry_fact_parallelism`` first (separate operator
  decision).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlparse

import asyncpg

from neura.telemetry.parallelism import (
    compute_user_parallelism,
    list_user_day_pairs,
    upsert_parallelism,
)

logger = logging.getLogger("backfill_fact_parallelism")


# ---------------------------------------------------------------------------
# DSN handling — mirrors scripts/backfill_fact_events.py
# ---------------------------------------------------------------------------


def _normalise_dsn(dsn: str) -> str:
    """Strip the ``+asyncpg`` driver suffix so asyncpg accepts the DSN."""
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
# Backfill loop
# ---------------------------------------------------------------------------


async def _backfill(
    conn: asyncpg.Connection,
    *,
    since: datetime,
    until: datetime,
    user_filter: str | None,
    progress_every: int,
) -> dict[str, int]:
    pairs = await list_user_day_pairs(conn, since, until)
    if user_filter:
        pairs = [(u, d) for (u, d) in pairs if u == user_filter]
    logger.info("backfill.pairs.loaded count=%d", len(pairs))

    processed = 0
    upserted = 0
    failed = 0
    started = time.monotonic()
    last_progress = 0

    for user_id, day in pairs:
        processed += 1
        try:
            row = await compute_user_parallelism(conn, user_id, day)
            await upsert_parallelism(conn, row)
            upserted += 1
        except Exception:
            failed += 1
            logger.warning(
                "backfill.row.failed user_id=%s day=%s",
                user_id,
                day,
                exc_info=True,
            )

        if upserted - last_progress >= progress_every:
            elapsed = time.monotonic() - started
            rate = processed / elapsed if elapsed > 0 else 0.0
            logger.info(
                "progress processed=%d upserted=%d failed=%d rate=%.1f/s",
                processed,
                upserted,
                failed,
                rate,
            )
            last_progress = upserted

    return {
        "scanned": len(pairs),
        "processed": processed,
        "upserted": upserted,
        "failed": failed,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_date(value: str) -> date:
    return date.fromisoformat(value)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill telemetry_fact_parallelism. Idempotent — re-runs UPSERT "
            "every (user_id, day) row in the window."
        ),
    )
    parser.add_argument(
        "--since",
        type=_parse_date,
        default=date(2026, 1, 1),
        help="Lower bound (inclusive) on the day column, ISO-8601.",
    )
    parser.add_argument(
        "--until",
        type=_parse_date,
        default=None,
        help="Upper bound (exclusive) on the day column, ISO-8601 (default: today + 1).",
    )
    parser.add_argument(
        "--user-id",
        default=None,
        help="Backfill only one user_id (useful for debugging).",
    )
    parser.add_argument(
        "--progress-every",
        type=int,
        default=100,
        help="Log a progress line every N upserted rows (default 100).",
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

    until = args.until or date.today()
    # Convert the date bounds to UTC midnight timestamps for the SQL
    # ``started_at`` range query. ``until`` is exclusive at the day-
    # midnight boundary so a session that started 23:59 on the
    # "until" day is included.
    since_ts = datetime.combine(args.since, datetime.min.time(), tzinfo=UTC)
    # +1 day on until: include the whole "until" day.
    until_ts = datetime.combine(until, datetime.min.time(), tzinfo=UTC) + timedelta(days=1)

    logger.info(
        "connecting host=%s db=%s since=%s until=%s user=%s",
        parsed.hostname,
        parsed.path,
        since_ts,
        until_ts,
        args.user_id or "<all>",
    )
    conn = await asyncpg.connect(bare_dsn, ssl=ssl_arg)
    try:
        stats = await _backfill(
            conn,
            since=since_ts,
            until=until_ts,
            user_filter=args.user_id,
            progress_every=args.progress_every,
        )
    finally:
        await conn.close()

    logger.info(
        "done scanned=%d processed=%d upserted=%d failed=%d",
        stats["scanned"],
        stats["processed"],
        stats["upserted"],
        stats["failed"],
    )
    return 0 if stats["failed"] == 0 else 1


def main(argv: Sequence[str] | None = None) -> None:
    exit_code = asyncio.run(_amain(argv))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
