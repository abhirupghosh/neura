"""Tests for ProjectMemberRepository."""

from __future__ import annotations

from typing import Any

import pytest

from neura.db.repositories.project_member_repo import ProjectMemberRepository


class FakeDatabasePool:
    def __init__(self, dialect: str = "postgres") -> None:
        self._rows: list[dict[str, Any]] = []
        self.queries: list[tuple[str, tuple[Any, ...]]] = []
        self.last_query = ""
        self.last_args: tuple[Any, ...] = ()
        self.pool = None
        self.dialect = dialect

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.last_query = query
        self.last_args = args
        self.queries.append((query, args))
        return self._rows


class FakeTransactionalCursor:
    def __init__(self, rows: dict[tuple[str, str], str]) -> None:
        self.rows = rows
        self.result: list[dict[str, Any]] = []
        self.rowcount = 0
        self.queries: list[tuple[str, tuple[Any, ...]]] = []

    async def __aenter__(self) -> FakeTransactionalCursor:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def execute(self, query: str, args: tuple = ()) -> None:
        self.queries.append((query, args))
        if query.startswith("SELECT role"):
            role = self.rows.get((str(args[0]), str(args[1])))
            self.result = [{"role": role}] if role else []
            return
        if "role = 'owner'" in query:
            project_id = str(args[0])
            self.result = [
                {"user_id": user_id}
                for (pid, user_id), role in self.rows.items()
                if pid == project_id and role == "owner"
            ]
            return
        if query.startswith("DELETE"):
            key = (str(args[0]), str(args[1]))
            self.rowcount = 1 if key in self.rows else 0
            self.rows.pop(key, None)
            self.result = []
            return
        if query.startswith("INSERT"):
            key = (str(args[0]), str(args[1]))
            self.rows[key] = str(args[2])
            self.rowcount = 1
            self.result = []

    async def fetchone(self) -> dict[str, Any] | None:
        return self.result[0] if self.result else None

    async def fetchall(self) -> list[dict[str, Any]]:
        return self.result


class FakeTransactionalConnection:
    def __init__(self, cursor: FakeTransactionalCursor) -> None:
        self._cursor = cursor
        self.tx = _FakePostgresTransaction(self)
        self.committed = False
        self.rolled_back = False

    async def __aenter__(self) -> FakeTransactionalConnection:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def begin(self) -> None:
        return None

    def transaction(self) -> _FakePostgresTransaction:
        return self.tx

    def cursor(self, *_: Any) -> FakeTransactionalCursor:
        return self._cursor

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        await self._cursor.execute(query, args)
        return await self._cursor.fetchall()

    async def execute(self, query: str, *args: Any) -> str:
        await self._cursor.execute(query, args)
        return f"UPDATE {self._cursor.rowcount}"

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        self.rolled_back = True


class _FakePostgresTransaction:
    def __init__(self, conn: FakeTransactionalConnection) -> None:
        self._conn = conn

    async def start(self) -> None:
        return None

    async def commit(self) -> None:
        await self._conn.commit()

    async def rollback(self) -> None:
        await self._conn.rollback()


class FakeTransactionalPool:
    def __init__(self, conn: FakeTransactionalConnection) -> None:
        self._conn = conn

    def acquire(self) -> FakeTransactionalConnection:
        return self._conn


class FakeTransactionalDatabasePool(FakeDatabasePool):
    def __init__(self, rows: dict[tuple[str, str], str]) -> None:
        super().__init__()
        self.cursor = FakeTransactionalCursor(rows)
        self.conn = FakeTransactionalConnection(self.cursor)
        self.pool = FakeTransactionalPool(self.conn)


@pytest.fixture
def db() -> FakeDatabasePool:
    return FakeDatabasePool()


@pytest.fixture
def repo(db: FakeDatabasePool) -> ProjectMemberRepository:
    return ProjectMemberRepository(db)


async def test_add_member_upserts_role(repo: ProjectMemberRepository, db: FakeDatabasePool) -> None:
    db._rows = [
        {
            "project_id": "p1",
            "user_id": "u1",
            "role": "editor",
            "added_by": "owner",
        }
    ]

    row = await repo.add_member(project_id="p1", user_id="u1", role="editor", added_by="owner")

    assert row["role"] == "editor"
    assert "ON CONFLICT (project_id, user_id) DO UPDATE SET" in db.queries[0][0]
    assert db.last_args == ("p1", "u1")


async def test_has_role_uses_role_order(
    repo: ProjectMemberRepository,
    db: FakeDatabasePool,
) -> None:
    db._rows = [{"role": "editor"}]

    assert await repo.has_role("p1", "u1", "viewer") is True
    assert await repo.has_role("p1", "u1", "editor") is True
    assert await repo.has_role("p1", "u1", "owner") is False


async def test_count_owners(repo: ProjectMemberRepository, db: FakeDatabasePool) -> None:
    db._rows = [{"count": 1}]

    assert await repo.count_owners("p1") == 1
    assert "role = 'owner'" in db.last_query


async def test_remove_member(repo: ProjectMemberRepository, db: FakeDatabasePool) -> None:
    await repo.remove_member("p1", "u1")

    assert "DELETE FROM project_members" in db.last_query
    assert db.last_args == ("p1", "u1")


async def test_remove_member_if_not_last_owner_locks_and_blocks_last_owner() -> None:
    db = FakeTransactionalDatabasePool({("p1", "owner"): "owner"})
    repo = ProjectMemberRepository(db)  # type: ignore[arg-type]

    removed = await repo.remove_member_if_not_last_owner("p1", "owner")

    assert removed is False
    assert ("p1", "owner") in db.cursor.rows
    assert any("FOR UPDATE" in query for query, _ in db.cursor.queries)
    assert db.conn.committed is True


async def test_remove_member_if_not_last_owner_removes_when_another_owner_exists() -> None:
    db = FakeTransactionalDatabasePool({("p1", "owner"): "owner", ("p1", "other"): "owner"})
    repo = ProjectMemberRepository(db)  # type: ignore[arg-type]

    removed = await repo.remove_member_if_not_last_owner("p1", "other")

    assert removed is True
    assert ("p1", "other") not in db.cursor.rows


async def test_add_member_if_not_last_owner_blocks_last_owner_demotion() -> None:
    db = FakeTransactionalDatabasePool({("p1", "owner"): "owner"})
    repo = ProjectMemberRepository(db)  # type: ignore[arg-type]

    row = await repo.add_member_if_not_last_owner(
        project_id="p1",
        user_id="owner",
        role="editor",
        added_by="owner",
    )

    assert row is None
    assert db.cursor.rows[("p1", "owner")] == "owner"
    assert any("FOR UPDATE" in query for query, _ in db.cursor.queries)


async def test_add_member_if_not_last_owner_allows_demotion_with_another_owner() -> None:
    db = FakeTransactionalDatabasePool({("p1", "owner"): "owner", ("p1", "other"): "owner"})
    repo = ProjectMemberRepository(db)  # type: ignore[arg-type]

    row = await repo.add_member_if_not_last_owner(
        project_id="p1",
        user_id="owner",
        role="editor",
        added_by="owner",
    )

    assert row is not None
    assert row["role"] == "editor"
    assert db.cursor.rows[("p1", "owner")] == "editor"
