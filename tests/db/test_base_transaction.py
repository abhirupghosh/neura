"""Tests for BaseRepository._transaction() context manager."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from neura.db.repositories.base import BaseRepository


class _AsyncCM:
    """Minimal async context manager for mocking."""

    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, *exc):
        return False


def _make_mock_pool():
    """Build a mock pool -> connection -> cursor chain for _transaction()."""
    mock_cursor = AsyncMock()

    # Use MagicMock (not AsyncMock) so .cursor() is a sync call returning an async CM
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = _AsyncCM(mock_cursor)
    mock_conn.begin = AsyncMock()
    mock_conn.commit = AsyncMock()
    mock_conn.rollback = AsyncMock()

    mock_pool = MagicMock()
    mock_pool.acquire.return_value = _AsyncCM(mock_conn)

    return mock_pool, mock_conn, mock_cursor


class TestTransaction:
    @pytest.mark.asyncio
    async def test_happy_path_commits(self) -> None:
        """On success the transaction calls begin then commit."""
        mock_pool, mock_conn, mock_cursor = _make_mock_pool()

        db = MagicMock()
        db.pool = mock_pool

        repo = BaseRepository(db)
        async with repo._transaction() as (conn, cur):
            await cur.execute("INSERT INTO t VALUES (%s)", ("v",))

        mock_conn.begin.assert_awaited_once()
        mock_conn.commit.assert_awaited_once()
        mock_conn.rollback.assert_not_awaited()
        mock_cursor.execute.assert_awaited_once_with(
            "INSERT INTO t VALUES (%s)", ("v",)
        )

    @pytest.mark.asyncio
    async def test_exception_rolls_back(self) -> None:
        """On exception the transaction calls rollback and re-raises."""
        mock_pool, mock_conn, _mock_cursor = _make_mock_pool()

        db = MagicMock()
        db.pool = mock_pool

        repo = BaseRepository(db)
        with pytest.raises(RuntimeError, match="boom"):
            async with repo._transaction() as (_conn, _cur):
                raise RuntimeError("boom")

        mock_conn.begin.assert_awaited_once()
        mock_conn.rollback.assert_awaited_once()
        mock_conn.commit.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_pool_not_connected_raises(self) -> None:
        """When pool is None, _transaction raises RuntimeError immediately."""
        db = MagicMock()
        db.pool = None

        repo = BaseRepository(db)
        with pytest.raises(RuntimeError, match="Database pool not connected"):
            async with repo._transaction() as (_conn, _cur):
                pass  # pragma: no cover
