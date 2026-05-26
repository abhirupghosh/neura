"""Repository for the linear_issues cache table."""

from __future__ import annotations

from neura.db.repositories.base import BaseRepository, _validate_column_names
from neura.db.sql_dialect import upsert_sql


class LinearIssueRepository(BaseRepository):
    """CRUD operations for the linear_issues cache table."""

    TABLE = "linear_issues"

    async def get(self, issue_id: str) -> dict | None:
        """Fetch a single cached issue by Linear ``id`` or ``identifier``.

        The cache's primary key is Linear's internal UUID-ish ``id``
        (e.g. ``a1b2…``) but callers — agents, the orchestrator MCP,
        the frontend's ``/tickets/[ticketId]/board`` route — pass the
        human-readable ``identifier`` (e.g. ``NEU-1``). Try the id
        first, fall back to identifier so both forms resolve to the
        same row.
        """
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (issue_id,),
        )
        if rows:
            return rows[0]
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE identifier = %s",
            (issue_id,),
        )
        return rows[0] if rows else None

    async def upsert(self, *, issue_id: str, **fields: object) -> dict:
        """Insert or update a single cached issue (atomic)."""
        _validate_column_names(fields.keys())
        if not fields:
            return {"id": issue_id}

        insert_cols = ["id", *fields.keys()]
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=insert_cols,
            conflict_columns=["id"],
            update_columns=list(fields.keys()),
            dialect=self._dialect,
        )
        vals = [issue_id, *fields.values()]
        await self._execute(sql, tuple(vals))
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

        # Resolve identifier → real ``id`` (PK) before writing — ``get``
        # accepts either form, but the UPDATE clause must target the PK
        # or the write silently matches zero rows.
        real_id = existing.get("id", issue_id)
        values.append(real_id)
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
        real_id = existing.get("id", issue_id)
        await self._execute(
            f"UPDATE {self.TABLE} SET state_id = %s WHERE id = %s",
            (state_id, real_id),
        )
        return {**existing, "state_id": state_id}

    async def delete(self, issue_id: str) -> None:
        """Delete a cached issue.

        Resolves identifier → id via :meth:`get` so the caller can pass
        either form; falls back to the raw arg when the row doesn't
        exist (the DELETE then matches zero rows, which is the correct
        no-op).
        """
        existing = await self.get(issue_id)
        real_id = existing["id"] if existing else issue_id
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE id = %s",
            (real_id,),
        )

    async def delete_by_project(self, project_id: str) -> None:
        """Delete all cached issues for a project (before re-sync)."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE project_id = %s",
            (project_id,),
        )
