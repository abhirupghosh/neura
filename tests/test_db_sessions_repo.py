"""Tests for SessionRepository with mocked DatabasePool (NEURA-272)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.db.repositories.sessions import SessionRepository


@pytest.fixture
def mock_db() -> AsyncMock:
    """Mock DatabasePool that returns empty results by default."""
    db = AsyncMock()
    db.execute = AsyncMock(return_value=[])
    return db


@pytest.fixture
def repo(mock_db: AsyncMock) -> SessionRepository:
    """Return a SessionRepository with a mocked database pool."""
    return SessionRepository(db=mock_db)


class TestSessionRepositoryCreate:
    async def test_create_executes_insert(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """create() executes an INSERT statement."""
        await repo.create("sess-001", status="running", pr_number=42)
        mock_db.execute.assert_awaited_once()
        sql, args = mock_db.execute.call_args[0]
        assert "INSERT INTO agent_sessions" in sql
        assert "sess-001" in args

    async def test_create_returns_dict_with_id(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """create() returns a dict containing the session id."""
        result = await repo.create("sess-002", status="running")
        assert result["id"] == "sess-002"
        assert result["status"] == "running"

    async def test_create_includes_kwargs_in_columns(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """create() includes kwargs as additional columns."""
        await repo.create("sess-003", status="waiting", pr_number=7, repo_owner="acme")
        sql, _ = mock_db.execute.call_args[0]
        assert "status" in sql
        assert "pr_number" in sql
        assert "repo_owner" in sql


class TestSessionRepositoryGet:
    async def test_get_returns_row_when_found(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """get() returns the first matching row."""
        row = {"id": "sess-001", "status": "running"}
        mock_db.execute.return_value = [row]
        result = await repo.get("sess-001")
        assert result == row

    async def test_get_returns_none_when_not_found(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """get() returns None when no row is found."""
        mock_db.execute.return_value = []
        result = await repo.get("nonexistent")
        assert result is None

    async def test_get_queries_by_id(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """get() passes the session id as query argument."""
        mock_db.execute.return_value = []
        await repo.get("sess-123")
        sql, args = mock_db.execute.call_args[0]
        assert "WHERE id = %s" in sql
        assert "sess-123" in args


class TestSessionRepositoryUpdateStatus:
    async def test_update_status_executes_update(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """update_status() executes an UPDATE statement."""
        await repo.update_status("sess-001", "completed")
        mock_db.execute.assert_awaited_once()
        sql, args = mock_db.execute.call_args[0]
        assert "UPDATE agent_sessions" in sql
        assert "SET status = %s" in sql
        assert "completed" in args
        assert "sess-001" in args

    async def test_update_status_passes_correct_args(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """update_status() passes status before session_id in args."""
        await repo.update_status("sess-456", "failed")
        _, args = mock_db.execute.call_args[0]
        assert args[0] == "failed"
        assert args[1] == "sess-456"


class TestSessionRepositoryListByPR:
    async def test_list_by_pr_returns_rows(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """list_by_pr() returns matching rows."""
        rows = [{"id": "s1"}, {"id": "s2"}]
        mock_db.execute.return_value = rows
        result = await repo.list_by_pr("owner", "repo", 42)
        assert result == rows

    async def test_list_by_pr_queries_correct_fields(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """list_by_pr() passes repo_owner, repo_name, and pr_number."""
        mock_db.execute.return_value = []
        await repo.list_by_pr("acme", "myapp", 7)
        sql, args = mock_db.execute.call_args[0]
        assert "repo_owner = %s" in sql
        assert "repo_name = %s" in sql
        assert "pr_number = %s" in sql
        assert "acme" in args
        assert "myapp" in args
        assert 7 in args

    async def test_list_by_pr_orders_by_created_at(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """list_by_pr() orders results by created_at DESC."""
        mock_db.execute.return_value = []
        await repo.list_by_pr("owner", "repo", 1)
        sql, _ = mock_db.execute.call_args[0]
        assert "ORDER BY created_at DESC" in sql

    async def test_list_by_pr_returns_empty_when_none(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """list_by_pr() returns empty list when no rows found."""
        mock_db.execute.return_value = []
        result = await repo.list_by_pr("owner", "repo", 999)
        assert result == []


class TestSessionRepositoryListActive:
    async def test_list_active_returns_running_and_waiting(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """list_active() returns sessions in 'running' or 'waiting' status."""
        rows = [{"id": "s1", "status": "running"}, {"id": "s2", "status": "waiting"}]
        mock_db.execute.return_value = rows
        result = await repo.list_active()
        assert result == rows

    async def test_list_active_filters_by_status(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """list_active() queries for running and waiting status."""
        mock_db.execute.return_value = []
        await repo.list_active()
        sql = mock_db.execute.call_args[0][0]
        assert "running" in sql
        assert "waiting" in sql

    async def test_list_active_returns_empty_when_none(
        self, repo: SessionRepository, mock_db: AsyncMock
    ) -> None:
        """list_active() returns empty list when no active sessions."""
        mock_db.execute.return_value = []
        result = await repo.list_active()
        assert result == []
