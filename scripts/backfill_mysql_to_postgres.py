"""Backfill all rows from MySQL → Postgres for the SAI cutover (Phase 4).

Streams every existing MySQL row into Postgres so the production cutover
(Phase 5 — flip ``DATABASE_DIALECT=postgres``) finds all data already in place.

Design contract:

* **Idempotent.** Inserts use ``ON CONFLICT (pk) DO NOTHING`` so a re-run
  silently skips rows already backfilled.
* **Resumable.** ``--resume-from <table>:<id>`` picks up after a crash; tables
  ordered before the resume-table are skipped entirely.
* **FK-ordered.** Tables are copied parents-first using a hand-authored
  topological order matching the Phase 0 audit (A → B → C → D).
* **Sequence-safe.** Each ``BIGSERIAL`` PK table is followed by
  ``setval(pg_get_serial_sequence(...), max(id))`` so the Postgres sequence
  does not collide with backfilled IDs on the first post-cutover INSERT.
* **JSON-aware.** MySQL JSON columns (TEXT-encoded) are sniffed via
  ``information_schema.columns.column_type`` and bound as ``::jsonb`` parameters
  on the Postgres side.
* **Bool-aware.** MySQL ``TINYINT(1)`` columns are coerced to native Python
  ``bool`` so asyncpg maps them to Postgres ``BOOLEAN``.
* **Verifiable.** ``--verify-only`` (and the implicit verification pass at the
  end of a real run) compares ``COUNT(*)`` on both sides and samples 5 random
  rows per table for deep equality.

Usage:
    uv run python scripts/backfill_mysql_to_postgres.py \\
        --mysql-url "mysql+aiomysql://user:pw@host:3306/neura" \\
        --postgres-url "postgresql+asyncpg://user:pw@host:5432/neura?ssl=require" \\
        [--tables agent_sessions,memories] \\
        [--resume-from agent_sessions:12345] \\
        [--batch-size 1000] \\
        [--dry-run] \\
        [--verify-only] \\
        [--checkpoint-path /tmp/backfill_progress.json]

This script is intentionally self-contained — it does NOT import the runtime
``DatabasePool`` or repositories.  It opens its own MySQL (aiomysql) and
Postgres (asyncpg) connections so it can be run from a Railway one-off pod
without booting the full FastAPI app.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

logger = logging.getLogger("backfill")


# ---------------------------------------------------------------------------
# Table dependency order (Phase 0 audit, FK-aware).
# ---------------------------------------------------------------------------

# Parents must appear before children. The categories mirror the Phase 0
# groups in the cutover design doc (A independent → B depends on A →
# C depends on B → D depends on C). Within a group ordering is alphabetical.
TABLE_ORDER: tuple[str, ...] = (
    # Phase A — independent / parent tables.
    "users",
    "agent_sessions",
    "repositories",
    "tasks",
    "skills",
    "tool_definitions",
    "linear_oauth_config",
    "slack_oauth_config",
    "github_app_config",
    # Phase B — depend on A.
    "projects",
    "agent_actions",
    "memories",
    "browser_test_credentials",
    "browser_tests",
    "linear_teams",
    "linear_workflow_states",
    "linear_issues",
    "github_app_installations",
    # Phase C — depend on B.
    "project_members",
    "project_integrations",
    "project_scope_fks",
    "browser_test_runs",
    "user_linear_tokens",
    "user_slack_tokens",
    "user_devin_tokens",
    "user_chatgpt_tokens",
    "user_github_tokens",
    "user_github_installations",
    "workspace_tokens",
    "api_tokens",
    "conversations",
    "artifacts",
    "user_model_reasoning_prefs",
    "meeting_user_preferences",
    "meeting_brief_deliveries",
    # Phase D — depend on C.
    "conversation_messages",
    # Phase E — depend on D (llm_usage_events.message_id FK to conversation_messages.id).
    "llm_usage_events",
    # Phase F — org-brain (Phase 0 schema, migrations 028/029). Independent of
    # Phase A-E so order within F is what matters: entities first (referenced
    # by most), then edges + audit/derivative tables, then queues/personal
    # views. Most are empty in prod today, but `entities`/`edges`/
    # `ingest_events` carry real rows.
    "fact_schema",
    "ingest_events",
    "entities",
    "entities_personal",
    "edges",
    "edges_personal",
    "entity_audit_log",
    "person_identifier",
    "projection_dependency",
    "ambiguous_reference",
    "retrieval_audit_log",
    "redactions",
    "typed_facts",
    "enrich_queue",
    "source_acl_state",
)


# ---------------------------------------------------------------------------
# Adapter protocols — let tests inject in-memory stand-ins.
# ---------------------------------------------------------------------------


class SourceAdapter(Protocol):
    """Read-only MySQL-shaped source."""

    async def table_exists(self, table: str) -> bool: ...
    async def column_types(self, table: str) -> dict[str, str]: ...
    async def primary_key_columns(self, table: str) -> list[str]: ...
    async def fetch_batch(
        self,
        table: str,
        columns: Sequence[str],
        pk_columns: Sequence[str],
        after_pk: Any | None,
        limit: int,
    ) -> list[dict[str, Any]]: ...
    async def count(self, table: str) -> int: ...
    async def sample(self, table: str, pk: str, n: int) -> list[dict[str, Any]]: ...


class TargetAdapter(Protocol):
    """Write-capable Postgres-shaped target."""

    async def table_exists(self, table: str) -> bool: ...
    async def insert_batch(
        self,
        table: str,
        columns: Sequence[str],
        rows: Sequence[dict[str, Any]],
        json_columns: set[str],
        pk_columns: Sequence[str],
    ) -> None: ...
    async def reset_sequence(self, table: str, pk: str) -> None: ...
    async def count(self, table: str) -> int: ...
    async def fetch_by_pk(self, table: str, pk: str, value: Any) -> dict[str, Any] | None: ...


# ---------------------------------------------------------------------------
# Checkpoint state.
# ---------------------------------------------------------------------------


@dataclass
class TableProgress:
    table: str
    started_at: str | None = None
    completed_at: str | None = None
    last_id: int | None = None
    row_count: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class BackfillProgress:
    started_at: str
    completed_at: str | None = None
    tables: dict[str, TableProgress] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "tables": {
                name: {
                    "started_at": p.started_at,
                    "completed_at": p.completed_at,
                    "last_id": p.last_id,
                    "row_count": p.row_count,
                    "errors": p.errors,
                }
                for name, p in self.tables.items()
            },
        }


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


def _write_checkpoint(path: Path, progress: BackfillProgress) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(progress.to_json(), indent=2, sort_keys=True))
    tmp.replace(path)


# ---------------------------------------------------------------------------
# Row mapping helpers.
# ---------------------------------------------------------------------------


_BOOL_MYSQL_TYPES = {"tinyint(1)", "tinyint(1) unsigned"}
_JSON_MYSQL_TYPES = {"json"}


def detect_json_columns(column_types: Mapping[str, str]) -> set[str]:
    """Return the set of column names whose MySQL type is JSON."""
    return {c for c, t in column_types.items() if t.lower() in _JSON_MYSQL_TYPES}


def detect_bool_columns(column_types: Mapping[str, str]) -> set[str]:
    """Return the set of column names whose MySQL type is TINYINT(1)."""
    return {c for c, t in column_types.items() if t.lower() in _BOOL_MYSQL_TYPES}


def coerce_row(
    row: Mapping[str, Any],
    json_columns: set[str],
    bool_columns: set[str],
) -> dict[str, Any]:
    """Map a MySQL row to its Postgres-friendly form.

    - JSON: if the value is a dict/list, serialize via ``json.dumps`` so
      asyncpg's ``::jsonb`` cast receives a text value.  If the value is a
      string we trust it is already JSON-encoded.  ``None`` passes through.
    - TINYINT(1): coerce to native Python ``bool``.
    - DATETIME: pass through unchanged (asyncpg handles naive datetimes).
    """
    out: dict[str, Any] = {}
    for key, value in row.items():
        if value is None:
            out[key] = None
            continue
        if key in json_columns:
            if isinstance(value, (dict, list)):
                value = json.dumps(value)
            elif isinstance(value, bytes):
                value = value.decode("utf-8", errors="replace")
            # Strip both literal NUL bytes and JSON-encoded ``
            # escapes — Postgres JSONB rejects both at cast time even
            # though MySQL JSON happily stores them.
            if isinstance(value, str) and ("\x00" in value or "\\u0000" in value):
                value = value.replace("\x00", "").replace("\\u0000", "")
            out[key] = value
            continue
        if key in bool_columns:
            out[key] = bool(value)
            continue
        # Postgres TEXT/VARCHAR cannot store NUL bytes (\x00) — MySQL accepts
        # them silently. Strip them so the row round-trips; if the original
        # source needed binary nulls it should have used BYTEA already.
        if isinstance(value, str) and "\x00" in value:
            value = value.replace("\x00", "")
        elif isinstance(value, bytes) and b"\x00" in value and key not in json_columns:
            # JSON columns sometimes arrive as bytes from aiomysql; preserve
            # NULs there (they're part of the literal text and JSONB will reject
            # them on cast — but that's the source's problem, not ours).
            pass
        out[key] = value
    return out


# ---------------------------------------------------------------------------
# Resume parsing.
# ---------------------------------------------------------------------------


def parse_resume(arg: str | None) -> tuple[str, int] | None:
    """Parse ``--resume-from table:id`` into ``(table, id)``."""
    if not arg:
        return None
    if ":" not in arg:
        raise SystemExit(f"--resume-from must be 'table:id', got {arg!r}")
    table, raw_id = arg.split(":", 1)
    try:
        return table.strip(), int(raw_id)
    except ValueError as exc:
        raise SystemExit(f"--resume-from id must be an integer, got {raw_id!r}") from exc


def filter_table_order(
    tables: Iterable[str],
    only: Sequence[str] | None,
    resume: tuple[str, int] | None,
) -> list[str]:
    """Filter ``TABLE_ORDER`` to the subset to process this run.

    - ``only`` (--tables a,b,c) intersects against the canonical order.
    - ``resume`` skips every table strictly before ``resume[0]``.
    """
    order = list(tables)
    if resume is not None:
        target = resume[0]
        if target not in order:
            raise SystemExit(f"--resume-from table {target!r} not in TABLE_ORDER")
        idx = order.index(target)
        order = order[idx:]
    if only:
        wanted = set(only)
        order = [t for t in order if t in wanted]
    return order


# ---------------------------------------------------------------------------
# Core backfill loop.
# ---------------------------------------------------------------------------


@dataclass
class BackfillOptions:
    batch_size: int = 1000
    dry_run: bool = False
    verify_only: bool = False
    sample_size: int = 5


async def backfill_table(
    table: str,
    source: SourceAdapter,
    target: TargetAdapter,
    options: BackfillOptions,
    resume_after: int | None,
    progress: TableProgress,
) -> None:
    """Stream ``table`` from *source* to *target* in batches.

    PK strategy is reflected per-table from MySQL's
    ``information_schema.key_column_usage``:

    * **Single-column PK (integer or string)** — keyset-paginated by the PK
      column.  Integer PKs support crash-resume via ``--resume-from``; string
      (UUID) PKs are scanned in a single pass and never persist ``last_id``.
    * **Composite PK** — full single-pass scan, no pagination.  Idempotency
      still holds via ``ON CONFLICT (<pk_cols>) DO NOTHING`` on the insert.
    * **No PK** — skipped with a warning.
    """
    if not await source.table_exists(table):
        logger.info("skip %s: not present on source", table)
        return
    if not await target.table_exists(table):
        logger.info("skip %s: not present on target", table)
        return

    pk_columns = await source.primary_key_columns(table)
    if not pk_columns:
        logger.warning("skip %s: no primary key", table)
        return

    column_types = await source.column_types(table)
    columns = list(column_types.keys())
    json_cols = detect_json_columns(column_types)
    bool_cols = detect_bool_columns(column_types)

    progress.started_at = _utcnow()
    composite_pk = len(pk_columns) > 1
    paginate = not composite_pk
    after: Any | None = resume_after if (paginate and resume_after is not None) else None
    while True:
        batch = await source.fetch_batch(table, columns, pk_columns, after, options.batch_size)
        if not batch:
            break
        coerced = [coerce_row(row, json_cols, bool_cols) for row in batch]
        if options.dry_run:
            logger.info("dry-run: would insert %d rows into %s", len(coerced), table)
        else:
            await target.insert_batch(table, columns, coerced, json_cols, pk_columns)
        progress.row_count += len(coerced)
        if not paginate:
            # Composite PK: we always do a single-pass scan, no resume.
            progress.last_id = None
            break
        last = coerced[-1].get(pk_columns[0])
        if isinstance(last, int):
            after = last
            progress.last_id = last
        else:
            # Non-integer single-column PK (UUID/string) — pagination uses
            # lexicographic ordering on the string PK, but we don't persist
            # a numeric ``last_id`` to the checkpoint.
            after = last
            progress.last_id = None
        if len(batch) < options.batch_size:
            break

    if not options.dry_run and not composite_pk:
        # Sequence reset is only meaningful for integer PKs; reset_sequence
        # is itself a no-op when pg_get_serial_sequence returns NULL (UUID
        # PK or no sequence attached).
        await target.reset_sequence(table, pk_columns[0])
    progress.completed_at = _utcnow()


async def verify_table(
    table: str,
    source: SourceAdapter,
    target: TargetAdapter,
    sample_size: int,
    pk_column: str | None = None,
) -> list[str]:
    """Verify counts + sample-row parity. Returns a list of error strings.

    If ``pk_column`` is None we reflect the PK from the source; if the table
    has a composite PK we only sample-verify by the first PK column (good
    enough for spot-check parity — full equality is still checked on every
    row of the sample).
    """
    errors: list[str] = []
    if not await source.table_exists(table) or not await target.table_exists(table):
        return errors
    src_count = await source.count(table)
    tgt_count = await target.count(table)
    if src_count != tgt_count:
        errors.append(f"{table}: mysql={src_count} postgres={tgt_count}")
        return errors
    if pk_column is None:
        pk_columns = await source.primary_key_columns(table)
        if not pk_columns:
            return errors  # No PK — count parity is the best we can do.
        pk_column = pk_columns[0]
    samples = await source.sample(table, pk_column, sample_size)
    for row in samples:
        pk_value = row.get(pk_column)
        if pk_value is None:
            continue
        found = await target.fetch_by_pk(table, pk_column, pk_value)
        if found is None:
            errors.append(f"{table}: pk={pk_value!r} present on mysql, missing on postgres")
            continue
        for column, mysql_value in row.items():
            pg_value = found.get(column)
            if not _values_equal(mysql_value, pg_value):
                errors.append(
                    f"{table}: pk={pk_value!r} column={column} "
                    f"mysql={mysql_value!r} postgres={pg_value!r}"
                )
                break
    return errors


def _values_equal(a: Any, b: Any) -> bool:
    """Loose equality that tolerates JSON-text-vs-dict drift."""
    if a == b:
        return True
    if isinstance(a, str) and isinstance(b, (dict, list)):
        try:
            return json.loads(a) == b
        except (ValueError, TypeError):
            return False
    if isinstance(b, str) and isinstance(a, (dict, list)):
        try:
            return json.loads(b) == a
        except (ValueError, TypeError):
            return False
    return False


async def run_backfill(
    source: SourceAdapter,
    target: TargetAdapter,
    tables: Sequence[str],
    options: BackfillOptions,
    checkpoint_path: Path | None,
    resume: tuple[str, int] | None = None,
) -> BackfillProgress:
    """Top-level orchestrator. Returns the final progress record."""
    progress = BackfillProgress(started_at=_utcnow())
    try:
        for table in tables:
            tprog = TableProgress(table=table)
            progress.tables[table] = tprog
            resume_after = resume[1] if resume and resume[0] == table else None
            try:
                if not options.verify_only:
                    await backfill_table(table, source, target, options, resume_after, tprog)
            except Exception as exc:  # pragma: no cover - surfaced via checkpoint
                tprog.errors.append(repr(exc))
                if checkpoint_path is not None:
                    _write_checkpoint(checkpoint_path, progress)
                raise
            if checkpoint_path is not None:
                _write_checkpoint(checkpoint_path, progress)
        # Verification pass.
        for table in tables:
            errs = await verify_table(table, source, target, options.sample_size)
            if errs:
                progress.tables[table].errors.extend(errs)
        progress.completed_at = _utcnow()
        if checkpoint_path is not None:
            _write_checkpoint(checkpoint_path, progress)
        return progress
    finally:
        if checkpoint_path is not None and progress.completed_at is None:
            _write_checkpoint(checkpoint_path, progress)


# ---------------------------------------------------------------------------
# Live adapters (aiomysql + asyncpg). Imported lazily so unit tests can
# exercise the orchestrator without the drivers being present.
# ---------------------------------------------------------------------------


def _strip_sqlalchemy_prefix(url: str) -> str:
    """Strip ``mysql+aiomysql://`` / ``postgresql+asyncpg://`` to raw DSN."""
    if "+" in url.split("://", 1)[0]:
        scheme, rest = url.split("://", 1)
        base = scheme.split("+", 1)[0]
        return f"{base}://{rest}"
    return url


