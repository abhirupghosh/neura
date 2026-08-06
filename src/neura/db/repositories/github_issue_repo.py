"""Repository for the ``github_issues`` cache table.

Mirrors :mod:`neura.db.repositories.github_pr_repo` for plain GitHub
Issues (not PRs). Linked natural key is
``(project_id, repo_full_name, issue_number)``; unlinked rows use the
partial unique index ``uq_github_issues_unlinked_repo_number``.
"""

from __future__ import annotations

from neura.db.repositories.base import BaseRepository, _validate_column_names
from neura.db.sql_dialect import upsert_sql


class GitHubIssueRepository(BaseRepository):
    """CRUD operations for the ``github_issues`` cache table."""

    TABLE = "github_issues"
    SUMMARY_COLUMNS = (
        "id, project_id, repo_full_name, issue_number, github_id, node_id, "
        "title, state, state_reason, locked, author_login, author_avatar_url, "
        "assignees_json, labels_json, milestone_json, issue_type, "
        "parent_github_id, parent_issue_number, comments_count, url, "
        "created_at_remote, updated_at_remote, closed_at_remote, synced_at"
    )

    async def upsert(
        self,
        *,
        project_id: str | None,
        repo_full_name: str,
        issue_number: int,
        **fields: object,
    ) -> dict:
        """Insert or update a single cached issue (atomic)."""
        _validate_column_names(fields.keys())

        if project_id is not None:
            natural_cols = ["project_id", "repo_full_name", "issue_number"]
            insert_cols = [*natural_cols, *fields.keys()]
            sql = upsert_sql(
                table=self.TABLE,
                insert_columns=insert_cols,
                conflict_columns=natural_cols,
                update_columns=list(fields.keys()) or natural_cols,
                dialect=self._dialect,
            )
            vals: list[object] = [project_id, repo_full_name, issue_number, *fields.values()]
        else:
            insert_cols = ["project_id", "repo_full_name", "issue_number", *fields.keys()]
            placeholders = ", ".join(["%s"] * len(insert_cols))
            update_cols = list(fields.keys()) or ["repo_full_name"]
            update_sql = ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols)
            sql = (
                f"INSERT INTO {self.TABLE} ({', '.join(insert_cols)}) "
                f"VALUES ({placeholders}) "
                "ON CONFLICT (repo_full_name, issue_number) "
                "WHERE project_id IS NULL "
                f"DO UPDATE SET {update_sql}"
            )
            vals = [None, repo_full_name, issue_number, *fields.values()]

        await self._execute(sql, tuple(vals))

        row = await self.get(project_id, issue_number, repo_full_name=repo_full_name)
        if row is not None:
            return row
        return {
            "project_id": project_id,
            "repo_full_name": repo_full_name,
            "issue_number": issue_number,
            **fields,
        }

    async def get(
        self,
        project_id: str | None,
        issue_number: int,
        *,
        repo_full_name: str | None = None,
    ) -> dict | None:
        """Fetch a single cached issue by project + number (optional repo)."""
        project_clause = "project_id IS NULL" if project_id is None else "project_id = %s"
        if repo_full_name is not None:
            args: tuple[object, ...] = (
                (repo_full_name, issue_number)
                if project_id is None
                else (project_id, repo_full_name, issue_number)
            )
            rows = await self._execute(
                f"SELECT * FROM {self.TABLE} "
                f"WHERE {project_clause} AND repo_full_name = %s AND issue_number = %s",
                args,
            )
        else:
            args = (issue_number,) if project_id is None else (project_id, issue_number)
            rows = await self._execute(
                f"SELECT * FROM {self.TABLE} WHERE {project_clause} AND issue_number = %s",
                args,
            )
        return rows[0] if rows else None

    async def get_by_id(self, issue_id: str) -> dict | None:
        """Fetch a single cached issue by internal UUID."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (issue_id,),
        )
        return rows[0] if rows else None

    async def get_by_repo_number(
        self,
        repo_full_name: str,
        issue_number: int,
    ) -> dict | None:
        """Fetch any cached row for ``repo_full_name`` + ``issue_number``.

        Prefer linked (project_id IS NOT NULL) rows when duplicates exist
        (same natural key across multiple projects is rare; first match wins).
        Used by orchestrator assignee fan-out which only has ``owner/repo#n``.
        """
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE repo_full_name = %s AND issue_number = %s "
            "ORDER BY CASE WHEN project_id IS NULL THEN 1 ELSE 0 END, synced_at DESC NULLS LAST "
            "LIMIT 1",
            (repo_full_name, issue_number),
        )
        return rows[0] if rows else None

    async def list_by_project(
        self,
        project_id: str,
        *,
        state: str | None = None,
        repo_full_name: str | None = None,
        q: str | None = None,
        before_updated_at: str | None = None,
        before_id: str | None = None,
        limit: int | None = None,
        summary: bool = False,
    ) -> list[dict]:
        """List cached issues for *project_id*, newest remote-update first."""
        clauses = ["project_id = %s"]
        args: list[object] = [project_id]
        if state is not None:
            clauses.append("state = %s")
            args.append(state)
        if repo_full_name is not None:
            clauses.append("repo_full_name = %s")
            args.append(repo_full_name)
        if q is not None and q.strip():
            clauses.append("(title ILIKE %s OR body ILIKE %s)")
            like = f"%{q.strip()}%"
            args.extend([like, like])
        if before_id is not None:
            if before_updated_at is None:
                clauses.append("updated_at_remote IS NULL AND id < %s")
                args.append(before_id)
            else:
                clauses.append(
                    "(updated_at_remote < %s OR updated_at_remote IS NULL "
                    "OR (updated_at_remote = %s AND id < %s))"
                )
                args.extend([before_updated_at, before_updated_at, before_id])
        where = " AND ".join(clauses)
        limit_sql = ""
        if limit is not None:
            limit_sql = " LIMIT %s"
            args.append(limit)
        columns = self.SUMMARY_COLUMNS if summary else "*"
        return await self._execute(
            f"SELECT {columns} FROM {self.TABLE} WHERE {where} "
            "ORDER BY updated_at_remote DESC NULLS LAST, id DESC"
            f"{limit_sql}",
            tuple(args),
        )

    async def list_children(
        self,
        project_id: str,
        parent_issue_number: int,
        *,
        repo_full_name: str | None = None,
    ) -> list[dict]:
        """List direct sub-issues for a parent issue number."""
        clauses = ["project_id = %s", "parent_issue_number = %s"]
        args: list[object] = [project_id, parent_issue_number]
        if repo_full_name is not None:
            clauses.append("repo_full_name = %s")
            args.append(repo_full_name)
        return await self._execute(
            f"SELECT {self.SUMMARY_COLUMNS} FROM {self.TABLE} "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY issue_number ASC",
            tuple(args),
        )

    async def delete(
        self,
        project_id: str | None,
        repo_full_name: str,
        issue_number: int,
    ) -> None:
        """Delete a cached issue by natural key."""
        if project_id is None:
            await self._execute(
                f"DELETE FROM {self.TABLE} "
                "WHERE project_id IS NULL AND repo_full_name = %s AND issue_number = %s",
                (repo_full_name, issue_number),
            )
        else:
            await self._execute(
                f"DELETE FROM {self.TABLE} "
                "WHERE project_id = %s AND repo_full_name = %s AND issue_number = %s",
                (project_id, repo_full_name, issue_number),
            )

    async def recount(self, issue_id: str) -> None:
        """Recompute ``comments_count`` from ``github_issue_comments``."""
        await self._execute(
            f"UPDATE {self.TABLE} SET comments_count = ("
            "SELECT COUNT(*) FROM github_issue_comments WHERE issue_id = %s"
            ") WHERE id = %s",
            (issue_id, issue_id),
        )

    async def bulk_upsert(self, rows: list[dict]) -> None:
        """Upsert a batch of issues via :meth:`upsert`."""
        for raw in rows:
            row = dict(raw)
            project_id = row.pop("project_id", None)
            repo_full_name = row.pop("repo_full_name")
            issue_number = row.pop("issue_number")
            await self.upsert(
                project_id=project_id,
                repo_full_name=repo_full_name,
                issue_number=issue_number,
                **row,
            )
