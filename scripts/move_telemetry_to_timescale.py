"""Move the ``telemetry_*`` rows from the main Neura Postgres to the
dedicated Timescale instance (NEURA-646).

Idempotent: every insert uses ``ON CONFLICT DO NOTHING`` against the
natural-key unique constraints already on the target tables, so a
partial run + retry converges on the same final state. The source rows
are read but never deleted by this script — the main DB's telemetry
tables are dropped in a follow-up migration after the cutover has been
verified in production for a few days.

Usage::

    infisical run -- uv run python scripts/move_telemetry_to_timescale.py
    infisical run -- uv run python scripts/move_telemetry_to_timescale.py --dry-run

``DATABASE_URL`` (source — main Neura Postgres) and
``TELEMETRY_DATABASE_URL`` (target — Timescale) must both resolve. The
script reads source rows in batches of ``--chunk-size`` (default 500)
to keep memory bounded and surface progress for the largest table
(``telemetry_events``). After the move it asserts a row-count match per
table; a mismatch exits non-zero so the cutover orchestrator can stop.

Order of operations matches the FK topology so re-runs at any
intermediate state stay consistent:

1. ``telemetry_devices``  — referenced by ``telemetry_sessions.device_id``
2. ``telemetry_sessions`` — referenced by ``telemetry_events.session_id``
3. ``telemetry_events``   — leaf

Columns are listed explicitly per-table rather than ``SELECT *`` so a
future column added on one side without the other surfaces as a
column-list mismatch at the source query level, not a silent skip.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Iterable
from typing import Any

import asyncpg

# --------------------------------------------------------------------------- #
# Column projections (single source of truth for source SELECT + target INSERT)
# --------------------------------------------------------------------------- #

_DEVICE_COLUMNS = (
    "id",
    "user_id",
    "hostname",
    "os",
    "daemon_version",
    "first_seen_at",
    "last_seen_at",
)

_SESSION_COLUMNS = (
    "id",
    "user_id",
    "device_id",
    "tool",
    "external_session_id",
    "started_at",
    "last_event_at",
    "cwd",
    "repo_owner",
    "repo_name",
    "branch",
    "base_commit",
    "created_at",
)

_EVENT_COLUMNS = (
    "id",
    "session_id",
    "seq",
    "idempotency_key",
    "type",
    "payload",
    "occurred_at",
    "ingested_at",
)


# Conflict targets — match the UNIQUE constraints on the target schema
# (see ``migrations_telemetry/versions/001_initial.py``). PK ``id`` is
# also unique so re-running the move on rows that already landed is a
# no-op even if natural keys somehow drifted.
_DEVICE_CONFLICT = "(user_id, hostname)"
_SESSION_CONFLICT = "(user_id, tool, external_session_id)"
_EVENT_CONFLICT = "(idempotency_key)"


def _placeholders(count: int) -> str:
    return ", ".join(f"${i + 1}" for i in range(count))


def _select_sql(table: str, columns: Iterable[str]) -> str:
    return f"SELECT {', '.join(columns)} FROM {table} ORDER BY id"


def _insert_sql(table: str, columns: Iterable[str], conflict: str) -> str:
    cols = tuple(columns)
    return (
        f"INSERT INTO {table} ({', '.join(cols)}) "
        f"VALUES ({_placeholders(len(cols))}) "
        f"ON CONFLICT {conflict} DO NOTHING"
    )


async def _count(conn: asyncpg.Connection, table: str) -> int:
    val = await conn.fetchval(f"SELECT COUNT(*) FROM {table}")
    return int(val or 0)


async def _move_table(
    *,
    source: asyncpg.Connection,
    target: asyncpg.Connection,
    table: str,
    columns: tuple[str, ...],
    conflict: str,
    chunk_size: int,
    dry_run: bool,
) -> tuple[int, int]:
    """Move all rows from ``source.table`` to ``target.table``.

    Returns ``(source_count, inserted_or_planned)``. In dry-run mode the
    target connection is read-only — ``inserted_or_planned`` is the
    number of rows that *would* be inserted (i.e. not already present
    on the target keyed by PK ``id``).
    """
    src_count = await _count(source, table)
    print(f"[{table}] source rows: {src_count}")
    if src_count == 0:
        return (0, 0)

    insert_sql = _insert_sql(table, columns, conflict)
    select_sql = _select_sql(table, columns)
    target_before = await _count(target, table)
    print(f"[{table}] target rows before: {target_before}")

    moved = 0
    seen = 0
    # asyncpg supports server-side cursors via ``cursor()`` inside a
    # transaction; we use it so we don't have to materialize the full
    # event log in memory.
    async with source.transaction():
        cursor = source.cursor(select_sql, prefetch=chunk_size)
        batch: list[tuple[Any, ...]] = []
        async for row in cursor:
            batch.append(tuple(row[c] for c in columns))
            seen += 1
            if len(batch) >= chunk_size:
                if dry_run:
                    # Probe each row's PK to count would-be-new rows
                    # without writing. Cheap because ``id`` is the PK.
                    moved += await _probe_missing(target, table, batch)
                else:
                    await target.executemany(insert_sql, batch)
                    moved += len(batch)
                batch.clear()
                print(f"[{table}] progress: {seen}/{src_count}")
        if batch:
            if dry_run:
                moved += await _probe_missing(target, table, batch)
            else:
                await target.executemany(insert_sql, batch)
                moved += len(batch)

    target_after = await _count(target, table)
    print(
        f"[{table}] target rows after: {target_after} "
        f"(delta: {target_after - target_before}, processed: {seen}, "
        f"chunk_size={chunk_size}, dry_run={dry_run})"
    )
    return (src_count, moved)


async def _probe_missing(
    conn: asyncpg.Connection,
    table: str,
    batch: list[tuple[Any, ...]],
) -> int:
    """Return how many rows in *batch* are missing from *conn.table*.

    Used in dry-run mode to count would-be-inserts without writing. PK
    column is always the first entry in the projection (see the
    ``_*_COLUMNS`` tuples — ``id`` is index 0).
    """
    ids = [row[0] for row in batch]
    existing = await conn.fetch(
        f"SELECT id FROM {table} WHERE id = ANY($1::uuid[])",
        ids,
    )
    return len(batch) - len(existing)


async def _main(args: argparse.Namespace) -> int:
    source_dsn = os.environ.get("DATABASE_URL", "").strip()
    target_dsn = os.environ.get("TELEMETRY_DATABASE_URL", "").strip()
    if not source_dsn:
        print("DATABASE_URL is not set in the environment.", file=sys.stderr)
        return 2
    if not target_dsn:
        print("TELEMETRY_DATABASE_URL is not set in the environment.", file=sys.stderr)
        return 2

    # asyncpg doesn't accept the ``postgresql+asyncpg`` prefix — strip
    # it back to plain ``postgresql`` if the env var was minted for
    # SQLAlchemy.
    source_dsn = source_dsn.replace("postgresql+asyncpg://", "postgresql://", 1)
    target_dsn = target_dsn.replace("postgresql+asyncpg://", "postgresql://", 1)

    print(f"source DSN: {_redact_dsn(source_dsn)}")
    print(f"target DSN: {_redact_dsn(target_dsn)}")
    print(f"dry_run: {args.dry_run}, chunk_size: {args.chunk_size}")
    print()

    source = await asyncpg.connect(source_dsn)
    target = await asyncpg.connect(target_dsn)
    try:
        summary: list[tuple[str, int, int]] = []
        for table, columns, conflict in (
            ("telemetry_devices", _DEVICE_COLUMNS, _DEVICE_CONFLICT),
            ("telemetry_sessions", _SESSION_COLUMNS, _SESSION_CONFLICT),
            ("telemetry_events", _EVENT_COLUMNS, _EVENT_CONFLICT),
        ):
            src_count, moved = await _move_table(
                source=source,
                target=target,
                table=table,
                columns=columns,
                conflict=conflict,
                chunk_size=args.chunk_size,
                dry_run=args.dry_run,
            )
            summary.append((table, src_count, moved))
            print()

        # Final row-count assertion. In dry-run, we expect target ==
        # source - already_present (which equals moved planned). In
        # apply mode, every source row should now exist on the target.
        print("=" * 60)
        print("Row-count verification")
        print("=" * 60)
        all_ok = True
        for table, src_count, _moved in summary:
            tgt_count = await _count(target, table)
            status = "OK" if tgt_count >= src_count else "MISMATCH"
            if tgt_count < src_count:
                all_ok = False
            print(f"  {table:<22} source={src_count:<8} target={tgt_count:<8} {status}")
        print()
        if args.dry_run:
            print("DRY RUN — no writes performed. Re-run without --dry-run to apply.")
            return 0
        if not all_ok:
            print("FAILED: target row count is less than source for at least one table.")
            return 1
        print("All tables moved successfully.")
        return 0
    finally:
        await source.close()
        await target.close()


def _redact_dsn(dsn: str) -> str:
    """Mask the password component for log lines."""
    if "@" not in dsn or "://" not in dsn:
        return dsn
    scheme, rest = dsn.split("://", 1)
    creds, host = rest.split("@", 1)
    if ":" in creds:
        user, _pw = creds.split(":", 1)
        return f"{scheme}://{user}:***@{host}"
    return dsn


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Probe row counts and report would-be-inserts without writing.",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=500,
        help="Rows per batch insert (default: 500).",
    )
    return parser


if __name__ == "__main__":
    args = _build_parser().parse_args()
    sys.exit(asyncio.run(_main(args)))
