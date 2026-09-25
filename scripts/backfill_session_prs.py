"""Backfill session -> PR / branch linkage for all history (project 033, pipeline §1).

Re-derives ``telemetry_session_prs`` (``source='url'`` and ``'branch'``),
``telemetry_session_branches`` and ``telemetry_session_commits`` (commit SHAs
printed by ``git commit``; telemetry migration 023_commits) for every session,
in keyset batches.
Idempotent: rows are replaced per session. An unfiltered run that is
interrupted resumes from its saved cursor on the next run (``--restart``
discards it). Sessions that fail (or whose ``github_prs`` lookup fails) are
queued in ``telemetry_session_pr_retry`` and re-derived by the next
incremental run; the exit code is 1 when any failed (``pending_retry`` in
the final stats says how many are still queued).

Usage:

    infisical run -- uv run python scripts/backfill_session_prs.py
    infisical run -- uv run python scripts/backfill_session_prs.py --since 2026-06-01
    infisical run -- uv run python scripts/backfill_session_prs.py --no-branch-links
    infisical run -- uv run python scripts/backfill_session_prs.py --incremental

``TELEMETRY_DATABASE_URL`` is required (telemetry migration 019 applied:
``uv run alembic -c alembic_telemetry.ini upgrade head``). ``DATABASE_URL``
(the main app DB, for ``github_prs``) enables branch-based links; without it,
or with ``--no-branch-links``, only URL links and branches are written and
the hourly job fills branch links for sessions active in the last 14 days.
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

from neura.telemetry.session_pr_derivation import (
    DEFAULT_BATCH_SIZE,
    BatchResult,
    lookup_from_connection,
    run_backfill,
    run_incremental,
)

logger = logging.getLogger("backfill_session_prs")


def _connect_args(env: str, *, required: bool) -> tuple[str, bool | str | None] | None:
    dsn = os.environ.get(env, "").strip()
    if not dsn:
        if required:
            raise SystemExit(f"{env} is not set. Run under `infisical run --`.")
        return None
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
    p = argparse.ArgumentParser(description="Backfill session -> PR / branch linkage.")
    p.add_argument(
        "--since",
        type=date.fromisoformat,
        default=None,
        help="Only sessions with last_event_at on/after this day (not resumable).",
    )
    p.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    p.add_argument("--no-branch-links", action="store_true", help="Skip the github_prs join.")
    p.add_argument("--incremental", action="store_true", help="Run the cron's pass instead.")
    p.add_argument("--lookback-hours", type=int, default=3)
    p.add_argument(
        "--restart",
        action="store_true",
        help="Discard a saved cursor from an interrupted backfill and start over.",
    )
    return p.parse_args(argv)


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    telemetry = _connect_args("TELEMETRY_DATABASE_URL", required=True)
    assert telemetry is not None
    tdsn, tssl = telemetry
    conn = await asyncpg.connect(tdsn, ssl=tssl, command_timeout=3600)
    main_conn = None
    if not args.no_branch_links:
        main = _connect_args("DATABASE_URL", required=False)
        if main is None:
            logger.warning("DATABASE_URL not set: branch links skipped")
        else:
            main_conn = await asyncpg.connect(main[0], ssl=main[1], command_timeout=600)
    lookup = lookup_from_connection(main_conn) if main_conn is not None else None
    started = time.monotonic()

    def progress(total: BatchResult) -> None:
        logger.info(
            "progress sessions=%d url_links=%d branches=%d branch_links=%d errors=%d elapsed=%.0fs",
            total.sessions,
            total.url_links,
            total.branches,
            total.branch_links,
            total.errors,
            time.monotonic() - started,
        )

    try:
        if args.incremental:
            stats = await run_incremental(conn, lookup=lookup, lookback_hours=args.lookback_hours)
        else:
            since = (
                datetime.combine(args.since, datetime.min.time(), tzinfo=UTC)
                if args.since
                else None
            )
            stats = await run_backfill(
                conn,
                lookup=lookup,
                since=since,
                batch_size=args.batch_size,
                progress=progress,
                restart=args.restart,
            )
    finally:
        await conn.close()
        if main_conn is not None:
            await main_conn.close()
    logger.info("done %s", stats)
    return 0 if stats.get("status") == "completed" and not stats.get("errors") else 1


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
