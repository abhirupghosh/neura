"""Backfill ``github_pr_comment_facts`` from cached ``github_pr_comments``.

Pure database work — no GitHub calls. Selects comments that have no fact,
a fact stamped with an older ``rule_version`` than
:data:`neura.github.comment_classifier.RULE_VERSION`, or a fact older than
the comment row's ``updated_at`` (e.g. the GraphQL thread pass patched
resolution state after classification), and (re)derives each.

Resumable: keyset over ``github_pr_comments.id``; a rerun only sees rows
that are still pending, so an interrupted run simply continues. Bumping
``RULE_VERSION`` and rerunning reclassifies every older row.

Usage::

    infisical run -- uv run python scripts/backfill_comment_facts.py
    infisical run -- uv run python scripts/backfill_comment_facts.py --max-rows 5000
    infisical run -- uv run python scripts/backfill_comment_facts.py --force   # reclassify all

Prints a single-line JSON summary to stdout.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from typing import Any

from neura.github.comment_classifier import RULE_VERSION
from neura.github.comment_facts import CommentFactsDeriver


async def run_backfill(
    facts_repo: Any,
    *,
    batch_size: int = 500,
    max_rows: int | None = None,
    force: bool = False,
    deriver: CommentFactsDeriver | None = None,
) -> dict[str, Any]:
    deriver = deriver or CommentFactsDeriver(facts_repo)
    after_id: str | None = None
    derived = failed = 0
    while True:
        limit = batch_size
        if max_rows is not None:
            limit = min(limit, max_rows - derived - failed)
            if limit <= 0:
                break
        rows = await facts_repo.list_pending(
            rule_version=RULE_VERSION, after_id=after_id, limit=limit, force=force
        )
        if not rows:
            break
        for row in rows:
            after_id = row["id"]
            try:
                await deriver.derive(dict(row))
                derived += 1
            except Exception as exc:  # noqa: BLE001 — per-row resilience
                failed += 1
                print(f"comment {row['id']}: {type(exc).__name__}: {exc}", file=sys.stderr)
        if len(rows) < limit:
            break
    return {
        "rule_version": RULE_VERSION,
        "derived": derived,
        "failed": failed,
        "last_id": after_id,
        "complete": max_rows is None or derived + failed < max_rows,
    }


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--batch-size", type=int, default=500)
    p.add_argument("--max-rows", type=int, default=None)
    p.add_argument("--force", action="store_true", help="reclassify every comment")
    return p.parse_args(argv)


async def _main(argv: Sequence[str] | None = None) -> int:
    args = _parse(argv)
    from neura.config import get_settings
    from neura.db.connection import DatabasePool
    from neura.db.repositories.github_pr_comment_fact_repo import (
        GitHubPRCommentFactRepository,
    )

    settings = get_settings()
    db_pool = DatabasePool(
        host=settings.POSTGRES_HOST,
        port=settings.POSTGRES_PORT,
        user=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        db=settings.POSTGRES_DATABASE,
        dialect="postgres",
        ssl=settings.postgres_ssl_mode,
    )
    await db_pool.connect()
    try:
        summary = await run_backfill(
            GitHubPRCommentFactRepository(db_pool),
            batch_size=args.batch_size,
            max_rows=args.max_rows,
            force=args.force,
        )
    finally:
        await db_pool.disconnect()
    print(json.dumps(summary, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
