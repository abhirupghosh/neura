"""Backfill source events into the org-brain ingest queue."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from neura.config import get_settings
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.outlook.calendar_backfill import (
    OutlookCalendarBackfillRunner,
    OutlookCalendarBackfillWindow,
    OutlookCalendarGraphBackfillClient,
)
from neura.outlook_mailbox.backfill import (
    OutlookMailboxBackfillPartition,
    OutlookMailboxBackfillRunner,
    OutlookMailboxGraphBackfillClient,
)
from neura.teams.backfill import (
    TeamsBackfillPartition,
    TeamsBackfillRunner,
    TeamsGraphBackfillClient,
)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        choices=("teams", "outlook", "outlook_calendar", "outlook_mailbox"),
        required=True,
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--tenant-id", default=DEFAULT_TENANT_ID)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--chat-id")
    parser.add_argument("--team-id")
    parser.add_argument("--channel-id")
    parser.add_argument("--user-id", default="me")
    parser.add_argument("--window-days", type=int, default=90)
    parser.add_argument("--start-at")
    parser.add_argument("--end-at")
    parser.add_argument("--now")
    parser.add_argument("--full-history", action="store_true")
    parser.add_argument("--access-token-env", default="TEAMS_GRAPH_ACCESS_TOKEN")
    args = parser.parse_args(argv)

    result = asyncio.run(_run(args))
    print(json.dumps(result, sort_keys=True))


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    if args.source in ("outlook", "outlook_calendar"):
        return await _run_outlook_calendar(args)
    if args.source == "outlook_mailbox":
        return await _run_outlook_mailbox(args)
    return await _run_teams(args)


async def _run_teams(args: argparse.Namespace) -> dict[str, Any]:
    partitions = _teams_partitions_from_args(args)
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


async def _run_outlook_calendar(args: argparse.Namespace) -> dict[str, Any]:
    window = _outlook_calendar_window_from_args(args)
    token_env = (
        "OUTLOOK_GRAPH_ACCESS_TOKEN"
        if args.access_token_env == "TEAMS_GRAPH_ACCESS_TOKEN"
        else args.access_token_env
    )
    token = os.environ.get(token_env, "")
    if not token:
        if args.dry_run and args.user_id == "me":
            explicit_start = _parse_datetime(args.start_at)
            explicit_end = _parse_datetime(args.end_at)
            summary = {
                "source": "outlook_calendar",
                "dry_run": True,
                "user_id": window.user_id,
                "full_history": window.full_history,
                "window_days": window.window_days,
                "window_start": _format_datetime(explicit_start),
                "window_end": _format_datetime(explicit_end),
                "fetched_events": 0,
                "enqueued_events": 0,
                "event_ids": [],
                "note": "no token supplied",
            }
            return summary
        raise SystemExit(f"{token_env} must be set for Outlook Calendar backfill")

    client = OutlookCalendarGraphBackfillClient(access_token=token)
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

        runner = OutlookCalendarBackfillRunner(client, repository, tenant_id=args.tenant_id)
        summary = await runner.run(window, dry_run=args.dry_run, limit=args.limit)
        return summary.to_dict()
    finally:
        await client.aclose()
        if ctx is not None and ctx.db_pool is not None:
            await ctx.db_pool.disconnect()


async def _run_outlook_mailbox(args: argparse.Namespace) -> dict[str, Any]:
    token_env = (
        "OUTLOOK_GRAPH_ACCESS_TOKEN"
        if args.access_token_env == "TEAMS_GRAPH_ACCESS_TOKEN"
        else args.access_token_env
    )
    token = os.environ.get(token_env, "")
    partition = OutlookMailboxBackfillPartition(mailbox_user_id=args.user_id)
    received_since = _parse_datetime(args.start_at)
    now = _parse_datetime(args.now) or datetime.now(UTC)
    if not token:
        if args.dry_run and args.user_id == "me":
            window_start = received_since or (now - timedelta(days=args.window_days))
            summary = {
                "source": "outlook_mailbox",
                "dry_run": True,
                "full_mailbox": args.full_history,
                "partitions": 1,
                "fetched_events": 0,
                "enqueued_events": 0,
                "received_since": _format_datetime(window_start),
                "event_ids": [],
                "note": "no token supplied",
            }
            return summary
        raise SystemExit(f"{token_env} must be set for Outlook Mailbox backfill")

    client = OutlookMailboxGraphBackfillClient(access_token=token)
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

        runner = OutlookMailboxBackfillRunner(
            client,
            repository,
            tenant_id=args.tenant_id,
            now_fn=lambda: now,
        )
        summary = await runner.run(
            (partition,),
            dry_run=args.dry_run,
            limit=args.limit,
            full_mailbox=args.full_history,
            received_since=received_since,
        )
        return summary.to_dict()
    finally:
        await client.aclose()
        if ctx is not None and ctx.db_pool is not None:
            await ctx.db_pool.disconnect()


def _teams_partitions_from_args(args: argparse.Namespace) -> list[TeamsBackfillPartition]:
    if args.chat_id:
        return [TeamsBackfillPartition(chat_id=args.chat_id)]
    if args.team_id or args.channel_id:
        return [TeamsBackfillPartition(team_id=args.team_id, channel_id=args.channel_id)]
    return []


def _outlook_calendar_window_from_args(args: argparse.Namespace) -> OutlookCalendarBackfillWindow:
    return OutlookCalendarBackfillWindow(
        user_id=args.user_id,
        window_days=args.window_days,
        full_history=args.full_history,
        start_at=_parse_datetime(args.start_at),
        end_at=_parse_datetime(args.end_at),
        now=_parse_datetime(args.now) or datetime.now(UTC),
    )


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _format_datetime(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    main()
