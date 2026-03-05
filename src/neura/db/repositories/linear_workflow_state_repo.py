"""Repository for the linear_workflow_states cache table."""

from __future__ import annotations

from neura.db.repositories.base import BaseRepository


class LinearWorkflowStateRepository(BaseRepository):
    """CRUD operations for cached Linear workflow states."""

    TABLE = "linear_workflow_states"

    async def list_by_team(self, team_id: str) -> list[dict]:
        """List all workflow states for a team, ordered by position."""
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE team_id = %s ORDER BY position",
            (team_id,),
        )

    async def bulk_upsert(self, states: list[dict]) -> int:
        """Insert or update multiple workflow states (atomic). Returns count processed."""
        count = 0
        for state in states:
            state_id = state.get("id", "")
            if not state_id:
                continue

            await self._execute(
                f"INSERT INTO {self.TABLE} (id, team_id, name, type, position, color)"
                " VALUES (%s, %s, %s, %s, %s, %s)"
                " ON DUPLICATE KEY UPDATE team_id=VALUES(team_id),"
                " name=VALUES(name), type=VALUES(type),"
                " position=VALUES(position), color=VALUES(color)",
                (
                    state_id,
                    state.get("team_id", ""),
                    state.get("name", ""),
                    state.get("type", "unstarted"),
                    state.get("position", 0),
                    state.get("color", ""),
                ),
            )
            count += 1
        return count
