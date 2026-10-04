"""Backfill session-family digests (``telemetry_session_digests``, telemetry migration 025).

Digests every eligible human session family — idle, fully projected into the
L1 session text, with text its stored digest did not cover — most recently
active first, through the Vercel AI Gateway with zero data retention. The
eligibility rules and the spend controls are the hourly job's
(:mod:`neura.telemetry.session_digest_derivation`).

**Costs money.** Refused unless ``TELEMETRY_DIGESTS_ENABLED`` is set (or
``--dry-run``). ``--dry-run`` builds every prompt and prints how many
families a real run would digest and an (over-)estimate of the tokens it
would spend, without calling the model or writing anything — run it first.
The daily cap ``TELEMETRY_DIGEST_DAILY_TOKEN_BUDGET`` applies, shared with the
hourly job; ``--max-tokens`` raises it for this run only (the spend is still
recorded against today). The cap bounds both today's ledger and the whole
run: a run that crosses UTC midnight does not get a second allowance for the
new day. A run the cap stops exits 3; re-running continues,
because digested families are no longer eligible. ``--limit`` bounds how many
families this run digests. ``--regenerate`` also re-digests families whose
digest came from an older prompt version.

Failed families back off exponentially, and the hourly job gives up on one
after repeated failures (see ``telemetry_session_digest_state``);
``--retry-failed`` tries them again now. Exit code 1 when any family failed.

Usage:

    infisical run -- uv run python scripts/backfill_session_digests.py --dry-run
    infisical run -- uv run python scripts/backfill_session_digests.py --limit 20
    infisical run -- uv run python scripts/backfill_session_digests.py --max-tokens 50000000

``TELEMETRY_DATABASE_URL`` is required (telemetry migrations 025 and 026
applied: ``infisical run -- uv run alembic -c alembic_telemetry.ini upgrade
head``), and ``AI_GATEWAY_API_KEY`` plus ``TELEMETRY_DIGEST_MODEL`` unless
``--dry-run``.

Exit codes: 0 done; 1 a family failed, another run holds the lock, the
gateway refused the key / model or stayed down (``gateway_unavailable``), a
read hit its statement timeout (``read_timeout``) or the state-family index
is missing (``index_missing``, see ``docs/telemetry-analytics.md`` §7.4);
3 the token budget stopped the run (re-run to continue).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from collections.abc import Sequence
from contextlib import AsyncExitStack
from urllib.parse import urlparse

import asyncpg

from neura.config import get_settings
from neura.telemetry.gateway_chat import GatewayChatClient
from neura.telemetry.session_digest_derivation import RunResult, run_backfill

logger = logging.getLogger("backfill_session_digests")

EXIT_FAILED = 1
EXIT_BUDGET = 3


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


def _positive(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Backfill session-family digests.")
    p.add_argument("--limit", type=_positive, default=None, help="Digest at most N families.")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Build the prompts and estimate the tokens; no model call, no writes.",
    )
    p.add_argument(
        "--max-tokens",
        type=_positive,
        default=None,
        help=(
            "Token cap for this run and for today's ledger, whichever is reached first "
            "(default TELEMETRY_DIGEST_DAILY_TOKEN_BUDGET)."
        ),
    )
    p.add_argument(
        "--regenerate",
        action="store_true",
        help="Also re-digest families whose digest came from an older prompt version.",
    )
    p.add_argument(
        "--retry-failed",
        action="store_true",
        help="Also try families in failure backoff or past the hourly job's attempt cap.",
    )
    p.add_argument(
        "--idle-minutes",
        type=_positive,
        default=None,
        help="Idle time a family needs (default TELEMETRY_DIGEST_IDLE_MINUTES).",
    )
    return p.parse_args(argv)


def _exit_code(stats: dict) -> int:
    # A gateway outage (revoked key, unknown model, gateway down) stopped the
    # run with families left undone: a failure, never a clean exit.
    if stats.get("status") in ("locked", "gateway_unavailable", "read_timeout", "index_missing"):
        return EXIT_FAILED
    if stats.get("failed"):
        return EXIT_FAILED
    if stats.get("status") == "budget_exhausted":
        return EXIT_BUDGET
    return 0


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = get_settings()
    if not args.dry_run and not settings.TELEMETRY_DIGESTS_ENABLED:
        raise SystemExit(
            "TELEMETRY_DIGESTS_ENABLED is off: digests spend model tokens. "
            "Enable it deliberately, or pass --dry-run."
        )
    if not args.dry_run:
        if not settings.AI_GATEWAY_API_KEY:
            raise SystemExit("AI_GATEWAY_API_KEY is not set. Run under `infisical run --`.")
        if not settings.TELEMETRY_DIGEST_MODEL:
            raise SystemExit("TELEMETRY_DIGEST_MODEL is not set: name the gateway model to use.")
    dsn, ssl = _connect_args("TELEMETRY_DATABASE_URL")
    started = time.monotonic()

    def progress(total: RunResult) -> None:
        logger.info(
            "progress digested=%d planned=%d failed=%d skipped=%d tokens_in=%d tokens_out=%d "
            "estimated=%d elapsed=%.0fs",
            total.digested,
            total.planned,
            total.failed,
            total.skipped,
            total.input_tokens,
            total.output_tokens,
            total.estimated_tokens,
            time.monotonic() - started,
        )

    # Everything opened is closed on every path, a failed connect included.
    async with AsyncExitStack() as stack:
        client: GatewayChatClient | None = None
        if not args.dry_run:
            client = GatewayChatClient(
                settings.AI_GATEWAY_API_KEY, model=settings.TELEMETRY_DIGEST_MODEL
            )
            stack.push_async_callback(client.aclose)
        conn = await asyncpg.connect(dsn, ssl=ssl, command_timeout=600)
        stack.push_async_callback(conn.close)
        stats = await run_backfill(
            conn,
            client,
            idle_minutes=args.idle_minutes or settings.TELEMETRY_DIGEST_IDLE_MINUTES,
            budget_tokens=args.max_tokens or settings.TELEMETRY_DIGEST_DAILY_TOKEN_BUDGET,
            limit=args.limit,
            dry_run=args.dry_run,
            regenerate=args.regenerate,
            retry_failed=args.retry_failed,
            progress=progress,
        )
    logger.info("done %s", stats)
    return _exit_code(stats)


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
