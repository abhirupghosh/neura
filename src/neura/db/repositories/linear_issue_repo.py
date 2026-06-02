"""Repository for the linear_issues cache table."""

from __future__ import annotations

from neura.db.repositories.base import BaseRepository, _validate_column_names
from neura.db.sql_dialect import upsert_sql


class LinearIssueRepository(BaseRepository):
    """CRUD operations for the linear_issues cache table."""

    TABLE = "linear_issues"
    _LIST_ORDER = "ORDER BY sort_order, id"
    _SUMMARY_COLUMNS = (
        "id, identifier, title, state_id, state_name, state_type, "
        "assignee_id, assignee_name, priority, project_id, team_id, "
        "parent_id, labels_json, url, sort_order, created_at, updated_at"
    )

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

    async def get_summary(self, issue_id: str) -> dict | None:
        """Fetch a single cached issue without the heavy description column."""
        rows = await self._execute(
            f"SELECT {self._SUMMARY_COLUMNS} FROM {self.TABLE} WHERE id = %s",
            (issue_id,),
        )
        if rows:
            return rows[0]
        rows = await self._execute(
            f"SELECT {self._SUMMARY_COLUMNS} FROM {self.TABLE} WHERE identifier = %s",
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

    def _issue_list_where(
        self,
        *,
        project_id: str | None = None,
        team_id: str | None = None,
        state_id: str | None = None,
        q: str | None = None,
    ) -> tuple[str, list[object]]:
        clauses: list[str] = []
        values: list[object] = []
        if project_id:
            clauses.append("project_id = %s")
            values.append(project_id)
        if team_id:
            clauses.append("team_id = %s")
            values.append(team_id)
        if state_id:
            clauses.append("state_id = %s")
            values.append(state_id)
        if q:
            like = f"%{q.strip().lower()}%"
            if like != "%%":
                clauses.append(
                    "("
                    "LOWER(identifier) LIKE %s OR "
                    "LOWER(title) LIKE %s OR "
                    "LOWER(COALESCE(description, '')) LIKE %s"
                    ")"
                )
                values.extend([like, like, like])

        where_sql = " AND ".join(clauses) if clauses else "1=1"
        return where_sql, values

    async def list_filtered(
        self,
        *,
        project_id: str | None = None,
        team_id: str | None = None,
        state_id: str | None = None,
        q: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """List cached issues with SQL-side filters and optional pagination."""
        where_sql, values = self._issue_list_where(
            project_id=project_id,
            team_id=team_id,
            state_id=state_id,
            q=q,
        )
        sql = f"SELECT * FROM {self.TABLE} WHERE {where_sql} {self._LIST_ORDER}"
        if limit is not None:
            sql += " LIMIT %s OFFSET %s"
            values.extend([limit, max(offset, 0)])
        return await self._execute(sql, tuple(values))

    async def list_filtered_summaries(
        self,
        *,
        project_id: str | None = None,
        team_id: str | None = None,
        state_id: str | None = None,
        q: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """List cached issues with SQL-side filters and summary columns only."""
        where_sql, values = self._issue_list_where(
            project_id=project_id,
            team_id=team_id,
            state_id=state_id,
            q=q,
        )
        sql = (
            f"SELECT {self._SUMMARY_COLUMNS} FROM {self.TABLE} WHERE {where_sql} {self._LIST_ORDER}"
        )
        if limit is not None:
            sql += " LIMIT %s OFFSET %s"
            values.extend([limit, max(offset, 0)])
        return await self._execute(sql, tuple(values))

    async def count_filtered(
        self,
        *,
        project_id: str | None = None,
        team_id: str | None = None,
        state_id: str | None = None,
        q: str | None = None,
    ) -> int:
        """Count cached issues for the same filters used by ``list_filtered``."""
        where_sql, values = self._issue_list_where(
            project_id=project_id,
            team_id=team_id,
            state_id=state_id,
            q=q,
        )
        rows = await self._execute(
            f"SELECT COUNT(*) AS count FROM {self.TABLE} WHERE {where_sql}",
            tuple(values),
        )
        return int(rows[0]["count"]) if rows else 0

    async def list_by_project(
        self,
        project_id: str,
        *,
        state_id: str | None = None,
        q: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """List all cached issues for a Linear project."""
        return await self.list_filtered(
            project_id=project_id,
            state_id=state_id,
            q=q,
            limit=limit,
            offset=offset,
        )

    async def list_summaries_by_project(
        self,
        project_id: str,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """List project issues using only board-card summary columns."""
        return await self.list_filtered_summaries(
            project_id=project_id,
            limit=limit,
            offset=offset,
        )

    async def list_by_team(
        self,
        team_id: str,
        *,
        state_id: str | None = None,
        q: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """List all cached issues for a Linear team."""
        return await self.list_filtered(
            team_id=team_id,
            state_id=state_id,
            q=q,
            limit=limit,
            offset=offset,
        )

    async def list_summaries_by_team(
        self,
        team_id: str,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """List team issues using only board-card summary columns."""
        return await self.list_filtered_summaries(
            team_id=team_id,
            limit=limit,
            offset=offset,
        )

    async def list_child_summaries(
        self,
        parent_id: str,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """List direct child issues without description payloads."""
        sql = (
            f"SELECT {self._SUMMARY_COLUMNS} FROM {self.TABLE} "
            "WHERE parent_id = %s "
            f"{self._LIST_ORDER}"
        )
        values: list[object] = [parent_id]
        if limit is not None:
            sql += " LIMIT %s OFFSET %s"
            values.extend([limit, max(offset, 0)])
        return await self._execute(sql, tuple(values))

    async def list_team_root_summaries_with_child_counts(
        self,
        team_id: str,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """List root team issues plus direct child counts without descriptions."""
        columns = ", ".join(f"i.{col.strip()}" for col in self._SUMMARY_COLUMNS.split(","))
        pagination_sql = ""
        values: list[object] = [team_id, team_id]
        if limit is not None:
            pagination_sql = "LIMIT %s OFFSET %s"
            values.extend([limit, max(offset, 0)])
        return await self._execute(
            f"""
            SELECT {columns}, COALESCE(child_counts.child_count, 0) AS child_count
            FROM {self.TABLE} i
            LEFT JOIN (
                SELECT parent_id, COUNT(*) AS child_count
                FROM {self.TABLE}
                WHERE team_id = %s
                  AND parent_id IS NOT NULL
                  AND parent_id <> ''
                GROUP BY parent_id
            ) child_counts ON child_counts.parent_id = i.id
            WHERE i.team_id = %s
              AND (i.parent_id IS NULL OR i.parent_id = '')
            ORDER BY i.sort_order, i.id
            {pagination_sql}
            """,
            tuple(values),
        )

    async def list_by_state(
        self,
        state_id: str,
        *,
        project_id: str | None = None,
        team_id: str | None = None,
        q: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """List all cached issues in a specific workflow state."""
        return await self.list_filtered(
            project_id=project_id,
            team_id=team_id,
            state_id=state_id,
            q=q,
            limit=limit,
            offset=offset,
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
