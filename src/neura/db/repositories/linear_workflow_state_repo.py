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
        """Insert or update multiple workflow states. Returns count processed."""
        count = 0
        for state in states:
            state_id = state.get("id", "")
            if not state_id:
                continue

            existing = await self._execute(
                f"SELECT id FROM {self.TABLE} WHERE id = %s", (state_id,)
            )
            if existing:
                await self._execute(
                    f"UPDATE {self.TABLE} SET team_id=%s, name=%s, type=%s, "
                    "position=%s, color=%s WHERE id=%s",
                    (
                        state.get("team_id", ""),
                        state.get("name", ""),
                        state.get("type", "unstarted"),
                        state.get("position", 0),
                        state.get("color", ""),
                        state_id,
                    ),
                )
            else:
                await self._execute(
                    f"INSERT INTO {self.TABLE} (id, team_id, name, type, position, color)"
                    " VALUES (%s, %s, %s, %s, %s, %s)",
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
