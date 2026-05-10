"""Tests for DatabasePool with mocked aiomysql (NEURA-269) and asyncpg (Phase 0a)."""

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

    async def test_execute_returns_empty_list_when_no_description(self, pool: DatabasePool) -> None:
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

        result = await pool.execute_many("INSERT INTO t VALUES (%s)", [(1,), (2,), (3,)])
        assert result == 3
        mock_cursor.executemany.assert_awaited_once_with(
            "INSERT INTO t VALUES (%s)", [(1,), (2,), (3,)]
        )


class TestDatabasePoolHealthCheck:
    async def test_health_check_returns_true_when_healthy(self, pool: DatabasePool) -> None:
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

    async def test_health_check_returns_false_on_exception(self, pool: DatabasePool) -> None:
        """health_check() returns False when an exception is raised."""
        # Pool not connected — execute will raise RuntimeError
        result = await pool.health_check()
        assert result is False

    async def test_health_check_returns_false_when_empty_result(self, pool: DatabasePool) -> None:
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


class TestDatabasePoolDialect:
    """Phase 0a — dialect-aware pool selection (Postgres opt-in)."""

    def test_default_dialect_is_mysql(self) -> None:
        """A pool constructed without dialect= defaults to mysql."""
        pool = DatabasePool(host="h", port=3306, user="u", password="p", db="d")
        assert pool.dialect == "mysql"

    def test_explicit_postgres_dialect(self) -> None:
        """dialect='postgres' is accepted and surfaced via the property."""
        pool = DatabasePool(host="h", port=5432, user="u", password="p", db="d", dialect="postgres")
        assert pool.dialect == "postgres"

    def test_invalid_dialect_raises(self) -> None:
        """An unknown dialect string is rejected at construction time."""
        with pytest.raises(ValueError, match="dialect must be one of"):
            DatabasePool(host="h", port=5432, user="u", password="p", db="d", dialect="oracle")


class TestDatabasePoolPostgres:
    """Phase 0a — Postgres pool creation + Step 3 NotImplementedError stubs."""

    @pytest.fixture
    def pg_pool(self) -> DatabasePool:
        return DatabasePool(
            host="pg.host",
            port=5432,
            user="pg_user",
            password="pg_pass",
            db="pg_db",
            dialect="postgres",
        )

    async def test_connect_creates_asyncpg_pool(self, pg_pool: DatabasePool) -> None:
        """connect() routes to asyncpg.create_pool with the right kwargs."""
        fake_pool = MagicMock()
        with patch("neura.db.connection.asyncpg.create_pool", new_callable=AsyncMock) as mock_cp:
            mock_cp.return_value = fake_pool
            await pg_pool.connect()
            mock_cp.assert_awaited_once()
            kwargs = mock_cp.call_args[1]
            assert kwargs["host"] == "pg.host"
            assert kwargs["port"] == 5432
            assert kwargs["user"] == "pg_user"
            assert kwargs["password"] == "pg_pass"
            assert kwargs["database"] == "pg_db"
            assert kwargs["min_size"] == 1
            assert kwargs["max_size"] == 10
            assert "ssl" not in kwargs  # ssl=None should not pass an ssl kwarg
        assert pg_pool.pool is fake_pool

    async def test_connect_passes_ssl_when_set(self) -> None:
        """ssl='require' is forwarded to asyncpg.create_pool as the ``ssl`` kwarg."""
        pool = DatabasePool(
            host="pg.host",
            port=5432,
            user="pg_user",
            password="pg_pass",
            db="pg_db",
            dialect="postgres",
            ssl="require",
        )
        fake_pool = MagicMock()
        with patch("neura.db.connection.asyncpg.create_pool", new_callable=AsyncMock) as mock_cp:
            mock_cp.return_value = fake_pool
            await pool.connect()
            kwargs = mock_cp.call_args[1]
            assert kwargs["ssl"] == "require"

    async def test_connect_omits_ssl_when_falsy(self) -> None:
        """ssl='' or ssl=None is treated identically — no ssl kwarg passed."""
        for falsy in (None, ""):
            pool = DatabasePool(
                host="pg.host",
                port=5432,
                user="pg_user",
                password="pg_pass",
                db="pg_db",
                dialect="postgres",
                ssl=falsy,
            )
            fake_pool = MagicMock()
            with patch(
                "neura.db.connection.asyncpg.create_pool", new_callable=AsyncMock
            ) as mock_cp:
                mock_cp.return_value = fake_pool
                await pool.connect()
                assert "ssl" not in mock_cp.call_args[1]

    async def test_disconnect_awaits_close(self, pg_pool: DatabasePool) -> None:
        """asyncpg pool.close() is awaitable, so disconnect() must await it."""
        fake_pool = MagicMock()
        fake_pool.close = AsyncMock()
        pg_pool._pool = fake_pool
        await pg_pool.disconnect()
        fake_pool.close.assert_awaited_once()
        assert pg_pool.pool is None

    async def test_execute_select_returns_dicts(self, pg_pool: DatabasePool) -> None:
        """SELECT routes to asyncpg ``fetch`` and returns a list of dicts."""
        mock_conn = MagicMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.fetch = AsyncMock(return_value=[{"id": 1, "name": "a"}])

        mock_pool = MagicMock()
        mock_pool.acquire = MagicMock(return_value=mock_conn)
        pg_pool._pool = mock_pool

        rows = await pg_pool.execute("SELECT * FROM users WHERE id = %s", (1,))
        assert rows == [{"id": 1, "name": "a"}]
        # %s placeholder is rewritten to $1 for asyncpg.
        mock_conn.fetch.assert_awaited_once_with("SELECT * FROM users WHERE id = $1", 1)

    async def test_execute_non_select_returns_empty_list(self, pg_pool: DatabasePool) -> None:
        """INSERT/UPDATE routes to ``conn.execute`` and returns []."""
        mock_conn = MagicMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.execute = AsyncMock(return_value="INSERT 0 1")

        mock_pool = MagicMock()
        mock_pool.acquire = MagicMock(return_value=mock_conn)
        pg_pool._pool = mock_pool

        rows = await pg_pool.execute("DELETE FROM users WHERE id = %s", (5,))
        assert rows == []
        mock_conn.execute.assert_awaited_once_with("DELETE FROM users WHERE id = $1", 5)

    async def test_execute_placeholder_count_mismatch_raises(self, pg_pool: DatabasePool) -> None:
        """Wrong placeholder count is caught before hitting the wire."""
        pg_pool._pool = MagicMock()
        with pytest.raises(ValueError, match="placeholder mismatch"):
            await pg_pool.execute("SELECT * FROM t WHERE a = %s AND b = %s", (1,))

    async def test_execute_many_translates_placeholders(self, pg_pool: DatabasePool) -> None:
        """execute_many rewrites %s -> $N once and forwards via asyncpg.executemany."""
        mock_conn = MagicMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.executemany = AsyncMock()

        mock_pool = MagicMock()
        mock_pool.acquire = MagicMock(return_value=mock_conn)
        pg_pool._pool = mock_pool

        result = await pg_pool.execute_many(
            "INSERT INTO t (a, b) VALUES (%s, %s)",
            [(1, 2), (3, 4)],
        )
        assert result == 0  # asyncpg does not surface a count
        mock_conn.executemany.assert_awaited_once_with(
            "INSERT INTO t (a, b) VALUES ($1, $2)", [(1, 2), (3, 4)]
        )

    async def test_execute_many_empty_args_returns_zero(self, pg_pool: DatabasePool) -> None:
        """No args at all is a no-op (avoid asyncpg trying to infer types)."""
        pg_pool._pool = MagicMock()
        result = await pg_pool.execute_many("INSERT INTO t (a) VALUES (%s)", [])
        assert result == 0

    async def test_health_check_uses_fetchval(self, pg_pool: DatabasePool) -> None:
        """Postgres health_check() runs SELECT 1 via asyncpg fetchval."""
        mock_conn = MagicMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.fetchval = AsyncMock(return_value=1)

        mock_pool = MagicMock()
        mock_pool.acquire = MagicMock(return_value=mock_conn)
        pg_pool._pool = mock_pool

        assert await pg_pool.health_check() is True
        mock_conn.fetchval.assert_awaited_once_with("SELECT 1")

    async def test_health_check_returns_false_when_disconnected(
        self, pg_pool: DatabasePool
    ) -> None:
        """A disconnected Postgres pool reports unhealthy without raising."""
        assert pg_pool.pool is None
        assert await pg_pool.health_check() is False


