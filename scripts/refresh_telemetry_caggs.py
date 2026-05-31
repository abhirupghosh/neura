"""One-shot continuous-aggregate refresh for the telemetry CAGGs (NEURA-649).

Migration ``005_continuous_aggregates`` creates five CAGGs ``WITH NO
DATA`` and registers refresh policies, but cannot run the initial
full-range backfill itself — ``CALL refresh_continuous_aggregate(...)``
commits internally per chunk so it can't execute inside Alembic's
migration transaction. This script does that one-shot backfill out of
band.

Usage:

    infisical run -- uv run python scripts/refresh_telemetry_caggs.py
    infisical run -- uv run python scripts/refresh_telemetry_caggs.py --cagg agg_sessions_hourly

Operationally bounded:

* Each ``CALL refresh_continuous_aggregate`` is its own transaction
  inside Timescale. We open a fresh asyncpg connection per CAGG so
  asyncpg doesn't try to wrap the call in an implicit transaction.
* Walks the fixed CAGG list from the migration. Pass ``--cagg <name>``
  to refresh just one. ``--list`` prints the configured names and exits.
* Safe to ``Ctrl-C`` and re-run — Timescale's invalidation log keeps
  track of what's already materialised; a re-run is incremental.

Halt points:

* NEVER runs implicitly. The operator (or the orchestrator post-merge)
  explicitly invokes it.
* If a refresh raises (network glitch, DB restart mid-refresh), the
  script exits non-zero. Re-run picks up where it left off — Timescale
  is incremental, not idempotent-replace.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from urllib.parse import urlparse

import asyncpg

logger = logging.getLogger("refresh_telemetry_caggs")


# Mirror of migration 005's ``_CAGG_NAMES`` tuple. Kept in lock-step
# by hand because importing the migration module pulls in alembic at
# script-time and we'd rather this stay a single-file utility.
CAGG_NAMES: tuple[str, ...] = (
    "agg_sessions_hourly",
    "agg_tool_calls_hourly",
    "agg_skill_invocations_hourly",
    "agg_tokens_hourly",
    "agg_failures_hourly",
)


# ---------------------------------------------------------------------------
# DSN handling (shared shape with backfill_fact_events.py / _fact_sessions.py)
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


async def _refresh_one(dsn: str, cagg_name: str) -> None:
    """Run a full-range refresh of one CAGG.

    Opens a dedicated asyncpg connection per CAGG (rather than reusing
    one across the loop) so each refresh's internal transaction
    boundary stays clean — asyncpg's per-call autocommit semantics
    match Timescale's expectation that ``CALL refresh_continuous_aggregate``
    is the only statement in its transaction.
    """
    parsed = urlparse(dsn)
    host = parsed.hostname or "localhost"
    ssl = None if host in ("localhost", "127.0.0.1", "::1") else "require"
    conn = await asyncpg.connect(dsn, ssl=ssl)
    try:
        t0 = time.perf_counter()
        logger.info("refresh.start cagg=%s", cagg_name)
        # CALL with NULL, NULL = full time range.
        await conn.execute(f"CALL refresh_continuous_aggregate('{cagg_name}', NULL, NULL)")
        dur = time.perf_counter() - t0
        logger.info("refresh.done cagg=%s seconds=%.2f", cagg_name, dur)
    finally:
        await conn.close()


async def _async_main(args: argparse.Namespace) -> int:
    dsn = _resolve_dsn()
    targets: tuple[str, ...]
    if args.cagg:
        if args.cagg not in CAGG_NAMES:
            logger.error("unknown cagg %r — known: %s", args.cagg, ", ".join(CAGG_NAMES))
            return 2
        targets = (args.cagg,)
    else:
        targets = CAGG_NAMES

    overall_start = time.perf_counter()
    for cagg_name in targets:
        try:
            await _refresh_one(dsn, cagg_name)
        except Exception:
            logger.exception("refresh.failed cagg=%s", cagg_name)
            return 1
    overall_dur = time.perf_counter() - overall_start
    logger.info("refresh.complete count=%d seconds=%.2f", len(targets), overall_dur)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cagg",
        type=str,
        default=None,
        help="Refresh only this CAGG. Defaults to all five.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Print the configured CAGG names and exit.",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default="INFO",
        help="Python log level. Default: INFO.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    if args.list:
        for name in CAGG_NAMES:
            print(name)
        return 0

    return asyncio.run(_async_main(args))


if __name__ == "__main__":
    sys.exit(main())
