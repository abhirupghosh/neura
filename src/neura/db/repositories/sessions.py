"""Agent session repository."""
from __future__ import annotations

from typing import Any

from neura.db.repositories.base import BaseRepository, _validate_column_names


class SessionRepository(BaseRepository):
    """CRUD operations for agent_sessions table."""

    TABLE = "agent_sessions"

    async def create(self, session_id: str, **kwargs: Any) -> dict:
        _validate_column_names(kwargs.keys())
        cols = ["id", *list(kwargs.keys())]
        placeholders = ", ".join(["%s"] * len(cols))
        col_names = ", ".join(cols)
        await self._execute(
            f"INSERT INTO {self.TABLE} ({col_names}) VALUES ({placeholders})",
            (session_id, *kwargs.values()),
        )
        return {"id": session_id, **kwargs}

    async def get(self, session_id: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s", (session_id,)
        )
        return rows[0] if rows else None

    async def update_status(self, session_id: str, status: str) -> None:
        await self._execute(
            f"UPDATE {self.TABLE} SET status = %s WHERE id = %s",
            (status, session_id),
        )

    async def list_by_pr(
        self, repo_owner: str, repo_name: str, pr_number: int
    ) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE repo_owner = %s AND repo_name = %s AND pr_number = %s "
            "ORDER BY created_at DESC",
            (repo_owner, repo_name, pr_number),
        )

    async def list_active(self) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE status IN ('running', 'waiting')"
        )
