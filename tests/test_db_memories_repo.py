"""Tests for MemoryRepository with mocked DatabasePool (NEURA-301)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.db.repositories.memories import MemoryRepository


def _make_pool_mock() -> object:
    """Return a truthy pool sentinel for _execute_insert's connected check."""
    return object()


@pytest.fixture
def mock_db() -> AsyncMock:
    """Mock DatabasePool that returns empty results by default."""
    db = AsyncMock()
    db.execute = AsyncMock(return_value=[])
    db.fetchval_postgres = AsyncMock(return_value=1)
    db.pool = _make_pool_mock()
    db.dialect = "postgres"
    return db


@pytest.fixture
def repo(mock_db: AsyncMock) -> MemoryRepository:
    """Return a MemoryRepository with a mocked database pool."""
    return MemoryRepository(db=mock_db)


class TestMemoryRepositoryCreate:
    async def test_create_executes_insert(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        await repo.create(
            scope="user",
            scope_key="U12345",
            content='{"key":"lang","value":"python"}',
        )
        sql = mock_db.fetchval_postgres.call_args_list[0][0][0]
        assert "INSERT INTO memories" in sql
        assert "RETURNING id" in sql

    async def test_create_passes_correct_args(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        await repo.create(
            scope="user",
            scope_key="U1",
            content='{"key":"k","value":"v"}',
            metadata_json='{"user_id":"U1"}',
        )
        sql, *args = mock_db.fetchval_postgres.call_args_list[0][0]
        assert "scope" in sql
        assert "scope_key" in sql
        assert "content" in sql
        assert "U1" in args


class TestMemoryRepositoryGet:
    async def test_get_returns_row_when_found(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        row = {"id": 1, "scope": "user", "content": "{}"}
        mock_db.execute.return_value = [row]
        result = await repo.get(1)
        assert result == row

    async def test_get_returns_none_when_not_found(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        mock_db.execute.return_value = []
        result = await repo.get(999)
        assert result is None

    async def test_get_queries_by_id(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        mock_db.execute.return_value = []
        await repo.get(42)
        sql, args = mock_db.execute.call_args[0]
        assert "WHERE id = %s" in sql
        assert 42 in args


class TestMemoryRepositoryUpdate:
    async def test_update_executes_update(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        await repo.update(1, content='{"key":"k","value":"new"}')
        sql, args = mock_db.execute.call_args[0]
        assert "UPDATE memories" in sql
        assert "SET content = %s" in sql
        assert 1 in args

    async def test_update_with_no_kwargs_is_noop(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        await repo.update(1)
        mock_db.execute.assert_not_awaited()


class TestMemoryRepositoryDelete:
    async def test_delete_executes_delete(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        await repo.delete(1)
        sql, args = mock_db.execute.call_args[0]
        assert "DELETE FROM memories" in sql
        assert 1 in args


class TestMemoryRepositoryListByScope:
    async def test_list_by_scope_returns_rows(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        rows = [{"id": 1}, {"id": 2}]
        mock_db.execute.return_value = rows
        result = await repo.list_by_scope("user", "U1")
        assert result == rows

    async def test_list_by_scope_queries_correct_fields(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        mock_db.execute.return_value = []
        await repo.list_by_scope("repo", "acme/app")
        sql, args = mock_db.execute.call_args[0]
        assert "WHERE scope = %s AND scope_key = %s" in sql
        assert "repo" in args
        assert "acme/app" in args

    async def test_list_by_scope_orders_by_created_at(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        mock_db.execute.return_value = []
        await repo.list_by_scope("user", "U1")
        sql = mock_db.execute.call_args[0][0]
        assert "ORDER BY created_at ASC" in sql


class TestMemoryRepositoryListByUser:
    async def test_list_by_user_calls_list_by_scope(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        mock_db.execute.return_value = []
        await repo.list_by_user("U1")
        sql, args = mock_db.execute.call_args[0]
        assert "scope = %s" in sql
        assert "user" in args
        assert "U1" in args


class TestMemoryRepositorySearchByContent:
    async def test_search_by_content_uses_like(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        mock_db.execute.return_value = []
        await repo.search_by_content("user", "U1", "python")
        sql, args = mock_db.execute.call_args[0]
        assert "LIKE" in sql
        assert "%python%" in args

    async def test_search_by_content_returns_rows(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        rows = [{"id": 1, "content": '{"key":"lang","value":"python"}'}]
        mock_db.execute.return_value = rows
        result = await repo.search_by_content("user", "U1", "python")
        assert result == rows


class TestMemoryRepositoryGetByContentKey:
    async def test_get_by_scope_and_content_key_returns_match(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        row = {"id": 1, "content": '{"key":"lang","value":"python"}'}
        mock_db.execute.return_value = [row]
        result = await repo.get_by_scope_and_content_key("user", "U1", "lang")
        assert result == row

    async def test_get_by_scope_and_content_key_returns_none(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        mock_db.execute.return_value = []
        result = await repo.get_by_scope_and_content_key("user", "U1", "nope")
        assert result is None

    async def test_get_by_scope_and_content_key_uses_like(
        self,
        repo: MemoryRepository,
        mock_db: AsyncMock,
    ) -> None:
        mock_db.execute.return_value = []
        await repo.get_by_scope_and_content_key("user", "U1", "lang")
        sql, args = mock_db.execute.call_args[0]
        assert "LIKE" in sql
        assert "LIMIT 1" in sql
