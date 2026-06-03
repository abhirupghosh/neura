"""Repository for the ``github_pr_comments`` cache table.

Mirrors :class:`GitHubPRRepository` — one row per cached comment across
the three GitHub surfaces (``issue_comment`` / ``review_comment`` /
``review``). Natural key is ``(github_comment_id, kind)`` because
GitHub does not guarantee that comment IDs are unique across the three
APIs.
"""

from __future__ import annotations

from neura.db.repositories.base import BaseRepository, _validate_column_names
from neura.db.sql_dialect import upsert_sql


class GitHubPRCommentRepository(BaseRepository):
    """CRUD operations for the ``github_pr_comments`` cache table."""

    TABLE = "github_pr_comments"

    async def upsert(
        self,
        *,
        github_comment_id: int,
        kind: str,
        pr_id: str,
        **fields: object,
    ) -> dict:
        """Insert or update a single cached comment.

        Conflict target is ``(github_comment_id, kind)`` matching the
        unique constraint installed by migration ``040``.
        """
        _validate_column_names(fields.keys())

        natural_cols = ["github_comment_id", "kind"]
        # pr_id participates in the row but not in the conflict target —
        # if a comment ever moved PRs (it cannot, in practice), we'd
        # update the linkage too.
        insert_cols = [*natural_cols, "pr_id", *fields.keys()]
        update_cols = ["pr_id", *fields.keys()] if fields else ["pr_id"]
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=insert_cols,
            conflict_columns=natural_cols,
            update_columns=update_cols,
            dialect=self._dialect,
        )
        vals: list[object] = [github_comment_id, kind, pr_id, *fields.values()]
        await self._execute(sql, tuple(vals))

        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE github_comment_id = %s AND kind = %s",
            (github_comment_id, kind),
        )
        if rows:
            return rows[0]
        return {
            "github_comment_id": github_comment_id,
            "kind": kind,
            "pr_id": pr_id,
            **fields,
        }

    async def list_by_pr(
        self,
        pr_id: str,
        *,
        kind: str | None = None,
        after_created_at: str | None = None,
        after_id: str | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        """List comments for a PR oldest-first.

        ``created_at_remote ASC`` keeps the thread in posting order; the
        frontend then groups by ``kind`` for the three-section detail
        view.
        """
        clauses = ["pr_id = %s"]
        args: list[object] = [pr_id]
        if kind is not None:
            clauses.append("kind = %s")
            args.append(kind)
        if after_id is not None:
            if after_created_at is None:
                clauses.append("created_at_remote IS NULL AND id > %s")
                args.append(after_id)
            else:
                clauses.append(
                    "(created_at_remote > %s OR created_at_remote IS NULL "
                    "OR (created_at_remote = %s AND id > %s))"
                )
                args.extend([after_created_at, after_created_at, after_id])
        limit_sql = ""
        if limit is not None:
            limit_sql = " LIMIT %s"
            args.append(limit)
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE {' AND '.join(clauses)} "
            "ORDER BY created_at_remote ASC NULLS LAST, id ASC"
            f"{limit_sql}",
            tuple(args),
        )

    async def delete(self, github_comment_id: int, kind: str) -> None:
        """Delete a cached comment by its natural key.

        The webhook payload always carries ``(id, kind)`` for deletion
        events; we never need to resolve via the server-generated ``id``.
        """
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE github_comment_id = %s AND kind = %s",
            (github_comment_id, kind),
        )
