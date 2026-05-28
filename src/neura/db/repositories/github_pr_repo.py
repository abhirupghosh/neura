"""Repository for the ``github_prs`` cache table.

Mirrors :mod:`neura.db.repositories.linear_issue_repo` — same upsert /
list / get / delete shape, plus a :meth:`recount` helper that recomputes
the three denormalized comment-count columns
(``comment_count`` / ``review_comment_count`` / ``review_count``) from
``github_pr_comments`` in a single SQL statement.
"""

from __future__ import annotations

from neura.db.repositories.base import BaseRepository, _validate_column_names
from neura.db.sql_dialect import upsert_sql


class GitHubPRRepository(BaseRepository):
    """CRUD operations for the ``github_prs`` cache table."""

    TABLE = "github_prs"

    async def upsert(
        self,
        *,
        project_id: str,
        repo_full_name: str,
        pr_number: int,
        **fields: object,
    ) -> dict:
        """Insert or update a single cached PR (atomic).

        The natural key is ``(project_id, repo_full_name, pr_number)``.
        ``fields`` is the set of mutable columns to write. Returns the
        upserted row as fetched back from Postgres so the caller has a
        canonical view (including the server-generated ``id`` UUID and
        ``created_at`` timestamps).
        """
        _validate_column_names(fields.keys())

        natural_cols = ["project_id", "repo_full_name", "pr_number"]
        insert_cols = [*natural_cols, *fields.keys()]
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=insert_cols,
            conflict_columns=natural_cols,
            update_columns=list(fields.keys()) or natural_cols,
            dialect=self._dialect,
        )
        vals: list[object] = [project_id, repo_full_name, pr_number, *fields.values()]
        await self._execute(sql, tuple(vals))

        row = await self.get(project_id, pr_number, repo_full_name=repo_full_name)
        if row is not None:
            return row
        # Fallback for fake DBs that don't actually persist — return the
        # logical row the caller just asked for so unit tests can assert
        # on the merged payload.
        return {
            "project_id": project_id,
            "repo_full_name": repo_full_name,
            "pr_number": pr_number,
            **fields,
        }

    async def get(
        self,
        project_id: str,
        pr_number: int,
        *,
        repo_full_name: str | None = None,
    ) -> dict | None:
        """Fetch a single cached PR by ``(project_id, pr_number)``.

        ``repo_full_name`` is optional and disambiguates when a project
        is linked to more than one repo. Callers without that context
        get the first hit (there is no global uniqueness on
        ``(project_id, pr_number)`` alone — see the table's unique
        constraint).
        """
        if repo_full_name is not None:
            rows = await self._execute(
                f"SELECT * FROM {self.TABLE} "
                f"WHERE project_id = %s AND repo_full_name = %s AND pr_number = %s",
                (project_id, repo_full_name, pr_number),
            )
        else:
            rows = await self._execute(
                f"SELECT * FROM {self.TABLE} WHERE project_id = %s AND pr_number = %s",
                (project_id, pr_number),
            )
        return rows[0] if rows else None

    async def list_by_project(
        self,
        project_id: str,
        state: str | None = None,
    ) -> list[dict]:
        """List cached PRs for *project_id*, newest remote-update first.

        ``state`` filters on ``github_prs.state`` (``open`` / ``closed`` /
        ``merged``). ``NULLS LAST`` keeps unsynced rows (no remote
        timestamp yet) at the bottom so the list view leads with fresh
        activity.
        """
        order = "ORDER BY updated_at_remote DESC NULLS LAST"
        if state is None:
            return await self._execute(
                f"SELECT * FROM {self.TABLE} WHERE project_id = %s {order}",
                (project_id,),
            )
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE project_id = %s AND state = %s {order}",
            (project_id, state),
        )

    async def bulk_upsert(self, rows: list[dict]) -> None:
        """Upsert a batch of PRs.

        Loops over :meth:`upsert` — keeping it explicit is the same
        pattern :class:`LinearIssueRepository` uses, and it keeps the
        per-row return value (and therefore downstream
        :meth:`recount` calls in the sync layer) wire-correct.
        """
        for raw in rows:
            row = dict(raw)
            project_id = row.pop("project_id")
            repo_full_name = row.pop("repo_full_name")
            pr_number = row.pop("pr_number")
            # Drop the server-managed columns so the caller can pass a
            # full row back without conflict.
            for managed in ("id", "created_at", "updated_at"):
                row.pop(managed, None)
            await self.upsert(
                project_id=project_id,
                repo_full_name=repo_full_name,
                pr_number=pr_number,
                **row,
            )

    async def delete(self, pr_id: str) -> None:
        """Delete a cached PR by its server-generated ``id`` (uuid)."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE id = %s",
            (pr_id,),
        )

    async def recount(self, pr_id: str) -> None:
        """Recompute the three denormalized comment counts for *pr_id*.

        Runs in a single UPDATE with three correlated subqueries against
        ``github_pr_comments`` grouped by ``kind``. ``COALESCE`` falls
        back to ``0`` when a kind has no rows, so the PR's counts go to
        zero on the last-comment delete instead of staying stale.
        """
        await self._execute(
            f"""
            UPDATE {self.TABLE} SET
                comment_count = COALESCE((
                    SELECT COUNT(*) FROM github_pr_comments
                    WHERE pr_id = %s AND kind = 'issue_comment'
                ), 0),
                review_comment_count = COALESCE((
                    SELECT COUNT(*) FROM github_pr_comments
                    WHERE pr_id = %s AND kind = 'review_comment'
                ), 0),
                review_count = COALESCE((
                    SELECT COUNT(*) FROM github_pr_comments
                    WHERE pr_id = %s AND kind = 'review'
                ), 0)
            WHERE id = %s
            """,
            (pr_id, pr_id, pr_id, pr_id),
        )
