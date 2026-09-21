"""Repository for the ``github_issue_comments`` cache table.

Plain-issue conversation only. PR conversation stays in
``github_pr_comments``. Natural key is ``github_comment_id``.
"""

from __future__ import annotations

from datetime import datetime

from neura.db.repositories.base import BaseRepository, _validate_column_names
from neura.db.sql_dialect import upsert_sql


class GitHubIssueCommentRepository(BaseRepository):
    """CRUD operations for the ``github_issue_comments`` cache table."""

    TABLE = "github_issue_comments"

    async def upsert(
        self,
        *,
        github_comment_id: int,
        issue_id: str,
        **fields: object,
    ) -> dict:
        """Insert or update a single cached issue comment."""
        _validate_column_names(fields.keys())

        natural_cols = ["github_comment_id"]
        insert_cols = [*natural_cols, "issue_id", *fields.keys()]
        update_cols = ["issue_id", *fields.keys()] if fields else ["issue_id"]
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=insert_cols,
            conflict_columns=natural_cols,
            update_columns=update_cols,
            dialect=self._dialect,
        )
        vals: list[object] = [github_comment_id, issue_id, *fields.values()]
        await self._execute(sql, tuple(vals))

        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE github_comment_id = %s",
            (github_comment_id,),
        )
        if rows:
            return rows[0]
        return {
            "github_comment_id": github_comment_id,
            "issue_id": issue_id,
            **fields,
        }

    async def list_by_issue(
        self,
        issue_id: str,
        *,
        after_created_at: str | datetime | None = None,
        after_id: str | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        """List comments for an issue oldest-first.

        ``after_created_at`` is the keyset cursor's timestamp half and
        arrives as an aware ``datetime`` from
        :func:`neura.server.api_github._decode_comment_cursor` — asyncpg
        rejects a ``str`` against the ``timestamptz`` column.
        """
        clauses = ["issue_id = %s"]
        args: list[object] = [issue_id]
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

    async def delete(self, github_comment_id: int) -> None:
        """Delete a cached comment by GitHub comment id."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE github_comment_id = %s",
            (github_comment_id,),
        )
