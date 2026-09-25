"""Backfill prompt features + session failure modes for all history (project 033 §2-3).

Re-derives ``telemetry_fact_prompt_features``,
``telemetry_fact_session_failure_modes`` and the
``telemetry_prompt_quality_sessions`` stamps for every session, in keyset
batches. Idempotent: rows are replaced per session. An unfiltered run that is
interrupted resumes from its saved cursor on the next run (``--restart``
discards it). Sessions that fail are queued in
``telemetry_prompt_quality_retry`` and re-derived by the next incremental
run; the exit code is 1 when any failed.

Run it AFTER the productivity backfill (``scripts/backfill_productivity.py``):
the avoidable-question rule reads ``telemetry_fact_agent_questions``.

Usage:

    infisical run -- uv run python scripts/backfill_prompt_quality.py
    infisical run -- uv run python scripts/backfill_prompt_quality.py --since 2026-06-01
    infisical run -- uv run python scripts/backfill_prompt_quality.py --incremental

jev scoring (telemetry migration 021; needs ``JEV_ENABLED=true`` and ``AI_GATEWAY_API_KEY``):

    # full re-derivation, scoring every interactive session with jev as it goes (resumable)
    infisical run -- uv run python scripts/backfill_prompt_quality.py --jev
    # only fill jev answers for sessions already derived (missing / stale question sets; resumable)
    infisical run -- uv run python scripts/backfill_prompt_quality.py --jev-only

Answers are keyed by input hash, so re-running either never re-asks an unchanged question. Token
use is logged with the progress lines and saved in the run's state row.

``TELEMETRY_DATABASE_URL`` is required (telemetry migration 020 applied:
``uv run alembic -c alembic_telemetry.ini upgrade head``).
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

from neura.config import get_settings
from neura.telemetry.jev import client_from_settings
from neura.telemetry.prompt_quality_derivation import (
    DEFAULT_BATCH_SIZE,
    BatchResult,
    run_backfill,
    run_incremental,
)

logger = logging.getLogger("backfill_prompt_quality")


def _connect_args(env: str) -> tuple[str, bool | str | None]:
    """DSN + ssl mode (same rules as ``scripts/backfill_session_prs.py``)."""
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


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Backfill prompt features + failure modes.")
    p.add_argument(
        "--since",
        type=date.fromisoformat,
        default=None,
        help="Only sessions with last_event_at on/after this day (not resumable).",
    )
    p.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    p.add_argument("--incremental", action="store_true", help="Run the cron's pass instead.")
    p.add_argument(
        "--jev",
        action="store_true",
        help="Also score with jev (needs JEV_ENABLED=true and AI_GATEWAY_API_KEY).",
    )
    p.add_argument(
        "--jev-only",
        action="store_true",
        help="Only fill jev answers for already-derived sessions whose jev pass is missing/stale.",
    )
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
    use_jev = args.jev or args.jev_only
    jev = client_from_settings(get_settings()) if use_jev else None
    if use_jev and jev is None:
        raise SystemExit("--jev needs JEV_ENABLED=true and AI_GATEWAY_API_KEY.")
    dsn, ssl = _connect_args("TELEMETRY_DATABASE_URL")
    conn = await asyncpg.connect(dsn, ssl=ssl, command_timeout=3600)
    started = time.monotonic()

    def progress(total: BatchResult) -> None:
        logger.info(
            "progress sessions=%d interactive=%d prompts=%d detections=%d candidates=%d "
            "errors=%d jev_calls=%d jev_tokens=%d jev_errors=%d elapsed=%.0fs",
            total.sessions,
            total.interactive,
            total.prompts,
            total.detections,
            total.candidates,
            total.errors,
            total.jev_calls,
            total.jev_tokens,
            total.jev_errors,
            time.monotonic() - started,
        )

    try:
        if args.incremental:
            stats = await run_incremental(conn, lookback_hours=args.lookback_hours, jev=jev)
        else:
            since = (
                datetime.combine(args.since, datetime.min.time(), tzinfo=UTC)
                if args.since
                else None
            )
            stats = await run_backfill(
                conn,
                since=since,
                batch_size=args.batch_size,
                progress=progress,
                restart=args.restart,
                jev=jev,
                jev_only=args.jev_only,
            )
    finally:
        await conn.close()
        if jev is not None:
            await jev.aclose()
    logger.info("done %s", stats)
    ok = stats.get("status") == "completed" and not stats.get("errors")
    return 0 if ok and not stats.get("jev_errors") else 1


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
