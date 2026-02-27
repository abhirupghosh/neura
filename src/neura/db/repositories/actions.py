"""Agent action repository."""

from __future__ import annotations

from typing import Any

from neura.db.repositories.base import BaseRepository, _validate_column_names


class ActionRepository(BaseRepository):
    """CRUD operations for agent_actions table."""

    TABLE = "agent_actions"

    async def record(self, session_id: str, action_type: str, **kwargs: Any) -> int:
        _validate_column_names(kwargs.keys())
        cols = ["session_id", "action_type", *list(kwargs.keys())]
        placeholders = ", ".join(["%s"] * len(cols))
        col_names = ", ".join(cols)
        return await self._execute_insert(
            f"INSERT INTO {self.TABLE} ({col_names}) VALUES ({placeholders})",
            (session_id, action_type, *kwargs.values()),
        )

    async def list_by_session(self, session_id: str) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE session_id = %s ORDER BY created_at ASC",
            (session_id,),
        )

    async def get_token_totals(self, session_id: str) -> dict:
        rows = await self._execute(
            f"SELECT COALESCE(SUM(tokens_in), 0) as total_in, "
            f"COALESCE(SUM(tokens_out), 0) as total_out "
            f"FROM {self.TABLE} WHERE session_id = %s",
            (session_id,),
        )
        return rows[0] if rows else {"total_in": 0, "total_out": 0}
