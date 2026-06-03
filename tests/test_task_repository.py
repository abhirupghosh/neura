"""Unit tests for :class:`neura.db.repositories.tasks.TaskRepository`.

These tests are deterministic and do not require a running database.
Each test instantiates an :class:`_InMemoryTasksPool` — a tiny
asyncpg-compatible pool that implements just enough of the SQL surface
we use (``INSERT INTO tasks``, ``SELECT * FROM tasks WHERE …``, the
``UPDATE`` variant we issue, ``DELETE``, the ``COUNT(*)`` variant, the
LIMIT/OFFSET list path, and the Postgres ``ON CONFLICT (...) DO UPDATE
SET col = EXCLUDED.col`` upsert) so we can assert behavioural contracts
(pagination math, whitelist enforcement, sync-state idempotency) without
a network round-trip.

The fake declares ``dialect = "postgres"`` so the Postgres-only invariant
in :mod:`neura.db.sql_dialect` is honoured. SQL coming in may use either
``%s`` placeholders (the form most repo methods write at the call site,
which the production pool translates to ``$N`` before sending to asyncpg)
or ``$N`` placeholders (emitted directly by :func:`upsert_sql`). The fake
normalises both styles to ``%s`` before its narrow SQL parsers run, which
keeps the parsing logic agnostic to which half of the pipeline produced
the query.

A real-Postgres e2e for the migration shape lives at the alembic gate;
the behaviour of this repo is what we exercise here.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from neura.db.repositories.tasks import TaskRepository

# ---------------------------------------------------------------------------
# In-memory Postgres-compatible fake
# ---------------------------------------------------------------------------

_DOLLAR_N_RE = re.compile(r"\$\d+")


def _normalise_placeholders(sql: str) -> str:
    """Collapse asyncpg-style ``$N`` placeholders to ``%s``.

    The repository writes most SQL with ``%s`` and lets the production
    pool re-number into ``$N`` before sending to asyncpg. The upsert
    helper :func:`neura.db.sql_dialect.upsert_sql` skips that step and
    emits ``$N`` directly. The fake's parsers only need to recognise one
    style, so we rewrite ``$N`` back to ``%s`` here. Positional args are
    already in the order the repo passed them — that ordering is preserved
    by the rewrite because both styles are positional.
    """
    return _DOLLAR_N_RE.sub("%s", sql)


class _InMemoryTasksPool:
    """In-memory stand-in for :class:`neura.db.connection.DatabasePool`.

    Implements ``execute(query, args)`` against an in-memory list of
    dict rows representing the ``tasks`` table. SQL parsing is
    deliberately narrow — it supports only the statements TaskRepository
    actually emits. If the repo grows new shapes, extend the handler set
    below.
    """

    dialect = "postgres"

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.pool = object()  # truthy, mimics asyncpg.Pool reference

    async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
        sql = _normalise_placeholders(query.strip())
        upper = sql.upper()
        if upper.startswith("INSERT INTO TASKS"):
            return self._insert(sql, args)
        if upper.startswith("SELECT COUNT(*)"):
            return self._count(sql, args)
        if upper.startswith("SELECT * FROM TASKS"):
            return self._select(sql, args)
        if upper.startswith("UPDATE TASKS"):
            return self._update(sql, args)
        if upper.startswith("DELETE FROM TASKS"):
            return self._delete(sql, args)
        raise NotImplementedError(f"Fake pool cannot handle SQL: {sql!r}")

    # --- INSERT --------------------------------------------------------

    def _insert(self, sql: str, args: tuple) -> list[dict[str, Any]]:
        # Detect Postgres upsert (ON CONFLICT (...) DO UPDATE / DO NOTHING)
        # and split off the conflict tail — we only need to know which
        # columns the INSERT writes plus the conflict target; on conflict
        # we re-route to update.
        upsert = False
        conflict_cols: list[str] = []
        upper = sql.upper()
        if "ON CONFLICT" in upper:
            upsert = True
            head, tail = sql.split("ON CONFLICT", 1)
            sql_insert = head
            # Parse the conflict target: ``(col1, col2, ...)`` immediately
            # after ``ON CONFLICT``. Identifiers may be quoted with
            # double quotes for reserved words.
            conflict_match = re.match(r"\s*\((?P<cols>[^)]+)\)", tail)
            if conflict_match:
                conflict_cols = [
                    c.strip().strip('"') for c in conflict_match.group("cols").split(",")
                ]
        else:
            sql_insert = sql

        match = re.match(
            r"INSERT INTO tasks \((?P<cols>[^)]+)\) VALUES \((?P<vals>[^)]+)\)",
            sql_insert,
            re.IGNORECASE,
        )
        if not match:
            raise NotImplementedError(f"Cannot parse INSERT: {sql_insert!r}")
        cols = [c.strip().strip('"') for c in match.group("cols").split(",")]
        if len(cols) != len(args):
            raise AssertionError(f"INSERT column/arg mismatch: cols={cols} args={args}")
        row = dict(zip(cols, args, strict=True))
        row.setdefault("created_at", datetime.now(UTC))
        row.setdefault("updated_at", datetime.now(UTC))

        if upsert and conflict_cols:
            # Look for an existing row matching the conflict target on all
            # specified columns. Mirrors Postgres ``ON CONFLICT (cols)``
            # unique-constraint semantics.
            existing = next(
                (r for r in self.rows if all(r.get(c) == row.get(c) for c in conflict_cols)),
                None,
            )
            if existing is not None:
                for key, value in row.items():
                    if key == "id":
                        # ``id`` is part of the INSERT cols but is not in
                        # the update set on conflict — preserve the
                        # existing row id, the repo does the same.
                        continue
                    existing[key] = value
                existing["updated_at"] = datetime.now(UTC)
                return []
        self.rows.append(row)
        return []

    # --- SELECT * ------------------------------------------------------

    def _select(self, sql: str, args: tuple) -> list[dict[str, Any]]:
        filtered = self._apply_where(sql, args)
        if "ORDER BY CREATED_AT DESC" in sql.upper():
            filtered = sorted(
                filtered,
                key=lambda r: r.get("created_at") or datetime.min,
                reverse=True,
            )
        limit = self._extract_int(sql, r"LIMIT\s+%s")
        offset = self._extract_int(sql, r"OFFSET\s+%s")
        # ``args`` packs filter args + limit + offset (when present);
        # _apply_where already consumed the filter args, but we still
        # need to slice off the trailing limit/offset values.
        if limit is not None and offset is not None:
            page_size = args[-2]
            start = args[-1]
            filtered = filtered[start : start + page_size]
        return [dict(r) for r in filtered]

    # --- COUNT(*) ------------------------------------------------------

    def _count(self, sql: str, args: tuple) -> list[dict[str, Any]]:
        filtered = self._apply_where(sql, args)
        # COUNT returns either ``c`` or ``total`` depending on caller —
        # both names appear in this repo.
        alias = "c" if " AS c " in sql or sql.endswith(" AS c") else "total"
        if " AS C " in sql.upper() or sql.upper().endswith(" AS C"):
            alias = "c"
        return [{alias: len(filtered)}]

    # --- UPDATE --------------------------------------------------------

    def _update(self, sql: str, args: tuple) -> list[dict[str, Any]]:
        # Match all "<col> = %s" SET fragments up to the WHERE clause.
        head, _, _ = sql.partition("WHERE")
        set_clause = head.split("SET", 1)[1]
        set_cols: list[str] = []
        for fragment in set_clause.split(","):
            fragment = fragment.strip()
            col_match = re.match(r"(\w+)\s*=\s*%s", fragment)
            if col_match:
                set_cols.append(col_match.group(1))
            # ``updated_at = NOW()`` has no placeholder; handle below.
        # args = (*set_values, where_id)
        set_values = args[: len(set_cols)]
        where_id = args[-1]
        row = next((r for r in self.rows if r.get("id") == where_id), None)
        if row is None:
            return []
        for col, value in zip(set_cols, set_values, strict=True):
            row[col] = value
        if "updated_at = NOW()" in sql:
            row["updated_at"] = datetime.now(UTC)
        return []

    # --- DELETE --------------------------------------------------------

    def _delete(self, sql: str, args: tuple) -> list[dict[str, Any]]:
        if "WHERE id = %s" in sql:
            (target,) = args
            self.rows = [r for r in self.rows if r.get("id") != target]
            return []
        if "WHERE linear_issue_id = %s" in sql:
            (target,) = args
            self.rows = [r for r in self.rows if r.get("linear_issue_id") != target]
            return []
        raise NotImplementedError(f"Cannot parse DELETE: {sql!r}")

    # --- helpers -------------------------------------------------------

    def _apply_where(self, sql: str, args: tuple) -> list[dict[str, Any]]:
        # Trim limit/offset args off the end so they don't bleed into
        # the WHERE matching logic — the SELECT path will re-read them.
        where_args = list(args)
        if "LIMIT %s OFFSET %s" in sql:
            where_args = where_args[:-2]

        rows = list(self.rows)
        # Tokenise the WHERE clause and apply each predicate.
        if "WHERE" not in sql.upper():
            return rows
        where_clause = sql.split("WHERE", 1)[1]
        # Strip trailing ORDER/LIMIT.
        for terminator in ("ORDER BY", "LIMIT", "OFFSET"):
            idx = where_clause.upper().find(terminator)
            if idx != -1:
                where_clause = where_clause[:idx]
        predicates = [p.strip() for p in where_clause.split("AND")]
        arg_iter = iter(where_args)
        filters: list[Any] = []
        for predicate in predicates:
            filters.append(_compile_predicate(predicate, arg_iter))
        return [r for r in rows if all(f(r) for f in filters)]

    @staticmethod
    def _extract_int(sql: str, pattern: str) -> int | None:
        return 0 if re.search(pattern, sql) else None


def _compile_predicate(predicate: str, arg_iter: Any):
    """Compile a simple SQL predicate into a callable filter."""
    predicate = predicate.strip()
    # Equality: ``<col> = %s``
    eq = re.match(r"^(\w+)\s*=\s*%s$", predicate)
    if eq:
        col = eq.group(1)
        value = next(arg_iter)
        return lambda r, c=col, v=value: r.get(c) == v
    # Inequality: ``<col> <> 'literal'``
    neq_lit = re.match(r"^(\w+)\s*<>\s*'([^']+)'$", predicate)
    if neq_lit:
        col = neq_lit.group(1)
        value = neq_lit.group(2)
        return lambda r, c=col, v=value: r.get(c) != v
    # Combined NULL-or-not-canceled clause used by ``list_by_project``.
    combo = re.match(
        r"^\((\w+) IS NULL OR (\w+) <> '([^']+)'\)$",
        predicate,
    )
    if combo:
        col = combo.group(1)
        bad = combo.group(3)
        return lambda r, c=col, b=bad: r.get(c) is None or r.get(c) != b
    if predicate.lower().startswith("status ="):
        # Literal status filter (``status = 'in_progress'``) — uncommon
        # in our SQL but handle for safety.
        match = re.match(r"^status\s*=\s*'([^']+)'$", predicate)
        if match:
            value = match.group(1)
            return lambda r, v=value: r.get("status") == v
    raise NotImplementedError(f"Cannot compile predicate: {predicate!r}")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def pool() -> _InMemoryTasksPool:
    return _InMemoryTasksPool()


@pytest.fixture
def repo(pool: _InMemoryTasksPool) -> TaskRepository:
    return TaskRepository(pool)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_and_get(repo: TaskRepository) -> None:
    await repo.create(
        "task-1",
        source="api",
        title="Implement foo",
        status="pending",
        project_id="proj-a",
    )
    row = await repo.get("task-1")
    assert row is not None
    assert row["id"] == "task-1"
    assert row["title"] == "Implement foo"
    assert row["project_id"] == "proj-a"
    assert row["status"] == "pending"


@pytest.mark.asyncio
async def test_list_by_project_pagination(repo: TaskRepository) -> None:
    for i in range(12):
        await repo.create(
            f"a-{i}",
            source="api",
            title=f"a{i}",
            project_id="proj-a",
            status="pending",
        )
    # Insert tasks for a different project — they must not leak in.
    for i in range(3):
        await repo.create(
            f"b-{i}",
            source="api",
            title=f"b{i}",
            project_id="proj-b",
            status="pending",
        )

    rows, total = await repo.list_by_project("proj-a", page=2, per_page=5)
    assert total == 12
    assert len(rows) == 5
    # Page 3 with per_page=5 should yield the 2 leftovers.
    rows, total = await repo.list_by_project("proj-a", page=3, per_page=5)
    assert total == 12
    assert len(rows) == 2


@pytest.mark.asyncio
async def test_list_by_project_accepts_exact_offset(repo: TaskRepository) -> None:
    for i in range(8):
        await repo.create(
            f"a-{i}",
            source="api",
            title=f"a{i}",
            project_id="proj-a",
            status="pending",
        )

    rows, total = await repo.list_by_project("proj-a", page=2, per_page=2, offset=3)

    assert total == 8
    assert [row["id"] for row in rows] == ["a-4", "a-3"]


@pytest.mark.asyncio
async def test_list_by_project_status_filter(repo: TaskRepository) -> None:
    await repo.create("a-1", source="api", title="t1", project_id="p", status="pending")
    await repo.create("a-2", source="api", title="t2", project_id="p", status="in_progress")
    await repo.create("a-3", source="api", title="t3", project_id="p", status="in_progress")
    await repo.create("a-4", source="api", title="t4", project_id="p", status="completed")

    rows, total = await repo.list_by_project("p", status="in_progress")
    assert total == 2
    assert {r["id"] for r in rows} == {"a-2", "a-3"}


@pytest.mark.asyncio
async def test_list_by_project_excludes_canceled_by_default(repo: TaskRepository) -> None:
    await repo.create(
        "live",
        source="api",
        title="alive",
        project_id="p",
        status="pending",
    )
    await repo.create(
        "killed",
        source="linear",
        title="canceled",
        project_id="p",
        status="completed",
        linear_workflow_state_type="canceled",
    )

    rows, total = await repo.list_by_project("p")
    assert total == 1
    assert rows[0]["id"] == "live"

    rows, total = await repo.list_by_project("p", include_canceled=True)
    assert total == 2
    assert {r["id"] for r in rows} == {"live", "killed"}


@pytest.mark.asyncio
async def test_update_whitelisted_fields(repo: TaskRepository) -> None:
    await repo.create(
        "task-1",
        source="api",
        title="old title",
        status="pending",
        project_id="p",
    )
    updated = await repo.update("task-1", title="new title", status="in_progress")
    assert updated is not None
    assert updated["title"] == "new title"
    assert updated["status"] == "in_progress"


@pytest.mark.asyncio
async def test_update_rejects_unknown_column(repo: TaskRepository) -> None:
    """Unknown ``**fields`` keys are silently dropped (documented contract).

    The repository never interpolates a non-whitelisted column name into
    SQL, so passing ``foo='bar'`` is a no-op rather than a crash. The
    row should still come back from the implicit ``get`` call.
    """
    await repo.create(
        "task-1",
        source="api",
        title="t",
        status="pending",
        project_id="p",
    )
    result = await repo.update("task-1", foo="bar", bogus="nope")
    assert result is not None
    assert "foo" not in result
    assert "bogus" not in result


@pytest.mark.asyncio
async def test_delete_returns_true_on_hit_false_on_miss(repo: TaskRepository) -> None:
    await repo.create(
        "task-1",
        source="api",
        title="t",
        status="pending",
        project_id="p",
    )
    first_delete = await repo.delete("task-1")
    refetched = await repo.get("task-1")
    second_delete = await repo.delete("task-1")
    missing_delete = await repo.delete("nonexistent")
    assert first_delete is True
    assert refetched is None
    assert second_delete is False
    assert missing_delete is False


@pytest.mark.asyncio
async def test_upsert_by_linear_issue_id_insert_then_update(repo: TaskRepository) -> None:
    linear_id = uuid.uuid4().hex
    inserted = await repo.upsert_by_linear_issue_id(
        linear_id,
        project_id="proj-a",
        title="From Linear",
        status="pending",
        linear_issue_identifier="ABC-1",
        sync_status="synced",
    )
    assert inserted["linear_issue_id"] == linear_id
    assert inserted["title"] == "From Linear"
    assert inserted["project_id"] == "proj-a"

    updated = await repo.upsert_by_linear_issue_id(
        linear_id,
        project_id="proj-a",
        title="Linear edited",
        status="in_progress",
    )
    assert updated["title"] == "Linear edited"
    assert updated["status"] == "in_progress"
    # Same logical row — same primary id.
    assert updated["id"] == inserted["id"]


@pytest.mark.asyncio
async def test_set_sync_state_clears_error_on_success(repo: TaskRepository) -> None:
    await repo.create(
        "task-1",
        source="api",
        title="t",
        status="pending",
        project_id="p",
        sync_status="local",
    )
    await repo.set_sync_state(
        "task-1",
        sync_status="sync_error",
        error_message="boom",
    )
    row = await repo.get("task-1")
    assert row is not None
    assert row["sync_status"] == "sync_error"
    assert row["sync_error_message"] == "boom"

    await repo.set_sync_state(
        "task-1",
        sync_status="synced",
        error_message=None,
        linear_synced_at=datetime.now(UTC),
    )
    row = await repo.get("task-1")
    assert row is not None
    assert row["sync_status"] == "synced"
    assert row["sync_error_message"] is None


@pytest.mark.asyncio
async def test_get_and_delete_by_linear_issue_id(repo: TaskRepository) -> None:
    linear_id = uuid.uuid4().hex
    await repo.upsert_by_linear_issue_id(
        linear_id,
        project_id="p",
        title="x",
        status="pending",
    )
    row = await repo.get_by_linear_issue_id(linear_id)
    assert row is not None
    assert row["linear_issue_id"] == linear_id

    assert await repo.delete_by_linear_issue_id(linear_id) is True
    assert await repo.get_by_linear_issue_id(linear_id) is None
    assert await repo.delete_by_linear_issue_id(linear_id) is False