class _LiveMysqlSource:
    """aiomysql-backed :class:`SourceAdapter` for production runs."""

    def __init__(self, url: str) -> None:
        parsed = urlparse(_strip_sqlalchemy_prefix(url))
        self._kwargs = {
            "host": parsed.hostname,
            "port": parsed.port or 3306,
            "user": parsed.username,
            "password": parsed.password or "",
            "db": (parsed.path or "/").lstrip("/"),
            "autocommit": True,
        }
        self._database = self._kwargs["db"]
        self._pool: Any | None = None

    async def connect(self) -> None:
        import aiomysql  # noqa: PLC0415

        self._pool = await aiomysql.create_pool(**self._kwargs)

    async def close(self) -> None:
        if self._pool is not None:
            self._pool.close()
            await self._pool.wait_closed()

    async def _fetch(self, query: str, args: Sequence[Any] = ()) -> list[dict[str, Any]]:
        import aiomysql  # noqa: PLC0415

        assert self._pool is not None, "call connect() first"
        async with self._pool.acquire() as conn, conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(query, args)
            return list(await cur.fetchall())

    async def table_exists(self, table: str) -> bool:
        rows = await self._fetch(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema=%s AND table_name=%s LIMIT 1",
            (self._database, table),
        )
        return bool(rows)

    async def column_types(self, table: str) -> dict[str, str]:
        # MySQL 8 returns information_schema column names uppercased; alias to
        # lowercase explicitly so dict access is portable across MySQL versions
        # and aiomysql cursor classes.
        rows = await self._fetch(
            "SELECT column_name AS col_name, column_type AS col_type "
            "FROM information_schema.columns "
            "WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position",
            (self._database, table),
        )
        return {r["col_name"]: r["col_type"] for r in rows}

    async def primary_key_columns(self, table: str) -> list[str]:
        """Return PK columns in ordinal_position order; empty if no PK.

        The ``AS col_name`` alias mirrors the fix applied to ``column_types``
        during the Phase 5 ops run — MySQL 8 returns information_schema
        column names uppercased depending on the cursor configuration, so
        explicit aliasing is what keeps dict access portable.
        """
        rows = await self._fetch(
            "SELECT column_name AS col_name FROM information_schema.key_column_usage "
            "WHERE table_schema=%s AND table_name=%s AND constraint_name='PRIMARY' "
            "ORDER BY ordinal_position",
            (self._database, table),
        )
        return [r["col_name"] for r in rows]

    async def fetch_batch(
        self,
        table: str,
        columns: Sequence[str],
        pk_columns: Sequence[str],
        after_pk: Any | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        cols = ", ".join(f"`{c}`" for c in columns)
        if len(pk_columns) != 1:
            # Composite PK — single-pass full scan with no LIMIT.  The Phase
            # 0 audit identified composite-PK tables as <200 rows
            # (project_members, meeting_user_preferences, meeting_brief_deliveries),
            # so streaming them all in one round-trip is safe.  The loop in
            # ``backfill_table`` breaks immediately after this single fetch
            # because ``paginate`` is False.
            order_by = ", ".join(f"`{c}`" for c in pk_columns)
            query = f"SELECT {cols} FROM `{table}` ORDER BY {order_by}"
            return await self._fetch(query)
        pk = pk_columns[0]
        if after_pk is None:
            query = f"SELECT {cols} FROM `{table}` ORDER BY `{pk}` LIMIT %s"
            return await self._fetch(query, (limit,))
        query = f"SELECT {cols} FROM `{table}` WHERE `{pk}` > %s ORDER BY `{pk}` LIMIT %s"
        return await self._fetch(query, (after_pk, limit))

    async def count(self, table: str) -> int:
        rows = await self._fetch(f"SELECT COUNT(*) AS c FROM `{table}`")
        return int(rows[0]["c"])

    async def sample(self, table: str, pk: str, n: int) -> list[dict[str, Any]]:
        return await self._fetch(f"SELECT * FROM `{table}` ORDER BY RAND() LIMIT %s", (n,))


class _LivePostgresTarget:
    """asyncpg-backed :class:`TargetAdapter` for production runs."""

    def __init__(self, url: str) -> None:
        self._dsn = _strip_sqlalchemy_prefix(url)
        self._pool: Any | None = None

    async def connect(self) -> None:
        import asyncpg  # noqa: PLC0415

        self._pool = await asyncpg.create_pool(self._dsn)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()

    async def table_exists(self, table: str) -> bool:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema='public' AND table_name=$1 LIMIT 1",
                table,
            )
        return row is not None

    async def insert_batch(
        self,
        table: str,
        columns: Sequence[str],
        rows: Sequence[dict[str, Any]],
        json_columns: set[str],
        pk_columns: Sequence[str],
    ) -> None:
        assert self._pool is not None
        if not rows:
            return
        placeholders = ", ".join(
            f"${i + 1}::jsonb" if col in json_columns else f"${i + 1}"
            for i, col in enumerate(columns)
        )
        quoted_cols = ", ".join(f'"{c}"' for c in columns)
        conflict_target = ", ".join(f'"{c}"' for c in pk_columns)
        sql = (
            f'INSERT INTO "{table}" ({quoted_cols}) VALUES ({placeholders}) '
            f"ON CONFLICT ({conflict_target}) DO NOTHING"
        )
        records = [tuple(row.get(c) for c in columns) for row in rows]
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.executemany(sql, records)

    async def reset_sequence(self, table: str, pk: str) -> None:
        """Reset the bigserial sequence for ``table.pk`` to max(pk).

        No-ops cleanly when:

        * ``pg_get_serial_sequence`` returns NULL (UUID PK or no attached
          sequence — typical for string-PK tables like ``projects``).
        * The table is empty.
        """
        assert self._pool is not None
        sql = (
            "SELECT setval(pg_get_serial_sequence($1, $2),"
            '              GREATEST(1, COALESCE((SELECT MAX("' + pk + '") '
            f'FROM "{table}"), 1)),'
            "              true)"
        )
        async with self._pool.acquire() as conn:
            seq = await conn.fetchval("SELECT pg_get_serial_sequence($1, $2)", table, pk)
            if seq is None:
                return  # UUID PK or no sequence — nothing to reset.
            await conn.execute(sql, table, pk)

    async def count(self, table: str) -> int:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            return int(await conn.fetchval(f'SELECT COUNT(*) FROM "{table}"'))

    async def fetch_by_pk(self, table: str, pk: str, value: Any) -> dict[str, Any] | None:
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(f'SELECT * FROM "{table}" WHERE "{pk}" = $1', value)
        return dict(row) if row else None


