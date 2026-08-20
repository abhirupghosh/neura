"""Backfill ``telemetry_fact_knowledge_touch`` from ``telemetry_events``.

Needed because telemetry Alembic 010–012 never ran in production (head
stayed at 009). Ingest only writes knowledge-touch rows for *new*
events after 011 exists, so historical sessions that already edited
code have empty twin-city graphs.

Idempotent: ``ON CONFLICT (source_event_id, occurred_at, namespace,
locator, action) DO NOTHING``. Safe to Ctrl-C and re-run.

Usage::

    infisical run -- uv run python scripts/backfill_knowledge_touch.py
    infisical run -- uv run python scripts/backfill_knowledge_touch.py --chunk-size 2000
    railway ssh --service neura-api -- python scripts/backfill_knowledge_touch.py

Requires telemetry Alembic head ≥ ``012`` (inject CHECK + table).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

import asyncpg

from neura.telemetry.file_access import extract_knowledge_touches

logger = logging.getLogger("backfill_knowledge_touch")

_REQUIRED_REVISION = "012"
_EVENT_TYPES = (
    "assistant_message",
    "tool_call",
    "event_msg",
    "response_item",
    "patch_apply",
    "exec_command_begin",
    "attachment",
    "session_meta",
    "turn_context",
)
_MAX_PAYLOAD_BYTES = 256 * 1024

_SELECT_CHUNK_SQL = """
    SELECT
        e.id            AS event_id,
        e.session_id    AS session_id,
        e.seq           AS seq,
        e.payload       AS payload,
        e.occurred_at   AS occurred_at,
        s.user_id       AS user_id,
        s.tool          AS provider,
        s.repo_name     AS repo_name,
        s.cwd           AS cwd
    FROM telemetry_events e
    JOIN telemetry_sessions s ON e.session_id = s.id
    WHERE e.type = ANY($1::text[])
      AND pg_column_size(e.payload) < $2
      AND ($3::timestamptz IS NULL OR e.occurred_at >= $3)
      AND ($4::timestamptz IS NULL OR e.occurred_at <  $4)
      AND ($5::timestamptz IS NULL OR e.occurred_at >  $5)
      AND ($6::uuid IS NULL OR e.session_id = $6)
    ORDER BY e.occurred_at ASC, e.id ASC
    LIMIT $7
"""

_INSERT_SQL_HEAD = """
    INSERT INTO telemetry_fact_knowledge_touch (
        source_event_id, session_id, user_id, provider, occurred_at,
        kind, namespace, locator, action, seq, via, from_locator, extras
    ) VALUES
