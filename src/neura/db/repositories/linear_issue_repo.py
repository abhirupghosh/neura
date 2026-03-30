"""Repository for the linear_issues cache table."""

from __future__ import annotations

from neura.db.repositories.base import BaseRepository, _validate_column_names


class LinearIssueRepository(BaseRepository):
    """CRUD operations for the linear_issues cache table."""

    TABLE = "linear_issues"

    async def get(self, issue_id: str) -> dict | None:
        """Fetch a single cached issue by Linear ID."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (issue_id,),
        )
        return rows[0] if rows else None

    async def upsert(self, *, issue_id: str, **fields: object) -> dict:
        """Insert or update a single cached issue (atomic)."""
        _validate_column_names(fields.keys())
        if not fields:
            return {"id": issue_id}

        cols = ["id"] + list(fields.keys())
        placeholders = ", ".join(["%s"] * len(cols))
        col_names = ", ".join(cols)
        vals = [issue_id] + list(fields.values())

        update_parts = [f"{col}=VALUES({col})" for col in fields]
        await self._execute(
            f"INSERT INTO {self.TABLE} ({col_names}) VALUES ({placeholders}) "
            f"ON DUPLICATE KEY UPDATE {', '.join(update_parts)}",
            tuple(vals),
        )
        return {"id": issue_id, **fields}

    async def bulk_upsert(self, issues: list[dict]) -> int:
        """Insert or update multiple issues. Returns count processed."""
        count = 0
        for raw in issues:
            issue = dict(raw)  # shallow copy — don't mutate the caller's data
            issue_id = issue.pop("id", issue.get("issue_id", ""))
            if not issue_id:
                continue
            issue.pop("issue_id", None)
            await self.upsert(issue_id=issue_id, **issue)
            count += 1
        return count

    async def list_by_project(self, project_id: str) -> list[dict]:
        """List all cached issues for a Linear project."""
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE project_id = %s ORDER BY sort_order",
            (project_id,),
        )

    async def list_by_team(self, team_id: str) -> list[dict]:
        """List all cached issues for a Linear team."""
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE team_id = %s ORDER BY sort_order",
            (team_id,),
        )

    async def list_by_state(self, state_id: str) -> list[dict]:
        """List all cached issues in a specific workflow state."""
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE state_id = %s ORDER BY sort_order",
            (state_id,),
        )

    async def update(self, issue_id: str, **fields: object) -> dict | None:
        """Update selected columns for an existing cached issue."""
        _validate_column_names(fields.keys())
        existing = await self.get(issue_id)
        if not existing:
            return None
        if not fields:
            return existing

        set_parts = []
        values: list[object] = []
        for col, val in fields.items():
            set_parts.append(f"{col}=%s")
            values.append(val)

        values.append(issue_id)
        await self._execute(
            f"UPDATE {self.TABLE} SET {', '.join(set_parts)} WHERE id = %s",
            tuple(values),
        )
        return {**existing, **fields}

    async def update_state(self, issue_id: str, state_id: str) -> dict | None:
        """Update just the state_id (for kanban drag)."""
        existing = await self.get(issue_id)
        if not existing:
            return None
        await self._execute(
            f"UPDATE {self.TABLE} SET state_id = %s WHERE id = %s",
            (state_id, issue_id),
        )
        return {**existing, "state_id": state_id}

    async def delete(self, issue_id: str) -> None:
        """Delete a cached issue."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE id = %s",
            (issue_id,),
        )

    async def delete_by_project(self, project_id: str) -> None:
        """Delete all cached issues for a project (before re-sync)."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE project_id = %s",
            (project_id,),
        )
