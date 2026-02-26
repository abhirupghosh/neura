"""Task repository."""
from __future__ import annotations

from typing import Any

from neura.db.repositories.base import BaseRepository, _validate_column_names


class TaskRepository(BaseRepository):
    """CRUD operations for tasks table."""

    TABLE = "tasks"

    async def create(self, task_id: str, **kwargs: Any) -> dict:
        _validate_column_names(kwargs.keys())
        cols = ["id", *list(kwargs.keys())]
        placeholders = ", ".join(["%s"] * len(cols))
        col_names = ", ".join(cols)
        await self._execute(
            f"INSERT INTO {self.TABLE} ({col_names}) VALUES ({placeholders})",
            (task_id, *kwargs.values()),
        )
        return {"id": task_id, **kwargs}

    async def get(self, task_id: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s", (task_id,)
        )
        return rows[0] if rows else None

    async def update_status(self, task_id: str, status: str) -> None:
        await self._execute(
            f"UPDATE {self.TABLE} SET status = %s WHERE id = %s",
            (status, task_id),
        )

    async def list_by_repo(self, repo_owner: str, repo_name: str) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE repo_owner = %s AND repo_name = %s ORDER BY created_at DESC",
            (repo_owner, repo_name),
        )

    async def list_pending(self) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE status = 'pending' ORDER BY priority ASC, created_at ASC"
        )
