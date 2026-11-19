"""Repository for the ``github_prs`` cache table.

Mirrors :mod:`neura.db.repositories.linear_issue_repo` — same upsert /
list / get / delete shape, plus a :meth:`recount` helper that recomputes
the three denormalized comment-count columns
(``comment_count`` / ``review_comment_count`` / ``review_count``) from
``github_pr_comments`` in a single SQL statement.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from neura.db.repositories.base import BaseRepository, _validate_column_names
from neura.db.repositories.github_pr_commit_repo import write_commits
from neura.db.sql_dialect import upsert_sql


class GitHubPRRepository(BaseRepository):
    """CRUD operations for the ``github_prs`` cache table."""

    TABLE = "github_prs"
    SUMMARY_COLUMNS = (
        "id, project_id, repo_full_name, pr_number, title, state, draft, "
        "author_login, author_avatar_url, base_branch, head_branch, additions, "
        "deletions, changed_files, comment_count, review_comment_count, review_count, "
        "url, created_at_remote, updated_at_remote, merged_at_remote, closed_at_remote"
    )

    async def upsert(
        self,
        *,
        project_id: str | None,
        repo_full_name: str,
        pr_number: int,
        only_if_newer: bool = False,
        **fields: object,
    ) -> dict:
        """Insert or update a single cached PR (atomic).

        ``only_if_newer`` (unlinked path only) keeps an existing row whose
        ``updated_at_remote`` is later than the one written: a delayed fetch
        never replaces a newer webhook snapshot.

        When ``project_id`` is non-null, the natural key is
        ``(project_id, repo_full_name, pr_number)`` — backed by the
        ``uq_github_prs_project_repo_number`` constraint from migration
        ``040``. When ``project_id`` is ``None`` (unlinked-repo path
        introduced in migration ``048``), idempotency is enforced via
        the partial unique index ``uq_github_prs_unlinked_repo_number``
        on ``(repo_full_name, pr_number) WHERE project_id IS NULL`` —
        we issue an ``ON CONFLICT`` against that partial index so
        repeated webhook upserts for the same unlinked PR collapse to a
        single row.

        ``fields`` is the set of mutable columns to write. Returns the
        upserted row as fetched back from Postgres so the caller has a
        canonical view (including the server-generated ``id`` UUID and
        ``created_at`` timestamps).
        """
        _validate_column_names(fields.keys())

        if project_id is not None:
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
        else:
            # Unlinked path: ON CONFLICT targets a partial unique index,
            # not a constraint by name. ``upsert_sql`` can't emit the
            # ``WHERE project_id IS NULL`` predicate, so we render the
            # SQL directly here. Same column set, same EXCLUDED-update
            # shape.
            insert_cols = ["project_id", "repo_full_name", "pr_number", *fields.keys()]
            placeholders = ", ".join(["%s"] * len(insert_cols))
            update_cols = list(fields.keys()) or ["repo_full_name"]
            update_sql = ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols)
            newer_only = (
                f" WHERE {self.TABLE}.updated_at_remote IS NULL "
                f"OR EXCLUDED.updated_at_remote >= {self.TABLE}.updated_at_remote"
                if only_if_newer
                else ""
            )
            sql = (
                f"INSERT INTO {self.TABLE} ({', '.join(insert_cols)}) "
                f"VALUES ({placeholders}) "
                "ON CONFLICT (repo_full_name, pr_number) "
                "WHERE project_id IS NULL "
                f"DO UPDATE SET {update_sql}{newer_only}"
            )
            vals = [None, repo_full_name, pr_number, *fields.values()]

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
        project_id: str | None,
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

        Passing ``project_id=None`` queries the unlinked row(s) — same
        shape as the upsert path introduced in migration ``048``. The
        SQL uses ``IS NULL`` because ``= NULL`` never matches in
        Postgres.
        """
        project_clause = "project_id IS NULL" if project_id is None else "project_id = %s"
        if repo_full_name is not None:
            args: tuple[object, ...] = (
                (repo_full_name, pr_number)
                if project_id is None
                else (project_id, repo_full_name, pr_number)
            )
            rows = await self._execute(
                f"SELECT * FROM {self.TABLE} "
                f"WHERE {project_clause} AND repo_full_name = %s AND pr_number = %s",
                args,
            )
        else:
            args = (pr_number,) if project_id is None else (project_id, pr_number)
            rows = await self._execute(
                f"SELECT * FROM {self.TABLE} WHERE {project_clause} AND pr_number = %s",
                args,
            )
        return rows[0] if rows else None

    async def list_by_project(
        self,
        project_id: str,
        state: str | None = None,
        before_updated_at: str | None = None,
        before_id: str | None = None,
        limit: int | None = None,
        summary: bool = False,
    ) -> list[dict]:
        """List cached PRs for *project_id*, newest remote-update first.

        ``state`` mirrors the org-wide PR list semantics: ``merged`` means
        ``merged_at_remote IS NOT NULL``, ``closed`` means closed and not
        merged, and other values filter ``github_prs.state`` directly.
        ``NULLS LAST`` keeps unsynced rows (no remote timestamp yet) at the
        bottom so the list view leads with fresh activity.
        """
        clauses = ["project_id = %s"]
        args: list[object] = [project_id]
        if state is not None:
            if state == "merged":
                clauses.append("merged_at_remote IS NOT NULL")
            elif state == "closed":
                clauses.append("state = %s AND merged_at_remote IS NULL")
                args.append("closed")
            else:
                clauses.append("state = %s")
                args.append(state)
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

    async def list_repos_summary(self) -> list[dict]:
        """Aggregate one row per distinct ``repo_full_name``.

        Returns rollup counts (``open_pr_count`` / ``closed_pr_count`` /
        ``merged_pr_count`` / ``total_pr_count``), the most recent
        ``updated_at_remote`` across the repo's PRs as
        ``last_activity_at`` (``NULLS LAST``), and the set of distinct
        ``project_id`` values that have a row for the repo as
        ``linked_project_ids``. Sorted by ``last_activity_at DESC NULLS
        LAST`` so the firehose UI leads with the most recently active
        repos.

        Single round-trip — uses conditional aggregation rather than
        N subqueries so the query stays cheap even with many repos.
        ``merged`` is defined as ``merged_at_remote IS NOT NULL``;
        ``closed`` is ``state='closed' AND merged_at_remote IS NULL``
        (a merged PR is also ``state='closed'`` on GitHub, but UX-wise
        a merged PR should not double-count as a closed one).
        """
        return await self._execute(
            f"""
            SELECT
                repo_full_name,
                COUNT(*) FILTER (WHERE state = 'open') AS open_pr_count,
                COUNT(*) FILTER (
                    WHERE state = 'closed' AND merged_at_remote IS NULL
                ) AS closed_pr_count,
                COUNT(*) FILTER (WHERE merged_at_remote IS NOT NULL) AS merged_pr_count,
                COUNT(*) AS total_pr_count,
                MAX(updated_at_remote) AS last_activity_at,
                ARRAY_AGG(DISTINCT project_id) AS linked_project_ids
            FROM {self.TABLE}
            GROUP BY repo_full_name
            ORDER BY MAX(updated_at_remote) DESC NULLS LAST, repo_full_name ASC
            """,
        )

    async def list_all(
        self,
        *,
        state: str | None = None,
        repo_full_name: str | None = None,
        author_login: str | None = None,
        before_updated_at: str | None = None,
        before_id: str | None = None,
        limit: int | None = None,
        summary: bool = False,
    ) -> list[dict]:
        """List cached PRs across all projects, newest remote-update first.

        Mirrors :meth:`list_by_project` but without the project filter.
        Used by the org-wide ``/api/repos/prs`` firehose endpoint.

        ``state='merged'`` is special-cased to ``merged_at_remote IS NOT
        NULL`` (the table stores merged PRs as ``state='closed'`` because
        that's what GitHub returns). ``state='closed'`` further filters
        on ``merged_at_remote IS NULL`` so merged PRs don't double-count
        as closed. ``state=None`` skips the state filter. ``author_login``
        is a case-insensitive substring match (``ILIKE``).
        """
        clauses: list[str] = []
        args: list[object] = []
        if state == "merged":
            clauses.append("merged_at_remote IS NOT NULL")
        elif state == "closed":
            clauses.append("state = %s AND merged_at_remote IS NULL")
            args.append("closed")
        elif state is not None:
            clauses.append("state = %s")
            args.append(state)
        if repo_full_name is not None:
            clauses.append("repo_full_name = %s")
            args.append(repo_full_name)
        if author_login is not None:
            clauses.append("author_login ILIKE %s")
            args.append(f"%{author_login}%")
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
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit_sql = ""
        if limit is not None:
            limit_sql = " LIMIT %s"
            args.append(limit)
        columns = self.SUMMARY_COLUMNS if summary else "*"
        return await self._execute(
            f"SELECT {columns} FROM {self.TABLE} {where} "
            f"ORDER BY updated_at_remote DESC NULLS LAST, id DESC"
            f"{limit_sql}",
            tuple(args),
        )

    async def update_by_number(
        self,
        *,
        repo_full_name: str,
        pr_number: int,
        **fields: object,
    ) -> None:
        """Patch every cached row for one GitHub PR, across all projects.

        ``github_prs`` fans one GitHub PR out to one row per linked project
        (plus a ``project_id IS NULL`` row). Per-PR details (size, SHAs,
        resume markers) are properties of the PR on GitHub, so the detail
        backfill fetches once and writes every copy in one statement.
        """
        if not fields:
            return
        _validate_column_names(fields.keys())
        assignments = ", ".join(f"{col} = %s" for col in fields)
        await self._execute(
            f"UPDATE {self.TABLE} SET {assignments} WHERE repo_full_name = %s AND pr_number = %s",
            (*fields.values(), repo_full_name, pr_number),
        )

    async def apply_details(
        self,
        *,
        repo_full_name: str,
        pr_number: int,
        fields: dict[str, Any],
        commits: Sequence[dict[str, Any]],
        prune: bool,
    ) -> int | None:
        """Atomically write one PR's detail snapshot, commits and resume marker.

        ``fields`` must carry the snapshot's ``updated_at_remote``. Inside one
        transaction the PR's rows are locked (``FOR UPDATE``) and the write is
        **rejected** when any copy already holds a newer ``updated_at_remote``
        -- e.g. a ``pull_request`` webhook landed a later push while this
        fetch was in flight. Applying the older snapshot would roll back
        ``head_sha`` / size and stamp ``details_synced_at`` over data it never
        saw, so the backfill would treat the row as fresh. A snapshot with no
        remote timestamp cannot prove it is current and is rejected whenever a
        stored copy has one.

        Returns the number of commits written, or ``None`` when the snapshot
        was rejected as stale (or no ``github_prs`` row exists yet); then
        nothing -- PR fields, commits or marker -- was written.
        """
        _validate_column_names(fields.keys())
        incoming = _aware(fields.get("updated_at_remote"))
        async with self._transaction() as (_conn, cur):
            await cur.execute(
                f"SELECT updated_at_remote FROM {self.TABLE} "
                "WHERE repo_full_name = %s AND pr_number = %s FOR UPDATE",
                (repo_full_name, pr_number),
            )
            stored = await cur.fetchall()
            if not stored:
                return None
            for row in stored:
                current = _aware(row.get("updated_at_remote"))
                if current is not None and (incoming is None or current > incoming):
                    return None

            async def _execute(query: str, args: tuple) -> None:
                await cur.execute(query, args)

            written = await write_commits(
                _execute,
                repo_full_name=repo_full_name,
                pr_number=pr_number,
                commits=commits,
                prune=prune,
            )
            assignments = ", ".join(f"{col} = %s" for col in fields)
            await cur.execute(
                f"UPDATE {self.TABLE} SET {assignments} "
                "WHERE repo_full_name = %s AND pr_number = %s",
                (*fields.values(), repo_full_name, pr_number),
            )
            return written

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


def _aware(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return None
