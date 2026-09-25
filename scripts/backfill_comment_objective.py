"""Backfill ``github_pr_comment_objective`` (project 033 §6) with jev.

Evaluates every eligible review comment (spec_mismatch / defect /
missing_tests / design, not a CI bot) that has no evaluation under the current
question set, in keyset batches. Resumable: selection only returns pending
rows, so an interrupted run continues where it stopped. Idempotent: results
upsert by comment id. ``--include-queued`` also retries queued comments whose
backoff has not elapsed (``retry``) or that had no originating session
(``no_session``).

Costs jev tokens: ``--max-comments`` caps the run; ``--dry-run`` only counts
pending comments.

Usage::

    infisical run -- uv run python scripts/backfill_comment_objective.py --dry-run
    infisical run -- uv run python scripts/backfill_comment_objective.py --max-comments 100
    infisical run -- uv run python scripts/backfill_comment_objective.py

Needs ``DATABASE_URL`` (main DB, migration 077), ``TELEMETRY_DATABASE_URL``
(session links, telemetry migration 019) and ``AI_GATEWAY_API_KEY``
(``JEV_ENABLED`` is not required here: running the script is the opt-in).

Commit attribution: PR commit messages (trailers) and inline-comment line blame
are read from the GitHub App installation of each repo; ``--no-github`` uses
only the stored ``github_pr_commits`` list (no trailers, no line level).
Comments queued ``no_session`` before commit attribution shipped are only
re-checked with ``--include-queued`` (or after the daily recheck);
``--reattribute`` also re-resolves already evaluated comments (their sessions,
rule and confidence are refreshed; jev is re-asked only when the prompts change).
Prints a JSON summary; exit code 1 when any comment failed (queued for retry).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlparse

import asyncpg

from neura.github.comment_objective import QUESTION_SET
from neura.github.comment_objective_derivation import MainStore, RunStats, run
from neura.telemetry.jev import JevClient
from neura.telemetry.originating_sessions import AsyncpgTelemetryReader


def _connect_args(env: str) -> tuple[str, bool | str | None]:
    dsn = os.environ.get(env, "").strip()
    if not dsn:
        raise SystemExit(f"{env} is not set. Run under `infisical run --`.")
    dsn = dsn.replace("postgresql+asyncpg://", "postgresql://", 1)
    parsed = urlparse(dsn)
    ssl: bool | str | None
    if "sslmode=disable" in parsed.query or "ssl=disable" in parsed.query:
        ssl = False
    elif "require" in parsed.query or parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        ssl = "require"
    else:
        ssl = None
    return parsed._replace(query="").geturl(), ssl


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--max-comments", type=int, default=None)
    p.add_argument("--batch-size", type=int, default=50)
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--include-queued", action="store_true")
    p.add_argument("--dry-run", action="store_true", help="count pending comments only")
    p.add_argument(
        "--reattribute",
        action="store_true",
        help="re-resolve already evaluated comments too (jev only re-asked if prompts changed)",
    )
    p.add_argument("--no-github", action="store_true", help="skip commit messages + blame")
    return p.parse_args(argv)


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse(argv)
    mdsn, mssl = _connect_args("DATABASE_URL")
    main = await asyncpg.connect(mdsn, ssl=mssl, command_timeout=600)
    try:
        store = MainStore(main)
        if args.dry_run:
            pending = await store.candidates(
                QUESTION_SET.key,
                after_id=None,
                limit=1_000_000,
                include_queued=args.include_queued,
            )
            print(json.dumps({"pending": len(pending), "question_set": QUESTION_SET.key}))
            return 0
        key = os.environ.get("AI_GATEWAY_API_KEY", "")
        if not key:
            raise SystemExit("AI_GATEWAY_API_KEY is not set.")
        tdsn, tssl = _connect_args("TELEMETRY_DATABASE_URL")
        tconn = await asyncpg.connect(tdsn, ssl=tssl, command_timeout=600)
        jev = JevClient(
            key,
            model=os.environ.get("JEV_MODEL", "typesafe-ai/jev"),
            concurrency=args.concurrency,
        )

        def progress(stats: RunStats) -> None:
            print(json.dumps({"progress": stats.as_dict()}), file=sys.stderr)

        source, app_pool = (None, None) if args.no_github else await _github_source()
        try:
            summary = await run(
                store,
                AsyncpgTelemetryReader(tconn),
                jev,
                max_comments=args.max_comments,
                batch_size=args.batch_size,
                include_queued=args.include_queued,
                reattribute=args.reattribute,
                progress=progress,
                commit_source=source,
            )
        finally:
            if source is not None:
                await source.aclose()
            if app_pool is not None:
                await app_pool.disconnect()
            await jev.aclose()
            await tconn.close()
    finally:
        await main.close()
    print(json.dumps(summary, default=str))
    return 1 if summary.get("failed") else 0


async def _github_source() -> tuple[Any, Any]:
    """GitHub App wiring a standalone script must do itself (``bootstrap.py`` normally does)."""
    from neura.config import get_settings
    from neura.db.connection import DatabasePool
    from neura.db.repositories.github_app_config_repo import GitHubAppConfigRepo
    from neura.db.repositories.github_app_installations_repo import GitHubAppInstallationsRepo
    from neura.github.app_auth import set_config_repo_getter, set_installations_repo_getter
    from neura.github.pr_commit_source import from_app_installations

    settings = get_settings()
    pool = DatabasePool(
        host=settings.POSTGRES_HOST,
        port=settings.POSTGRES_PORT,
        user=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        db=settings.POSTGRES_DATABASE,
        dialect="postgres",
        ssl=settings.postgres_ssl_mode,
    )
    await pool.connect()
    config_repo = GitHubAppConfigRepo(pool)
    installations_repo = GitHubAppInstallationsRepo(pool)
    set_config_repo_getter(lambda: config_repo)
    set_installations_repo_getter(lambda: installations_repo)
    return from_app_installations(), pool


def main(argv: Sequence[str] | None = None) -> None:
    raise SystemExit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
