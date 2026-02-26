"""Base repository with common DB operations."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from neura.db.connection import DatabasePool


class BaseRepository:
    """Base class for database repositories."""

    def __init__(self, db: DatabasePool) -> None:
        self._db = db

    async def _execute(self, query: str, args: tuple = ()) -> list[dict]:
        return await self._db.execute(query, args)

    async def _execute_insert(self, query: str, args: tuple = ()) -> int:
        """Execute an INSERT and return last insert id."""
        await self._db.execute(query, args)
        rows = await self._db.execute("SELECT LAST_INSERT_ID() as id")
        return rows[0]["id"] if rows else 0
