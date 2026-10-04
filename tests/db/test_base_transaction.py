"""Tests for BaseRepository._transaction() context manager."""

from __future__ import annotations

import copy
import pickle
from unittest.mock import AsyncMock, MagicMock

import pytest

from neura.db.connection import DatabasePool, PoolNotConnectedError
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


class _FakePostgresTransaction:
    def __init__(self) -> None:
        self.started = False
        self.committed = False
        self.rolled_back = False

    async def start(self) -> None:
        self.started = True

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        self.rolled_back = True


class _FakePostgresConnection:
    def __init__(self) -> None:
        self.tx = _FakePostgresTransaction()
        self.fetch_calls: list[tuple[str, tuple]] = []
        self.execute_calls: list[tuple[str, tuple]] = []
        self.fetch_rows: list[dict] = [{"role": "owner"}, {"role": "editor"}]
        self.execute_status = "UPDATE 3"

    def transaction(self) -> _FakePostgresTransaction:
        return self.tx

    async def fetch(self, query: str, *args) -> list[dict]:
        self.fetch_calls.append((query, args))
        return self.fetch_rows

    async def execute(self, query: str, *args) -> str:
        self.execute_calls.append((query, args))
        return self.execute_status


def _make_postgres_db() -> tuple[MagicMock, _FakePostgresConnection]:
    conn = _FakePostgresConnection()
    mock_pool = MagicMock()
    mock_pool.acquire.return_value = _AsyncCM(conn)

    db = MagicMock()
    db.pool = mock_pool
    db.dialect = "postgres"
    return db, conn


class TestTransaction:
    @pytest.mark.asyncio
    async def test_happy_path_commits(self) -> None:
        """On success the transaction calls begin then commit."""
        db, mock_conn = _make_postgres_db()

        repo = BaseRepository(db)
        async with repo._transaction() as (_conn, cur):
            await cur.execute("INSERT INTO t VALUES (%s)", ("v",))

        assert mock_conn.tx.started is True
        assert mock_conn.tx.committed is True
        assert mock_conn.tx.rolled_back is False
        assert mock_conn.execute_calls == [("INSERT INTO t VALUES ($1)", ("v",))]

    @pytest.mark.asyncio
    async def test_exception_rolls_back(self) -> None:
        """On exception the transaction calls rollback and re-raises."""
        db, mock_conn = _make_postgres_db()

        repo = BaseRepository(db)
        with pytest.raises(RuntimeError, match="boom"):
            async with repo._transaction() as (_conn, _cur):
                raise RuntimeError("boom")

        assert mock_conn.tx.started is True
        assert mock_conn.tx.rolled_back is True
        assert mock_conn.tx.committed is False

    @pytest.mark.asyncio
    async def test_pool_not_connected_raises(self) -> None:
        """When pool is None, _transaction raises PoolNotConnectedError immediately.

        The subclass, not a bare ``RuntimeError``: routes map it to 503
        ("database unavailable") rather than letting it surface as a 500.
        """
        db = MagicMock()
        db.pool = None

        repo = BaseRepository(db)
        with pytest.raises(PoolNotConnectedError, match="Database pool not connected"):
            async with repo._transaction() as (_conn, _cur):
                pass  # pragma: no cover

    @pytest.mark.asyncio
    async def test_postgres_transaction_translates_placeholders_and_commits(self) -> None:
        """Postgres transactions expose the cursor methods repo code expects."""
        db, conn = _make_postgres_db()
        repo = BaseRepository(db)

        async with repo._transaction() as (_conn, cur):
            await cur.execute("SELECT role FROM t WHERE id = %s FOR UPDATE", ("u1",))
            first = await cur.fetchone()
            rest = await cur.fetchall()
            await cur.execute("UPDATE t SET role = %s WHERE id = %s", ("editor", "u1"))

            assert first == {"role": "owner"}
            assert rest == [{"role": "editor"}]
            assert cur.rowcount == 3

        assert conn.fetch_calls == [("SELECT role FROM t WHERE id = $1 FOR UPDATE", ("u1",))]
        assert conn.execute_calls == [("UPDATE t SET role = $1 WHERE id = $2", ("editor", "u1"))]
        assert conn.tx.started is True
        assert conn.tx.committed is True
        assert conn.tx.rolled_back is False

    @pytest.mark.asyncio
    async def test_postgres_transaction_fetches_insert_returning_rows(self) -> None:
        db, conn = _make_postgres_db()
        conn.fetch_rows = [{"id": 42}]
        repo = BaseRepository(db)

        async with repo._transaction() as (_conn, cur):
            await cur.execute(
                "INSERT INTO redactions (target_id) VALUES (%s) RETURNING id", ("u1",)
            )
            row = await cur.fetchone()

        assert row == {"id": 42}
        assert conn.fetch_calls == [
            ("INSERT INTO redactions (target_id) VALUES ($1) RETURNING id", ("u1",))
        ]
        assert conn.execute_calls == []

    @pytest.mark.asyncio
    async def test_postgres_transaction_rolls_back_on_exception(self) -> None:
        db, conn = _make_postgres_db()
        repo = BaseRepository(db)

        with pytest.raises(RuntimeError, match="boom"):
            async with repo._transaction() as (_conn, _cur):
                raise RuntimeError("boom")

        assert conn.tx.started is True
        assert conn.tx.committed is False
        assert conn.tx.rolled_back is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("execute", ("SELECT 1",)),
        ("execute_many", ("INSERT INTO t VALUES (%s)", [(1,)])),
        ("fetchval_postgres", ("SELECT 1",)),
    ],
)
async def test_an_unconnected_pool_raises_pool_not_connected(method: str, args: tuple) -> None:
    """Every ``DatabasePool`` entry point raises the subclass callers map to 503."""
    pool = DatabasePool()
    assert pool._pool is None
    with pytest.raises(PoolNotConnectedError, match="Database pool not connected"):
        await getattr(pool, method)(*args)


def test_pool_not_connected_error_round_trips_through_pickle_and_copy() -> None:
    """arq pickles a failed job's exception; a rebuild failure would mask the real error."""
    err = PoolNotConnectedError()
    for clone in (pickle.loads(pickle.dumps(err)), copy.copy(err), copy.deepcopy(err)):
        assert type(clone) is PoolNotConnectedError
        assert str(clone) == "Database pool not connected"
        assert isinstance(clone, RuntimeError)
