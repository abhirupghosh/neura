"""Tests for ActionRepository with mocked DatabasePool (NEURA-272)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from neura.db.repositories.actions import ActionRepository


def _make_pool_mock(insert_id: int = 1) -> MagicMock:
    """Create a mock pool that supports acquire() -> cursor() for _execute_insert."""
    mock_cursor = AsyncMock()
    mock_cursor.fetchone = AsyncMock(return_value={"id": insert_id})
    mock_cursor.__aenter__ = AsyncMock(return_value=mock_cursor)
    mock_cursor.__aexit__ = AsyncMock(return_value=False)

    mock_conn = AsyncMock()
    mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
    mock_conn.__aexit__ = AsyncMock(return_value=False)
    mock_conn.cursor = MagicMock(return_value=mock_cursor)

    mock_pool = MagicMock()
    mock_pool.acquire = MagicMock(return_value=mock_conn)
    return mock_pool


@pytest.fixture
def mock_db() -> AsyncMock:
    """Mock DatabasePool that returns empty results by default."""
    db = AsyncMock()
    db.execute = AsyncMock(return_value=[])
    db.pool = _make_pool_mock(insert_id=1)
    return db


@pytest.fixture
def repo(mock_db: AsyncMock) -> ActionRepository:
    """Return an ActionRepository with a mocked database pool."""
    return ActionRepository(db=mock_db)


class TestActionRepositoryRecord:
    def _get_pool_cursor(self, mock_db: AsyncMock) -> AsyncMock:
        """Retrieve the mock cursor from the mock pool chain."""
        conn_ctx = mock_db.pool.acquire.return_value
        conn = conn_ctx.__aenter__.return_value
        cursor_ctx = conn.cursor.return_value
        return cursor_ctx.__aenter__.return_value

    async def test_record_executes_insert(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """record() executes an INSERT statement."""
        await repo.record("sess-001", "llm_call")
        cursor = self._get_pool_cursor(mock_db)
        first_call_sql = cursor.execute.call_args_list[0][0][0]
        assert "INSERT INTO agent_actions" in first_call_sql

    async def test_record_includes_session_and_action_type(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """record() includes session_id and action_type as columns."""
        await repo.record("sess-abc", "tool_use")
        cursor = self._get_pool_cursor(mock_db)
        sql, args = cursor.execute.call_args_list[0][0]
        assert "session_id" in sql
        assert "action_type" in sql
        assert "sess-abc" in args
        assert "tool_use" in args

    async def test_record_includes_kwargs(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """record() includes extra kwargs as additional columns."""
        await repo.record("sess-001", "llm_call", tokens_in=100, tokens_out=200)
        cursor = self._get_pool_cursor(mock_db)
        sql, args = cursor.execute.call_args_list[0][0]
        assert "tokens_in" in sql
        assert "tokens_out" in sql
        assert 100 in args
        assert 200 in args

    async def test_record_returns_last_insert_id(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """record() returns the last insert id."""
        cursor = self._get_pool_cursor(mock_db)
        cursor.fetchone = AsyncMock(return_value={"id": 42})
        result = await repo.record("sess-001", "llm_call")
        assert result == 42

    async def test_record_returns_zero_when_no_id_row(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """record() returns 0 when LAST_INSERT_ID returns no rows."""
        cursor = self._get_pool_cursor(mock_db)
        cursor.fetchone = AsyncMock(return_value=None)
        result = await repo.record("sess-001", "llm_call")
        assert result == 0


class TestActionRepositoryListBySession:
    async def test_list_by_session_returns_rows(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """list_by_session() returns matching action rows."""
        rows = [{"id": 1, "action_type": "llm_call"}, {"id": 2, "action_type": "tool_use"}]
        mock_db.execute.return_value = rows
        result = await repo.list_by_session("sess-001")
        assert result == rows

    async def test_list_by_session_queries_by_session_id(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """list_by_session() queries WHERE session_id = %s."""
        mock_db.execute.return_value = []
        await repo.list_by_session("sess-xyz")
        sql, args = mock_db.execute.call_args[0]
        assert "WHERE session_id = %s" in sql
        assert "sess-xyz" in args

    async def test_list_by_session_orders_asc(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """list_by_session() orders results by created_at ASC."""
        mock_db.execute.return_value = []
        await repo.list_by_session("sess-001")
        sql, _ = mock_db.execute.call_args[0]
        assert "ORDER BY created_at ASC" in sql

    async def test_list_by_session_returns_empty_when_none(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """list_by_session() returns empty list when no actions found."""
        mock_db.execute.return_value = []
        result = await repo.list_by_session("nonexistent")
        assert result == []


class TestActionRepositoryGetTokenTotals:
    async def test_get_token_totals_returns_sums(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """get_token_totals() returns the token sum row."""
        totals = {"total_in": 1000, "total_out": 500}
        mock_db.execute.return_value = [totals]
        result = await repo.get_token_totals("sess-001")
        assert result == totals

    async def test_get_token_totals_returns_zeros_when_empty(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """get_token_totals() returns zeros when no rows."""
        mock_db.execute.return_value = []
        result = await repo.get_token_totals("sess-empty")
        assert result == {"total_in": 0, "total_out": 0}

    async def test_get_token_totals_queries_by_session_id(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """get_token_totals() queries WHERE session_id = %s."""
        mock_db.execute.return_value = [{"total_in": 0, "total_out": 0}]
        await repo.get_token_totals("sess-abc")
        sql, args = mock_db.execute.call_args[0]
        assert "WHERE session_id = %s" in sql
        assert "sess-abc" in args

    async def test_get_token_totals_uses_coalesce(
        self, repo: ActionRepository, mock_db: AsyncMock
    ) -> None:
        """get_token_totals() uses COALESCE to handle NULL sums."""
        mock_db.execute.return_value = [{"total_in": 0, "total_out": 0}]
        await repo.get_token_totals("sess-001")
        sql, _ = mock_db.execute.call_args[0]
        assert "COALESCE" in sql
