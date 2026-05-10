"""Repository for the linear_workflow_states cache table."""

from __future__ import annotations

from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql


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
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=["id", "team_id", "name", "type", "position", "color"],
            conflict_columns=["id"],
            update_columns=["team_id", "name", "type", "position", "color"],
            dialect=self._dialect,
        )
        count = 0
        for state in states:
            state_id = state.get("id", "")
            if not state_id:
                continue
            await self._execute(
                sql,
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
