"""One-off: link telemetry sessions to projects for project-shared database views.

Until the database-view repository read the telemetry DB, project-link
materialization (``DatabaseViewRepository.materialize_telemetry_session_project_links``,
run on every ingest batch) read the stale main-DB copy of the sessions table,
so every session uploaded since the NEURA-646 cutover was never linked to a
project. This walks the telemetry DB's sessions by primary key and links each
batch the way ingest now does (each repo-attributed session links its family
root to the project its GitHub repository is bound to, when that binding is
unambiguous).

Safe to re-run: the upsert is idempotent and skips unchanged rows. Resumable:
every batch prints the last id it covered; pass it back as ``--after-id``.

Usage (both DSNs come from the environment the API runs with):

    railway ssh -s neura-api -- /app/.venv/bin/python \\
        scripts/backfill_database_view_project_links.py --since 2026-06-01

    infisical run -- uv run python scripts/backfill_database_view_project_links.py \\
        --since 2026-06-01 --dry-run

``--since`` bounds the walk by session ``created_at`` (omit it to walk every
session); ``--batch`` sets sessions per batch (default 500, at most 5000, the
materializer's own cap); ``--dry-run`` reports the links each batch would
write (new or changed) without writing any.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

MAX_BATCH = 5000


async def backfill(
    repo: Any,
    telemetry: Any,
    *,
    since: datetime | None,
    after_id: str | None = None,
    batch: int = 500,
    dry_run: bool = False,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Walk sessions after ``after_id`` (by id) and link each batch.

    ``repo`` is a ``DatabaseViewRepository`` wired to both pools; ``telemetry``
    its ``DatabaseViewTelemetrySource`` (the keyset reader).
    """
    batch = max(1, min(batch, MAX_BATCH))
    links_key = "links_would_write" if dry_run else "links_written"
    totals = {"batches": 0, "sessions": 0, links_key: 0, "last_id": after_id}
    cursor = after_id
    while True:
        ids = await telemetry.session_ids_page(after_id=cursor, since=since, limit=batch)
        if not ids:
            break
        written = await repo.materialize_telemetry_session_project_links(
            session_ids=ids, limit=len(ids), dry_run=dry_run
        )
        cursor = ids[-1]
        totals["batches"] += 1
        totals["sessions"] += len(ids)
        totals[links_key] += len(written)
        totals["last_id"] = cursor
        if progress is not None:
            progress(dict(totals))
        if len(ids) < batch:
            break
    return totals


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--since", help="ISO date/time; sessions created at or after it")
    parser.add_argument("--after-id", help="resume after this session id")
    parser.add_argument("--batch", type=int, default=500)
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


async def _amain(argv: Sequence[str] | None) -> int:
    from neura.config import get_settings
    from neura.db.connection import DatabasePool
    from neura.db.repositories.database_views import DatabaseViewRepository
    from neura.db.telemetry_pool import build_telemetry_pool

    args = _parse_args(argv)
    since = None
    if args.since:
        since = datetime.fromisoformat(args.since)
        if since.tzinfo is None:
            since = since.replace(tzinfo=UTC)
    telemetry_pool = build_telemetry_pool()
    if telemetry_pool is None:
        raise SystemExit("TELEMETRY_DATABASE_URL is not set.")
    settings = get_settings()
    main_pool = DatabasePool(
        host=settings.POSTGRES_HOST,
        port=settings.POSTGRES_PORT,
        user=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        db=settings.POSTGRES_DATABASE,
        dialect="postgres",
        ssl=settings.postgres_ssl_mode,
    )
    await main_pool.connect()
    await telemetry_pool.connect()
    try:
        repo = DatabaseViewRepository(main_pool, telemetry_db=telemetry_pool)
        totals = await backfill(
            repo,
            repo.telemetry_source,
            since=since,
            after_id=args.after_id,
            batch=args.batch,
            dry_run=args.dry_run,
            progress=lambda t: print(json.dumps({"progress": t}), file=sys.stderr, flush=True),
        )
    finally:
        await telemetry_pool.disconnect()
        await main_pool.disconnect()
    print(json.dumps({"done": totals, "dry_run": args.dry_run}))
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    raise SystemExit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