class TestPlaceholderTranslation:
    """Phase 0a Step 3 — `%s -> $N` rewriter that lets MySQL repos run on asyncpg."""

    def test_no_placeholders_passthrough(self) -> None:
        from neura.db.connection import _translate_placeholders, translate_placeholders

        assert _translate_placeholders("SELECT 1", 0) == "SELECT 1"
        assert translate_placeholders("SELECT 1", 0) == "SELECT 1"

    def test_single_placeholder(self) -> None:
        from neura.db.connection import _translate_placeholders

        assert (
            _translate_placeholders("SELECT * FROM t WHERE id = %s", 1)
            == "SELECT * FROM t WHERE id = $1"
        )

    def test_multiple_placeholders_numbered_in_order(self) -> None:
        from neura.db.connection import _translate_placeholders

        assert (
            _translate_placeholders("INSERT INTO t (a, b, c) VALUES (%s, %s, %s)", 3)
            == "INSERT INTO t (a, b, c) VALUES ($1, $2, $3)"
        )

    def test_count_mismatch_raises(self) -> None:
        from neura.db.connection import _translate_placeholders

        with pytest.raises(ValueError, match="placeholder mismatch"):
            _translate_placeholders("WHERE a = %s AND b = %s", 1)


class TestLooksLikeSelect:
    """Heuristic that decides whether to call asyncpg ``fetch`` or ``execute``."""

    def test_select_detected(self) -> None:
        from neura.db.connection import _looks_like_select

        assert _looks_like_select("SELECT 1") is True
        assert _looks_like_select("  select * from t") is True

    def test_with_cte_detected(self) -> None:
        from neura.db.connection import _looks_like_select

        assert _looks_like_select("WITH x AS (SELECT 1) SELECT * FROM x") is True

    def test_insert_update_delete_not_select(self) -> None:
        from neura.db.connection import _looks_like_select

        assert _looks_like_select("INSERT INTO t VALUES (1)") is False
        assert _looks_like_select("UPDATE t SET a = 1") is False
        assert _looks_like_select("DELETE FROM t WHERE 1=1") is False

    def test_insert_returning_detected(self) -> None:
        from neura.db.connection import _looks_like_select, looks_like_select

        query = "INSERT INTO redactions (id) VALUES ($1) RETURNING id"
        assert _looks_like_select(query) is True
        assert looks_like_select(query) is True
