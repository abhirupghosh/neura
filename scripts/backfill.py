"""Backfill source events into the org-brain ingest queue."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections.abc import Sequence
from typing import Any

from neura.config import get_settings
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.teams.backfill import (
    TeamsBackfillPartition,
    TeamsBackfillRunner,
    TeamsGraphBackfillClient,
)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("teams",), required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--tenant-id", default=DEFAULT_TENANT_ID)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--chat-id")
    parser.add_argument("--team-id")
    parser.add_argument("--channel-id")
    parser.add_argument("--access-token-env", default="TEAMS_GRAPH_ACCESS_TOKEN")
    args = parser.parse_args(argv)

    result = asyncio.run(_run(args))
    print(json.dumps(result, sort_keys=True))


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    partitions = _partitions_from_args(args)
    token = os.environ.get(args.access_token_env, "")
    if not token:
        if args.dry_run and not partitions:
            return {
                "source": "teams",
                "dry_run": True,
                "partitions": 0,
                "fetched_events": 0,
                "enqueued_events": 0,
                "event_ids": [],
                "note": "no token or partitions supplied",
            }
        raise SystemExit(f"{args.access_token_env} must be set for Teams backfill")

    client = TeamsGraphBackfillClient(access_token=token)
    repository = None
    ctx = None
    try:
        if not args.dry_run:
            from neura.bootstrap import create_app_context
            from neura.ingest.repository import IngestEventRepository

            settings = get_settings()
            ctx = create_app_context(settings)
            if ctx.db_pool is None:
                raise SystemExit("database pool is required for non-dry-run backfill")
            await ctx.db_pool.connect()
            repository = ctx.ingest_event_repo or IngestEventRepository(ctx.db_pool)

        runner = TeamsBackfillRunner(client, repository, tenant_id=args.tenant_id)
        summary = await runner.run(partitions, dry_run=args.dry_run, limit=args.limit)
        return summary.to_dict()
    finally:
        await client.aclose()
        if ctx is not None and ctx.db_pool is not None:
            await ctx.db_pool.disconnect()


def _partitions_from_args(args: argparse.Namespace) -> list[TeamsBackfillPartition]:
    if args.chat_id:
        return [TeamsBackfillPartition(chat_id=args.chat_id)]
    if args.team_id or args.channel_id:
        return [TeamsBackfillPartition(team_id=args.team_id, channel_id=args.channel_id)]
    return []


if __name__ == "__main__":
    main()
