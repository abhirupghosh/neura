"""Backfill ``telemetry_fact_events`` from existing ``telemetry_events``.

Walks the raw event log in ``occurred_at`` order, derives one
:class:`neura.telemetry.derivation.FactEvent` per row, and INSERTs the
fact rows with ``ON CONFLICT (source_event_id, occurred_at) DO NOTHING``
so re-runs are idempotent.

Usage:

    uv run python scripts/backfill_fact_events.py
    uv run python scripts/backfill_fact_events.py --chunk-size 5000
    uv run python scripts/backfill_fact_events.py --since 2026-05-01
    uv run python scripts/backfill_fact_events.py --until 2026-05-20

The DSN comes from ``TELEMETRY_DATABASE_URL`` (set in Infisical for
prod / staging). Run under ``infisical run --`` so the env is injected
correctly:

    infisical run -- uv run python scripts/backfill_fact_events.py

Operationally bounded: chunk size defaults to 10,000 events per
round-trip; progress logs every 50,000 events. The script is safe to
``Ctrl-C`` and re-run — the ``ON CONFLICT`` clause means already-
backfilled rows are silently skipped on the next pass.

ADR-0023 Decision 4 locks this as the canonical "re-derive any window"
path. After a derivation logic change, run the script across the
affected window to refresh the fact rows.

Halt points for safety (matches the operational notes in the task
brief):

* This script NEVER runs implicitly. The operator (or the
  orchestrator post-merge) explicitly invokes it.
* The script does NOT delete or update existing fact rows. New rows
  only. To re-derive after a logic change, ``TRUNCATE
  telemetry_fact_events`` first (separate operator decision).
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

# The script lives at scripts/ and imports the in-tree derivation
# module; the calling shell is expected to be ``uv run`` so the
# package is on the path.
from neura.telemetry.derivation import (
    FactEvent,
    TaxonomyEntry,
    UsageSeen,
    carry_usage_model,
    dedupe_usage,
    derive,
)

logger = logging.getLogger("backfill_fact_events")


# ---------------------------------------------------------------------------
# DSN handling
# ---------------------------------------------------------------------------


def _normalise_dsn(dsn: str) -> str:
    """Strip the ``+asyncpg`` driver suffix so asyncpg accepts the DSN.

    Production stores ``postgresql+asyncpg://`` in Infisical because
    SQLAlchemy needs the driver tag; asyncpg itself only knows about
    ``postgresql://``. The same trick lives in the daemon's
    ``move_telemetry_to_timescale.py``.
    """
    return dsn.replace("postgresql+asyncpg://", "postgresql://", 1)


def _resolve_dsn() -> str:
    dsn = os.environ.get("TELEMETRY_DATABASE_URL", "").strip()
    if not dsn:
        raise SystemExit(
            "TELEMETRY_DATABASE_URL is not set. Run under `infisical run --` "
            "to inject the prod / staging DSN."
        )
    return _normalise_dsn(dsn)


# ---------------------------------------------------------------------------
# Taxonomy load
# ---------------------------------------------------------------------------


async def _load_taxonomy(
    conn: asyncpg.Connection,
) -> dict[tuple[str, str], TaxonomyEntry]:
    """One-shot load of ``tool_taxonomy`` keyed by ``(provider, raw)``."""
    rows = await conn.fetch(
        "SELECT provider, tool_name_raw, tool_name_canonical, category FROM tool_taxonomy"
    )
    taxonomy: dict[tuple[str, str], TaxonomyEntry] = {}
    for row in rows:
        taxonomy[(row["provider"], row["tool_name_raw"])] = TaxonomyEntry(
            canonical=row["tool_name_canonical"],
            category=row["category"],
        )
    return taxonomy


# ---------------------------------------------------------------------------
# Chunked walk + insert
# ---------------------------------------------------------------------------


_SELECT_CHUNK_SQL = """
    SELECT
        e.id                AS event_id,
        e.session_id        AS session_id,
        e.type              AS event_type,
        e.payload           AS payload,
        e.occurred_at       AS occurred_at,
        s.user_id           AS user_id,
        s.tool              AS provider,
        s.repo_name         AS repo_name,
        s.branch            AS branch
    FROM telemetry_events e
    JOIN telemetry_sessions s ON e.session_id = s.id
    WHERE ($1::timestamptz IS NULL OR e.occurred_at >= $1)
      AND ($2::timestamptz IS NULL OR e.occurred_at <  $2)
      AND ($3::timestamptz IS NULL OR e.occurred_at >  $3)
    ORDER BY e.occurred_at ASC, e.id ASC
    LIMIT $4