# ---------------------------------------------------------------------------
# CLI.
# ---------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Backfill all MySQL rows into Postgres for the cutover.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--mysql-url",
        default=os.environ.get("MYSQL_URL"),
        help="MySQL DSN (default: $MYSQL_URL).",
    )
    parser.add_argument(
        "--postgres-url",
        default=os.environ.get("POSTGRES_URL"),
        help="Postgres DSN (default: $POSTGRES_URL).",
    )
    parser.add_argument(
        "--tables",
        default="",
        help="Comma-separated subset of tables to copy. Default: all.",
    )
    parser.add_argument(
        "--resume-from",
        default=None,
        help="Resume after a crash. Format 'table:id' — copy continues at "
        "id > <id> for <table>, and tables before it are skipped.",
    )
    parser.add_argument("--batch-size", type=int, default=1000)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Skip writes; just compare row counts + 5 random samples per table.",
    )
    parser.add_argument(
        "--checkpoint-path",
        default="/tmp/backfill_progress.json",
        type=Path,
    )
    parser.add_argument(
        "--list-tables",
        action="store_true",
        help="Print the dependency-ordered table list and exit.",
    )
    return parser.parse_args(argv)


async def _main_async(args: argparse.Namespace) -> int:
    only = [t.strip() for t in args.tables.split(",") if t.strip()] if args.tables else None
    resume = parse_resume(args.resume_from)
    ordered = filter_table_order(TABLE_ORDER, only, resume)

    if args.list_tables:
        for t in ordered:
            print(t)
        return 0

    if not args.mysql_url or not args.postgres_url:
        print(
            "ERROR: --mysql-url and --postgres-url (or $MYSQL_URL / $POSTGRES_URL) are required.",
            file=sys.stderr,
        )
        return 2

    source = _LiveMysqlSource(args.mysql_url)
    target = _LivePostgresTarget(args.postgres_url)
    await source.connect()
    await target.connect()
    try:
        options = BackfillOptions(
            batch_size=args.batch_size,
            dry_run=args.dry_run,
            verify_only=args.verify_only,
        )
        progress = await run_backfill(
            source=source,
            target=target,
            tables=ordered,
            options=options,
            checkpoint_path=args.checkpoint_path,
            resume=resume,
        )
    finally:
        await source.close()
        await target.close()

    total_errors = sum(len(p.errors) for p in progress.tables.values())
    total_rows = sum(p.row_count for p in progress.tables.values())
    print(
        f"backfill finished: tables={len(progress.tables)} rows={total_rows} errors={total_errors}"
    )
    return 1 if total_errors else 0


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = _parse_args(argv)
    return asyncio.run(_main_async(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
