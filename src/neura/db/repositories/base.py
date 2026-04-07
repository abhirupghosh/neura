"""Base repository with common DB operations."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import aiomysql

if TYPE_CHECKING:
    from neura.db.connection import DatabasePool

_SAFE_COLUMN_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def _validate_column_names(names: Iterable[str]) -> None:
    """Raise ValueError if any name is not a safe SQL column identifier."""
    for name in names:
        if not _SAFE_COLUMN_RE.match(name):
            raise ValueError(f"Invalid column name: {name!r}")


class BaseRepository:
    """Base class for database repositories."""

    def __init__(self, db: DatabasePool) -> None:
        self._db = db

    async def _execute(self, query: str, args: tuple = ()) -> list[dict]:
        return await self._db.execute(query, args)

    async def _execute_insert(self, query: str, args: tuple = ()) -> int:
        """Execute an INSERT and return last insert id.

        Both the INSERT and LAST_INSERT_ID() query run on the same
        connection to avoid a race condition under concurrent load.
        """
        if not self._db.pool:
            raise RuntimeError("Database pool not connected")
        async with self._db.pool.acquire() as conn, conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(query, args)
            await cur.execute("SELECT LAST_INSERT_ID() as id")
            row = await cur.fetchone()
            return row["id"] if row else 0

    @asynccontextmanager
    async def _transaction(
        self,
    ) -> AsyncIterator[tuple[aiomysql.Connection, aiomysql.DictCursor]]:
        """Yield (conn, cursor) inside a transaction.

        Auto-commits on success, rolls back on error.  Use this for
        multi-table atomic operations that must succeed or fail together.
        """
        if not self._db.pool:
            raise RuntimeError("Database pool not connected")
        async with self._db.pool.acquire() as conn:
            await conn.begin()
            try:
                async with conn.cursor(aiomysql.DictCursor) as cur:
                    yield conn, cur
                await conn.commit()
            except Exception:
                await conn.rollback()
                raise