"""
_INSERT_SQL_TAIL = (
    " ON CONFLICT (source_event_id, occurred_at, namespace, locator, action) DO NOTHING"
)


def _normalise_dsn(dsn: str) -> str:
    return dsn.replace("postgresql+asyncpg://", "postgresql://", 1)


def _resolve_dsn() -> str:
    dsn = os.environ.get("TELEMETRY_DATABASE_URL", "").strip()
    if not dsn:
        raise SystemExit(
            "TELEMETRY_DATABASE_URL is not set. Run under `infisical run --` "
            "or `railway ssh --service neura-api`."
        )
    return _normalise_dsn(dsn)


def knowledge_touch_rows_for_event(
    *,
    event_id: str,
    session_id: str,
    user_id: str,
    provider: str,
    repo_name: str | None,
    cwd: str | None,
    seq: int | None,
    occurred_at: datetime,
    payload: dict[str, Any],
) -> list[tuple[Any, ...]]:
    """Pure helper: one raw event → knowledge-touch INSERT tuples."""
    touches = extract_knowledge_touches(
        payload,
        provider=provider,
        repo_name=repo_name,
        cwd=cwd,
    )
    rows: list[tuple[Any, ...]] = []
    for touch in touches:
        if touch.kind not in ("file", "memory") or not touch.locator:
            continue
        extras = json.dumps(touch.extras) if touch.extras else None
        rows.append(
            (
                event_id,
                session_id,
                user_id,
                provider,
                occurred_at,
                touch.kind,
                touch.namespace,
                touch.locator,
                touch.action,
                seq,
                touch.via,
                touch.from_locator,
                extras,
            )
        )
    return rows


def _build_insert(rows: list[tuple[Any, ...]]) -> tuple[str, list[Any]]:
    placeholders: list[str] = []
    args: list[Any] = []
    arg_idx = 1
    for _row in rows:
        placeholders.append("(" + ", ".join(f"${arg_idx + i}" for i in range(13)) + ")")
        arg_idx += 13
        args.extend(_row)
    return _INSERT_SQL_HEAD + ",\n".join(placeholders) + _INSERT_SQL_TAIL, args


async def _require_revision(conn: asyncpg.Connection) -> None:
    row = await conn.fetchrow("SELECT version_num FROM alembic_version")
    version = row["version_num"] if row else None
    if version != _REQUIRED_REVISION:
        raise SystemExit(
            f"telemetry alembic head is {version!r}, need {_REQUIRED_REVISION}. "
            "Run: python -m alembic -c alembic_telemetry.ini upgrade head"
        )


async def _backfill(
    conn: asyncpg.Connection,
    *,
    since: datetime | None,
    until: datetime | None,
    session_id: str | None,
    chunk_size: int,
    progress_every: int,
) -> dict[str, int]:
    cursor: datetime | None = None
    total_scanned = 0
    total_derived = 0
    total_inserted = 0
    total_failed = 0
    started = time.monotonic()
    last_progress_at = 0

    while True:
        rows = await conn.fetch(
            _SELECT_CHUNK_SQL,
            list(_EVENT_TYPES),
            _MAX_PAYLOAD_BYTES,
            since,
            until,
            cursor,
            session_id,
            chunk_size,
        )
        if not rows:
            break

        batch: list[tuple[Any, ...]] = []
        for row in rows:
            total_scanned += 1
            payload = row["payload"]
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except json.JSONDecodeError:
                    payload = {}
            if not isinstance(payload, dict):
                payload = {}
            try:
                batch.extend(
                    knowledge_touch_rows_for_event(
                        event_id=str(row["event_id"]),
                        session_id=str(row["session_id"]),
                        user_id=str(row["user_id"]),
                        provider=str(row["provider"] or ""),
                        repo_name=row["repo_name"],
                        cwd=row["cwd"],
                        seq=row["seq"],
                        occurred_at=row["occurred_at"],
                        payload=payload,
                    )
                )
            except Exception:
                total_failed += 1
                logger.warning(
                    "extract_failed event_id=%s",
                    row["event_id"],
                    exc_info=True,
                )
        total_derived += len(batch)

        if batch:
            stmt, args = _build_insert(batch)
            status = await conn.execute(stmt, *args)
            try:
                inserted_now = int(status.split()[-1])
            except (ValueError, IndexError):
                inserted_now = 0
            total_inserted += inserted_now

        if total_scanned - last_progress_at >= progress_every:
            elapsed = time.monotonic() - started
            rate = total_scanned / elapsed if elapsed > 0 else 0
            logger.info(
                "progress scanned=%d derived=%d inserted=%d failed=%d rate=%.1f/s",
                total_scanned,
                total_derived,
                total_inserted,
                total_failed,
                rate,
            )
            last_progress_at = total_scanned

        cursor = rows[-1]["occurred_at"]
        if len(rows) < chunk_size:
            break

    return {
        "scanned": total_scanned,
        "derived": total_derived,
        "inserted": total_inserted,
        "failed": total_failed,
    }


def _parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill telemetry_fact_knowledge_touch from telemetry_events. "
            "Idempotent — re-runs skip already-derived rows."
        ),
    )
    parser.add_argument("--since", type=_parse_datetime, default=None)
    parser.add_argument("--until", type=_parse_datetime, default=None)
    parser.add_argument(
        "--session-id",
        default=None,
        help="Limit to one telemetry_sessions.id (UUID).",
    )
    parser.add_argument("--chunk-size", type=int, default=2000)
    parser.add_argument("--progress-every", type=int, default=20_000)
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
    )
    return parser.parse_args(argv)


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    dsn = _resolve_dsn()
    parsed = urlparse(dsn)
    bare_dsn = parsed._replace(query="").geturl()
    ssl_arg: bool | str | None
    if "sslmode=disable" in parsed.query or "ssl=disable" in parsed.query:
        ssl_arg = False
    elif (
        "sslmode=require" in parsed.query
        or "ssl=require" in parsed.query
        or (parsed.hostname not in ("localhost", "127.0.0.1", "::1"))
    ):
        ssl_arg = "require"
    else:
        ssl_arg = None

    logger.info("connecting host=%s db=%s", parsed.hostname, parsed.path)
    conn = await asyncpg.connect(bare_dsn, ssl=ssl_arg)
    try:
        await _require_revision(conn)
        stats = await _backfill(
            conn,
            since=args.since,
            until=args.until,
            session_id=args.session_id,
            chunk_size=args.chunk_size,
            progress_every=args.progress_every,
        )
    finally:
        await conn.close()

    logger.info(
        "done scanned=%d derived=%d inserted=%d failed=%d",
        stats["scanned"],
        stats["derived"],
        stats["inserted"],
        stats["failed"],
    )
    return 0 if stats["failed"] == 0 else 1


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
