"""Repository for the linear_teams cache table."""

from __future__ import annotations

from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import quote_ident, upsert_sql


class LinearTeamRepository(BaseRepository):
    """CRUD operations for cached Linear teams."""

    TABLE = "linear_teams"

    async def list_all(self) -> list[dict]:
        """List all cached teams."""
        return await self._execute(f"SELECT * FROM {self.TABLE} ORDER BY name")

    async def list_with_issue_counts(self) -> list[dict]:
        """List cached teams with issue counts using one aggregate query."""
        key_col = quote_ident("key", self._dialect)
        return await self._execute(
            f"""
            SELECT t.id, t.name, t.{key_col} AS key, COUNT(i.id) AS issue_count
            FROM {self.TABLE} t
            LEFT JOIN linear_issues i ON i.team_id = t.id
            GROUP BY t.id, t.name, t.{key_col}
            ORDER BY t.name
            """
        )

    async def upsert(self, *, team_id: str, name: str, key: str = "") -> dict:
        """Insert or update a cached team (atomic).

        ``key`` is a reserved word in both MySQL and Postgres; the dialect
        helper picks the right quoting (backticks vs double quotes).
        """
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=["id", "name", "key"],
            conflict_columns=["id"],
            update_columns=["name", "key"],
            dialect=self._dialect,
            quoted_columns={"key"},
        )
        await self._execute(sql, (team_id, name, key))
        return {"id": team_id, "name": name, "key": key}
