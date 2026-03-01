"""Browser test run repository."""

from __future__ import annotations

from typing import Any

from neura.db.repositories.base import BaseRepository, _validate_column_names


class BrowserTestRunRepository(BaseRepository):
    """CRUD operations for browser_test_runs table."""

    TABLE = "browser_test_runs"

    async def create(self, run_id: str, **kwargs: Any) -> dict:
        _validate_column_names(kwargs.keys())
        cols = ["id", *list(kwargs.keys())]
        placeholders = ", ".join(["%s"] * len(cols))
        col_names = ", ".join(cols)
        await self._execute(
            f"INSERT INTO {self.TABLE} ({col_names}) VALUES ({placeholders})",
            (run_id, *kwargs.values()),
        )
        return {"id": run_id, **kwargs}

    async def get(self, run_id: str) -> dict | None:
        rows = await self._execute(f"SELECT * FROM {self.TABLE} WHERE id = %s", (run_id,))
        return rows[0] if rows else None

    async def update_status(self, run_id: str, status: str, **kwargs: Any) -> None:
        _validate_column_names(kwargs.keys())
        extra = "".join(f", {k} = %s" for k in kwargs)
        await self._execute(
            f"UPDATE {self.TABLE} SET status = %s{extra} WHERE id = %s",
            (status, *kwargs.values(), run_id),
        )

    async def list_by_test(self, test_id: str, limit: int = 50) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE test_id = %s ORDER BY created_at DESC LIMIT %s",
            (test_id, limit),
        )

    async def list_recent(self, limit: int = 50) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} ORDER BY created_at DESC LIMIT %s",
            (limit,),
        )
