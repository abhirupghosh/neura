"""Backfill the L1 session text (``telemetry_session_text``) for all history.

Projects every session's natural-language units — redacted, deduplicated —
in keyset batches of sessions. Each session resumes from its own ``seq``
watermark, so re-running only reads what is new; ``--rebuild`` re-projects
every session from scratch (needed only to apply changed redaction /
extraction rules early — a ``RULE_VERSION`` bump does it automatically).
An unfiltered run that is interrupted resumes from its saved cursor on the
next run (``--restart`` discards it; so does ``--rebuild`` when the cursor
was left by a plain backfill, and any run when it was left under another
rule version). Sessions that fail are recorded in
``telemetry_session_text_state.last_error`` and retried by the next
incremental run; the exit code is 1 when any failed (or an ``--incremental``
run stopped at its budget).

Every write is one short transaction per page of a session's events; events
are read in keyset pages, never in one long cursor.

**First deploy.** Apply telemetry migration 024, run a plain backfill, then
enable ``TELEMETRY_ROLLUPS_ENABLED`` so the hourly job keeps the projection
current. Until the backfill has reached a session, cross-session search
counts it in ``pending_sessions`` and answers ``body_scan="partial"``.

**Deploy step after a ``RULE_VERSION`` bump.** Rows written under older
rules are never served (they may hold what the new rules redact), and the
hourly stale sweep re-projects only ``MAX_STALE_PER_RUN`` sessions per run —
days for the whole corpus. Until it finishes, cross-session search answers
``body_scan="partial"`` with a ``stale_sessions`` count. Run a plain
backfill (``infisical run -- uv run python scripts/backfill_session_text.py``)
right after deploying a release that changes ``EXTRACTION_VERSION`` or
``REDACTION_VERSION`` to close that window: it is resumable and rebuilds
only the sessions projected under another rule version. ``--rebuild`` is
for forcing a re-projection *without* a version bump — it also wipes the
sessions already current, each dropping out of search until rebuilt.

Usage:

    infisical run -- uv run python scripts/backfill_session_text.py
    infisical run -- uv run python scripts/backfill_session_text.py --since 2026-09-01
    infisical run -- uv run python scripts/backfill_session_text.py --rebuild
    infisical run -- uv run python scripts/backfill_session_text.py --incremental

``TELEMETRY_DATABASE_URL`` is required (telemetry migration 024 applied:
``infisical run -- uv run alembic -c alembic_telemetry.ini upgrade head``).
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

from neura.telemetry.session_text_derivation import (
    DEFAULT_BATCH_SIZE,
    DEFAULT_LOOKBACK_HOURS,
    BatchResult,
    run_backfill,
    run_incremental,
)

logger = logging.getLogger("backfill_session_text")


def _connect_args(env: str) -> tuple[str, bool | str | None]:
    """DSN + ssl mode (same rules as ``scripts/backfill_prompt_quality.py``)."""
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
    p = argparse.ArgumentParser(description="Backfill the L1 session text projection.")
    p.add_argument(
        "--since",
        type=date.fromisoformat,
        default=None,
        help="Only sessions with last_event_at on/after this day (not resumable).",
    )
    p.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    p.add_argument(
        "--rebuild",
        action="store_true",
        help="Re-project every session from scratch instead of from its watermark.",
    )
    p.add_argument("--incremental", action="store_true", help="Run the cron's pass instead.")
    p.add_argument("--lookback-hours", type=int, default=DEFAULT_LOOKBACK_HOURS)
    p.add_argument(
        "--restart",
        action="store_true",
        help="Discard a saved cursor from an interrupted backfill and start over.",
    )
    args = p.parse_args(argv)
    if args.incremental:
        # The cron's pass has no rebuild / day filter / cursor: refuse rather
        # than run a plain pass and exit 0.
        ignored = [
            flag
            for flag, set_ in (
                ("--rebuild", args.rebuild),
                ("--since", args.since is not None),
                ("--restart", args.restart),
            )
            if set_
        ]
        if ignored:
            p.error(f"--incremental cannot be combined with {', '.join(ignored)}")
    return args


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    dsn, ssl = _connect_args("TELEMETRY_DATABASE_URL")
    conn = await asyncpg.connect(dsn, ssl=ssl, command_timeout=600)
    started = time.monotonic()

    def progress(total: BatchResult) -> None:
        logger.info(
            "progress sessions=%d rebuilt=%d events=%d units=%d redaction_hits=%d "
            "copied_lines=%d errors=%d elapsed=%.0fs",
            total.sessions,
            total.rebuilt,
            total.events,
            total.units,
            total.redaction_hits,
            total.copied_lines,
            total.errors,
            time.monotonic() - started,
        )

    try:
        if args.incremental:
            stats = await run_incremental(
                conn, lookback_hours=args.lookback_hours, batch_size=args.batch_size
            )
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
                rebuild=args.rebuild,
                restart=args.restart,
                progress=progress,
            )
    finally:
        await conn.close()
    logger.info("done %s", stats)
    return 0 if stats.get("status") == "completed" and not stats.get("errors") else 1


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
