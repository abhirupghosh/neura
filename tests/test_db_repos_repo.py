"""Tests for RepoConfigRepository with mocked DatabasePool (NEURA-272)."""

from __future__ import annotations

from unittest.mock import AsyncMock, call

import pytest

from neura.db.repositories.repos import RepoConfigRepository


@pytest.fixture
def mock_db() -> AsyncMock:
    """Mock DatabasePool that returns empty results by default."""
    db = AsyncMock()
    db.execute = AsyncMock(return_value=[])
    return db


@pytest.fixture
def repo(mock_db: AsyncMock) -> RepoConfigRepository:
    """Return a RepoConfigRepository with a mocked database pool."""
    return RepoConfigRepository(db=mock_db)


class TestRepoConfigRepositoryUpsertNew:
    async def test_upsert_inserts_when_not_existing(
        self, repo: RepoConfigRepository, mock_db: AsyncMock
    ) -> None:
        """upsert() inserts a new record when it doesn't exist."""
        # get() returns [] (no existing record), then execute for INSERT
        mock_db.execute.return_value = []
        await repo.upsert("acme", "myapp", enabled=True)
        # First call: SELECT (from get()), second: INSERT
        assert mock_db.execute.await_count == 2
        insert_sql = mock_db.execute.call_args_list[1][0][0]
        assert "INSERT INTO repositories" in insert_sql

    async def test_upsert_returns_correct_dict(
        self, repo: RepoConfigRepository, mock_db: AsyncMock
    ) -> None:
        """upsert() returns dict with owner, name, and kwargs."""
        mock_db.execute.return_value = []
        result = await repo.upsert("acme", "myapp", enabled=True)
        assert result["owner"] == "acme"
        assert result["name"] == "myapp"
        assert result["enabled"] is True

    async def test_upsert_new_includes_owner_name_in_insert(
        self, repo: RepoConfigRepository, mock_db: AsyncMock
    ) -> None:
        """upsert() includes owner and name in the INSERT columns."""
        mock_db.execute.return_value = []
        await repo.upsert("owner-x", "repo-y", config="{}")
        insert_sql, insert_args = mock_db.execute.call_args_list[1][0]
        assert "owner" in insert_sql
        assert "name" in insert_sql
        assert "owner-x" in insert_args
        assert "repo-y" in insert_args


class TestRepoConfigRepositoryUpsertExisting:
    async def test_upsert_updates_when_existing(
        self, repo: RepoConfigRepository, mock_db: AsyncMock
    ) -> None:
        """upsert() updates an existing record."""
        existing = {"owner": "acme", "name": "myapp", "enabled": False}
        # First call is get() SELECT; return existing row
        mock_db.execute.side_effect = [[existing], []]
        await repo.upsert("acme", "myapp", enabled=True)
        # Second call should be UPDATE
        assert mock_db.execute.await_count == 2
        update_sql = mock_db.execute.call_args_list[1][0][0]
        assert "UPDATE repositories" in update_sql

    async def test_upsert_update_sets_correct_values(
        self, repo: RepoConfigRepository, mock_db: AsyncMock
    ) -> None:
        """upsert() UPDATE sets the kwargs values correctly."""
        existing = {"owner": "acme", "name": "myapp"}
        mock_db.execute.side_effect = [[existing], []]
        await repo.upsert("acme", "myapp", enabled=True, config="{}")
        update_sql, update_args = mock_db.execute.call_args_list[1][0]
        assert "SET" in update_sql
        assert "enabled" in update_sql
        assert "config" in update_sql
        # owner and name used in WHERE clause
        assert "acme" in update_args
        assert "myapp" in update_args


class TestRepoConfigRepositoryGet:
    async def test_get_returns_row_when_found(
        self, repo: RepoConfigRepository, mock_db: AsyncMock
    ) -> None:
        """get() returns the first matching row."""
        row = {"owner": "acme", "name": "myapp"}
        mock_db.execute.return_value = [row]
        result = await repo.get("acme", "myapp")
        assert result == row

    async def test_get_returns_none_when_not_found(
        self, repo: RepoConfigRepository, mock_db: AsyncMock
    ) -> None:
        """get() returns None when no record is found."""
        mock_db.execute.return_value = []
        result = await repo.get("nobody", "nothing")
        assert result is None

    async def test_get_queries_by_owner_and_name(
        self, repo: RepoConfigRepository, mock_db: AsyncMock
    ) -> None:
        """get() queries WHERE owner = %s AND name = %s."""
        mock_db.execute.return_value = []
        await repo.get("test-owner", "test-repo")
        sql, args = mock_db.execute.call_args[0]
        assert "owner = %s" in sql
        assert "name = %s" in sql
        assert "test-owner" in args
        assert "test-repo" in args


class TestRepoConfigRepositoryListAll:
    async def test_list_all_returns_rows(
        self, repo: RepoConfigRepository, mock_db: AsyncMock
    ) -> None:
        """list_all() returns all repository rows."""
        rows = [
            {"owner": "acme", "name": "app1"},
            {"owner": "acme", "name": "app2"},
        ]
        mock_db.execute.return_value = rows
        result = await repo.list_all()
        assert result == rows

    async def test_list_all_orders_by_owner_and_name(
        self, repo: RepoConfigRepository, mock_db: AsyncMock
    ) -> None:
        """list_all() orders results by owner, name."""
        mock_db.execute.return_value = []
        await repo.list_all()
        sql = mock_db.execute.call_args[0][0]
        assert "ORDER BY owner, name" in sql

    async def test_list_all_queries_all_repos(
        self, repo: RepoConfigRepository, mock_db: AsyncMock
    ) -> None:
        """list_all() queries the full repositories table."""
        mock_db.execute.return_value = []
        await repo.list_all()
        sql = mock_db.execute.call_args[0][0]
        assert "SELECT" in sql
        assert "repositories" in sql

    async def test_list_all_returns_empty_when_none(
        self, repo: RepoConfigRepository, mock_db: AsyncMock
    ) -> None:
        """list_all() returns empty list when table is empty."""
        mock_db.execute.return_value = []
        result = await repo.list_all()
        assert result == []