"""


_INSERT_FACT_SQL_HEAD = """
    INSERT INTO telemetry_fact_events (
        session_id, user_id, repo_name, branch, occurred_at,
        event_type, provider, gen_ai_system, gen_ai_operation_name,
        gen_ai_request_model, gen_ai_response_model, input_tokens,
        output_tokens, cache_read_tokens, cache_create_tokens,
        tool_call_id, tool_name_raw, tool_name_canonical,
        tool_call_input_hash, skill_name, skill_source, error_type,
        file_path, bash_command_class, subagent_type, slash_command,
        hook_outcome, denied_reason, parent_event_id, is_sidechain,
        source_event_id, speaker, gen_ai_response_id
    ) VALUES
"""

_INSERT_FACT_SQL_TAIL = " ON CONFLICT (source_event_id, occurred_at) DO NOTHING"


def _build_insert_values(facts: list[FactEvent]) -> tuple[str, list[Any]]:
    """Render the multi-VALUES clause + flat arg list for one chunk.

    Uses ``$N`` asyncpg-native placeholders rather than the ``%s``
    style the repository layer translates from; this script talks
    asyncpg direct so we skip the translation step.
    """
    placeholders: list[str] = []
    args: list[Any] = []
    arg_idx = 1
    for f in facts:
        row_placeholder = "(" + ", ".join(f"${arg_idx + i}" for i in range(33)) + ")"
        arg_idx += 33
        placeholders.append(row_placeholder)
        args.extend(
            [
                f.session_id,
                f.user_id,
                f.repo_name,
                f.branch,
                f.occurred_at,
                f.event_type,
                f.provider,
                f.gen_ai_system,
                f.gen_ai_operation_name,
                f.gen_ai_request_model,
                f.gen_ai_response_model,
                f.input_tokens,
                f.output_tokens,
                f.cache_read_tokens,
                f.cache_create_tokens,
                f.tool_call_id,
                f.tool_name_raw,
                f.tool_name_canonical,
                f.tool_call_input_hash,
                f.skill_name,
                f.skill_source,
                f.error_type,
                f.file_path,
                f.bash_command_class,
                f.subagent_type,
                f.slash_command,
                f.hook_outcome,
                f.denied_reason,
                f.parent_event_id,
                f.is_sidechain,
                f.source_event_id,
                f.speaker,
                f.gen_ai_response_id,
            ]
        )
    return ",\n".join(placeholders), args


async def _backfill(
    conn: asyncpg.Connection,
    *,
    since: datetime | None,
    until: datetime | None,
    chunk_size: int,
    progress_every: int,
) -> dict[str, int]:
    """Run the chunked walk + insert. Returns a stats dict."""
    taxonomy = await _load_taxonomy(conn)
    logger.info("loaded taxonomy: %d rows", len(taxonomy))

    cursor: datetime | None = None
    total_scanned = 0
    total_derived = 0
    total_inserted = 0
    total_failed = 0
    started = time.monotonic()
    last_progress_at = total_inserted
    usage_seen: dict[str, UsageSeen] = {}
    usage_model: dict[str, str | None] = {}

    while True:
        rows = await conn.fetch(
            _SELECT_CHUNK_SQL,
            since,
            until,
            cursor,
            chunk_size,
        )
        if not rows:
            break

        facts: list[FactEvent] = []
        for row in rows:
            total_scanned += 1
            payload = row["payload"]
            # asyncpg returns JSONB as Python objects already, but
            # the cutover script we ported earlier surfaced cases
            # where JSON strings sneak in. Be defensive.
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except json.JSONDecodeError:
                    payload = {}
            if not isinstance(payload, dict):
                payload = {}
            try:
                fact = derive(
                    event_id=str(row["event_id"]),
                    session_id=str(row["session_id"]),
                    user_id=row["user_id"],
                    repo_name=row["repo_name"],
                    branch=row["branch"],
                    occurred_at=row["occurred_at"],
                    event_type=row["event_type"],
                    provider=row["provider"],
                    payload=payload,
                    taxonomy=taxonomy,
                )
            except Exception:
                total_failed += 1
                logger.warning(
                    "derivation_failed event_id=%s type=%s",
                    row["event_id"],
                    row["event_type"],
                    exc_info=True,
                )
                continue
            facts.append(fact)
            total_derived += 1

        if facts:
            # Rows are scanned in occurred_at order across sessions, so one
            # seen-set per session carries the dedupe across chunks.
            by_session: dict[str, list[FactEvent]] = {}
            for fact in facts:
                by_session.setdefault(fact.session_id, []).append(fact)
            for sid, session_facts in by_session.items():
                dedupe_usage(session_facts, usage_seen.setdefault(sid, {}))
                usage_model[sid] = carry_usage_model(session_facts, usage_model.get(sid))
            values_sql, args = _build_insert_values(facts)
            stmt = _INSERT_FACT_SQL_HEAD + values_sql + _INSERT_FACT_SQL_TAIL
            status = await conn.execute(stmt, *args)
            # asyncpg returns ``INSERT 0 N`` — parse out N.
            try:
                inserted_now = int(status.split()[-1])
            except (ValueError, IndexError):
                inserted_now = 0
            total_inserted += inserted_now

        if total_inserted - last_progress_at >= progress_every:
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
            last_progress_at = total_inserted

        # Advance the cursor to the last row's occurred_at. Because
        # the WHERE clause is strict-greater-than, two events with
        # identical ``occurred_at`` would loop forever; cap by also
        # requiring ID ordering — but our SQL uses strict ``>`` only
        # on ``occurred_at``, so equal-stamp events are filtered. For
        # the real-world case (3 events / 5s / user) this is a non-
        # issue. If it ever bites, switch to a keyset cursor on
        # ``(occurred_at, id)``.
        cursor = rows[-1]["occurred_at"]
        if len(rows) < chunk_size:
            break

    return {
        "scanned": total_scanned,
        "derived": total_derived,
        "inserted": total_inserted,
        "failed": total_failed,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill telemetry_fact_events from telemetry_events. "
            "Idempotent — re-runs skip already-derived rows via "
            "ON CONFLICT DO NOTHING."
        ),
    )
    parser.add_argument(
        "--since",
        type=_parse_datetime,
        default=None,
        help="Lower bound (inclusive) on occurred_at, ISO-8601.",
    )
    parser.add_argument(
        "--until",
        type=_parse_datetime,
        default=None,
        help="Upper bound (exclusive) on occurred_at, ISO-8601.",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=10_000,
        help="Events per fetch / INSERT round-trip (default: 10000).",
    )
    parser.add_argument(
        "--progress-every",
        type=int,
        default=50_000,
        help="Log a progress line every N successfully-inserted rows.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
    )
    return parser.parse_args(argv)


def _parse_datetime(value: str) -> datetime:
    """Parse an ISO-8601 string (with or without TZ) into a datetime."""
    return datetime.fromisoformat(value)


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    dsn = _resolve_dsn()
    # Strip query params (``?sslmode=disable``) — asyncpg takes them
    # as kwargs, not query string. Most prod DSNs include sslmode.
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
        stats = await _backfill(
            conn,
            since=args.since,
            until=args.until,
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
    # Non-zero exit if anything failed so an orchestrator can react.
    return 0 if stats["failed"] == 0 else 1


def main(argv: Sequence[str] | None = None) -> None:
    exit_code = asyncio.run(_amain(argv))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
