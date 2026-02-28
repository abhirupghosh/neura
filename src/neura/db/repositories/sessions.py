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
        rows = await self._execute(f"SELECT * FROM {self.TABLE} WHERE id = %s", (session_id,))
        return rows[0] if rows else None

    async def update_status(self, session_id: str, status: str) -> None:
        await self._execute(
            f"UPDATE {self.TABLE} SET status = %s WHERE id = %s",
            (status, session_id),
        )

    async def list_by_pr(self, repo_owner: str, repo_name: str, pr_number: int) -> list[dict]:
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

    async def get_by_agent_session_id(self, agent_sid: str) -> dict | None:
        """Fetch a session by its external agent session ID."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE agent_session_id = %s",
            (agent_sid,),
        )
        return rows[0] if rows else None

    async def update_agent_session_id(self, session_id: str, agent_sid: str) -> None:
        """Store the external agent session ID."""
        await self._execute(
            f"UPDATE {self.TABLE} SET agent_session_id = %s WHERE id = %s",
            (agent_sid, session_id),
        )

    async def update_exit_info(
        self,
        session_id: str,
        exit_code: int,
        cost: float | None,
        duration: int | None,
    ) -> None:
        """Record exit code, cost, and duration for a completed session."""
        await self._execute(
            f"UPDATE {self.TABLE} SET exit_code = %s, total_cost_usd = %s, "
            f"duration_ms = %s WHERE id = %s",
            (exit_code, cost, duration, session_id),
        )

    async def increment_resume_count(self, session_id: str) -> None:
        """Atomic increment of resume_count."""
        await self._execute(
            f"UPDATE {self.TABLE} SET resume_count = resume_count + 1 WHERE id = %s",
            (session_id,),
        )

    async def list_by_tool(self, tool: str) -> list[dict]:
        """List sessions filtered by CLI tool type."""
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE tool = %s ORDER BY created_at DESC",
            (tool,),
        )

    async def list_resumable(self) -> list[dict]:
        """List sessions that can be resumed (have agent_session_id and terminal status)."""
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE agent_session_id IS NOT NULL "
            "AND status IN ('completed', 'stopped') "
            "ORDER BY created_at DESC"
        )
