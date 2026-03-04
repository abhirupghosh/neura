"""Repository for the linear_teams cache table."""

from __future__ import annotations

from neura.db.repositories.base import BaseRepository


class LinearTeamRepository(BaseRepository):
    """CRUD operations for cached Linear teams."""

    TABLE = "linear_teams"

    async def list_all(self) -> list[dict]:
        """List all cached teams."""
        return await self._execute(f"SELECT * FROM {self.TABLE} ORDER BY name")

    async def upsert(self, *, team_id: str, name: str, key: str = "") -> dict:
        """Insert or update a cached team."""
        existing = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s", (team_id,)
        )
        if existing:
            await self._execute(
                f"UPDATE {self.TABLE} SET name=%s, `key`=%s WHERE id=%s",
                (name, key, team_id),
            )
            return {**existing[0], "name": name, "key": key}

        await self._execute(
            f"INSERT INTO {self.TABLE} (id, name, `key`) VALUES (%s, %s, %s)",
            (team_id, name, key),
        )
        return {"id": team_id, "name": name, "key": key}
