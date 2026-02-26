"""Tests for DatabasePool with mocked aiomysql (NEURA-269)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.db.connection import DatabasePool


@pytest.fixture
def pool() -> DatabasePool:
    """Return a DatabasePool instance with test credentials."""
    return DatabasePool(
        host="localhost",
        port=3306,
        user="neura",
        password="test-pass",
        db="neura_test",
    )


@pytest.fixture
def mock_aiomysql_pool() -> MagicMock:
    """Return a mock aiomysql pool."""
    mock_pool = MagicMock()
    mock_pool.close = MagicMock()
    mock_pool.wait_closed = AsyncMock()
    return mock_pool


class TestDatabasePoolConnect:
    async def test_connect_creates_pool(self, pool: DatabasePool) -> None:
        """connect() calls aiomysql.create_pool with the correct arguments."""
        with patch("neura.db.connection.aiomysql.create_pool", new_callable=AsyncMock) as mock_cp:
            mock_cp.return_value = MagicMock()
            await pool.connect()
            mock_cp.assert_awaited_once()
            kwargs = mock_cp.call_args[1]
            assert kwargs["host"] == "localhost"
            assert kwargs["port"] == 3306
            assert kwargs["user"] == "neura"
            assert kwargs["password"] == "test-pass"
            assert kwargs["db"] == "neura_test"
            assert kwargs["autocommit"] is True

    async def test_connect_sets_pool_attribute(self, pool: DatabasePool) -> None:
        """connect() sets the internal _pool attribute."""
        fake_pool = MagicMock()
        with patch("neura.db.connection.aiomysql.create_pool", new_callable=AsyncMock) as mock_cp:
            mock_cp.return_value = fake_pool
            await pool.connect()
            assert pool.pool is fake_pool

    async def test_pool_starts_as_none(self, pool: DatabasePool) -> None:
        """Pool is None before connect() is called."""
        assert pool.pool is None


class TestDatabasePoolDisconnect:
    async def test_disconnect_closes_pool(
        self, pool: DatabasePool, mock_aiomysql_pool: MagicMock
    ) -> None:
        """disconnect() closes the pool and sets it to None."""
        pool._pool = mock_aiomysql_pool
        await pool.disconnect()
        mock_aiomysql_pool.close.assert_called_once()
        mock_aiomysql_pool.wait_closed.assert_awaited_once()
        assert pool.pool is None

    async def test_disconnect_when_not_connected(self, pool: DatabasePool) -> None:
        """disconnect() does nothing if pool is not connected."""
        assert pool.pool is None
        # Should not raise
        await pool.disconnect()
        assert pool.pool is None


class TestDatabasePoolExecute:
    def _make_connected_pool(self, pool: DatabasePool, rows: list[dict]) -> MagicMock:
        """Set up the pool with a mock connection that returns rows."""
        mock_cursor = MagicMock()
        mock_cursor.__aenter__ = AsyncMock(return_value=mock_cursor)
        mock_cursor.__aexit__ = AsyncMock(return_value=False)
        mock_cursor.execute = AsyncMock()
        mock_cursor.fetchall = AsyncMock(return_value=rows)
        mock_cursor.description = True if rows else None

        mock_conn = MagicMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.cursor = MagicMock(return_value=mock_cursor)

        mock_pool = MagicMock()
        mock_pool.acquire = MagicMock(return_value=mock_conn)
        pool._pool = mock_pool
        return mock_cursor

    async def test_execute_raises_if_not_connected(self, pool: DatabasePool) -> None:
        """execute() raises RuntimeError if pool not connected."""
        assert pool.pool is None
        with pytest.raises(RuntimeError, match="not connected"):
            await pool.execute("SELECT 1")

    async def test_execute_returns_rows(self, pool: DatabasePool) -> None:
        """execute() returns list of dicts from fetchall."""
        rows = [{"id": 1, "name": "test"}]
        self._make_connected_pool(pool, rows)
        result = await pool.execute("SELECT * FROM test")
        assert result == rows

    async def test_execute_with_args(self, pool: DatabasePool) -> None:
        """execute() passes args to cursor.execute."""
        rows = [{"id": 42}]
        cursor = self._make_connected_pool(pool, rows)
        await pool.execute("SELECT * FROM test WHERE id = %s", (42,))
        cursor.execute.assert_awaited_once_with("SELECT * FROM test WHERE id = %s", (42,))

    async def test_execute_returns_empty_list_when_no_description(
        self, pool: DatabasePool
    ) -> None:
        """execute() returns [] for queries with no result set (INSERT, UPDATE)."""
        mock_cursor = MagicMock()
        mock_cursor.__aenter__ = AsyncMock(return_value=mock_cursor)
        mock_cursor.__aexit__ = AsyncMock(return_value=False)
        mock_cursor.execute = AsyncMock()
        mock_cursor.fetchall = AsyncMock(return_value=[])
        mock_cursor.description = None  # No result set

        mock_conn = MagicMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.cursor = MagicMock(return_value=mock_cursor)

        mock_pool = MagicMock()
        mock_pool.acquire = MagicMock(return_value=mock_conn)
        pool._pool = mock_pool

        result = await pool.execute("INSERT INTO test VALUES (%s)", (1,))
        assert result == []


class TestDatabasePoolExecuteMany:
    async def test_execute_many_raises_if_not_connected(self, pool: DatabasePool) -> None:
        """execute_many() raises RuntimeError if pool not connected."""
        with pytest.raises(RuntimeError, match="not connected"):
            await pool.execute_many("INSERT INTO t VALUES (%s)", [(1,), (2,)])

    async def test_execute_many_returns_rowcount(self, pool: DatabasePool) -> None:
        """execute_many() returns the rowcount."""
        mock_cursor = MagicMock()
        mock_cursor.__aenter__ = AsyncMock(return_value=mock_cursor)
        mock_cursor.__aexit__ = AsyncMock(return_value=False)
        mock_cursor.executemany = AsyncMock()
        mock_cursor.rowcount = 3

        mock_conn = MagicMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.cursor = MagicMock(return_value=mock_cursor)

        mock_pool = MagicMock()
        mock_pool.acquire = MagicMock(return_value=mock_conn)
        pool._pool = mock_pool

        result = await pool.execute_many(
            "INSERT INTO t VALUES (%s)", [(1,), (2,), (3,)]
        )
        assert result == 3
        mock_cursor.executemany.assert_awaited_once_with(
            "INSERT INTO t VALUES (%s)", [(1,), (2,), (3,)]
        )


class TestDatabasePoolHealthCheck:
    async def test_health_check_returns_true_when_healthy(
        self, pool: DatabasePool
    ) -> None:
        """health_check() returns True when SELECT 1 succeeds."""
        rows = [{"1": 1}]
        mock_cursor = MagicMock()
        mock_cursor.__aenter__ = AsyncMock(return_value=mock_cursor)
        mock_cursor.__aexit__ = AsyncMock(return_value=False)
        mock_cursor.execute = AsyncMock()
        mock_cursor.fetchall = AsyncMock(return_value=rows)
        mock_cursor.description = True

        mock_conn = MagicMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.cursor = MagicMock(return_value=mock_cursor)

        mock_pool = MagicMock()
        mock_pool.acquire = MagicMock(return_value=mock_conn)
        pool._pool = mock_pool

        result = await pool.health_check()
        assert result is True

    async def test_health_check_returns_false_on_exception(
        self, pool: DatabasePool
    ) -> None:
        """health_check() returns False when an exception is raised."""
        # Pool not connected — execute will raise RuntimeError
        result = await pool.health_check()
        assert result is False

    async def test_health_check_returns_false_when_empty_result(
        self, pool: DatabasePool
    ) -> None:
        """health_check() returns False when SELECT 1 returns no rows."""
        mock_cursor = MagicMock()
        mock_cursor.__aenter__ = AsyncMock(return_value=mock_cursor)
        mock_cursor.__aexit__ = AsyncMock(return_value=False)
        mock_cursor.execute = AsyncMock()
        mock_cursor.fetchall = AsyncMock(return_value=[])
        mock_cursor.description = None

        mock_conn = MagicMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.cursor = MagicMock(return_value=mock_cursor)

        mock_pool = MagicMock()
        mock_pool.acquire = MagicMock(return_value=mock_conn)
        pool._pool = mock_pool

        result = await pool.health_check()
        assert result is False
