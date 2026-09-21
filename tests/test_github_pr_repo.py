"""Unit tests for ``GitHubPRRepository`` and ``GitHubPRCommentRepository``.

Mirrors :mod:`tests.db.test_linear_repos`. Uses an ``AsyncMock`` ``db``
stand-in so we exercise the SQL shape + return contract without booting
a real Postgres.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from neura.db.repositories.github_pr_comment_repo import GitHubPRCommentRepository
from neura.db.repositories.github_pr_repo import GitHubPRRepository


@pytest.fixture
def mock_db() -> AsyncMock:
    db = AsyncMock()
    db.execute = AsyncMock(return_value=[])
    db.pool = AsyncMock()
    db.dialect = "postgres"
    return db


# ----------------------------------------------------------------------
# GitHubPRRepository
# ----------------------------------------------------------------------


class TestGitHubPRRepoUpsert:
    async def test_insert_path_returns_persisted_row(self, mock_db: AsyncMock) -> None:
        """First-time upsert: INSERT runs, then we SELECT the row back."""
        repo = GitHubPRRepository(mock_db)
        persisted = {
            "id": "pr-uuid-1",
            "project_id": "p1",
            "repo_full_name": "abhirupghosh/neura",
            "pr_number": 42,
            "title": "Add foo",
            "state": "open",
        }
        mock_db.execute.side_effect = [
            [],  # the INSERT ... ON CONFLICT statement
            [persisted],  # SELECT in get()
        ]

        result = await repo.upsert(
            project_id="p1",
            repo_full_name="abhirupghosh/neura",
            pr_number=42,
            title="Add foo",
            state="open",
        )

        assert result == persisted
        # First call must be the upsert SQL.
        upsert_sql = mock_db.execute.call_args_list[0].args[0]
        assert "INSERT INTO github_prs" in upsert_sql
        assert "ON CONFLICT" in upsert_sql
        assert "project_id" in upsert_sql
        assert "repo_full_name" in upsert_sql
        assert "pr_number" in upsert_sql

    async def test_update_path_carries_new_fields(self, mock_db: AsyncMock) -> None:
        """Second upsert: ON CONFLICT DO UPDATE — verify update column list."""
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.side_effect = [
            [],  # upsert
            [
                {
                    "id": "pr-uuid-1",
                    "project_id": "p1",
                    "repo_full_name": "owner/repo",
                    "pr_number": 1,
                    "state": "merged",
                    "title": "Merged",
                }
            ],
        ]

        result = await repo.upsert(
            project_id="p1",
            repo_full_name="owner/repo",
            pr_number=1,
            state="merged",
            title="Merged",
        )

        assert result["state"] == "merged"
        upsert_sql = mock_db.execute.call_args_list[0].args[0]
        assert "DO UPDATE SET" in upsert_sql
        assert "state = EXCLUDED.state" in upsert_sql
        assert "title = EXCLUDED.title" in upsert_sql

    async def test_upsert_falls_back_when_select_empty(self, mock_db: AsyncMock) -> None:
        """If the post-write SELECT returns nothing (fake DB), return the merged payload."""
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.side_effect = [[], []]  # upsert, then SELECT miss

        result = await repo.upsert(
            project_id="p1",
            repo_full_name="o/r",
            pr_number=7,
            title="t",
        )

        assert result == {
            "project_id": "p1",
            "repo_full_name": "o/r",
            "pr_number": 7,
            "title": "t",
        }


class TestGitHubPRRepoQueries:
    async def test_get_hit(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.return_value = [{"id": "pr-uuid-1", "project_id": "p1", "pr_number": 12}]
        result = await repo.get("p1", 12)
        assert result is not None
        assert result["pr_number"] == 12

    async def test_get_miss(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.return_value = []
        result = await repo.get("p1", 99)
        assert result is None

    async def test_get_with_repo_full_name_uses_three_arg_where(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.get("p1", 1, repo_full_name="owner/repo")
        sql, args = mock_db.execute.call_args.args
        assert "AND repo_full_name = %s" in sql
        assert args == ("p1", "owner/repo", 1)

    async def test_list_by_project_no_state_filter(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.return_value = [{"id": "x", "project_id": "p1"}]
        result = await repo.list_by_project("p1")
        assert len(result) == 1
        sql, args = mock_db.execute.call_args.args
        assert "ORDER BY updated_at_remote DESC NULLS LAST" in sql
        assert "state" not in sql.split("ORDER BY")[0]  # no state clause before ORDER BY
        assert args == ("p1",)

    async def test_list_by_project_filters_open_state(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_by_project("p1", state="open")
        sql, args = mock_db.execute.call_args.args
        assert "AND state = %s" in sql
        assert args == ("p1", "open")

    async def test_list_by_project_filters_merged_by_merge_timestamp(
        self,
        mock_db: AsyncMock,
    ) -> None:
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_by_project("p1", state="merged")
        sql, args = mock_db.execute.call_args.args
        assert "AND merged_at_remote IS NOT NULL" in sql
        assert "state = %s" not in sql
        assert args == ("p1",)

    async def test_list_by_project_filters_closed_without_merged_rows(
        self,
        mock_db: AsyncMock,
    ) -> None:
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_by_project("p1", state="closed")
        sql, args = mock_db.execute.call_args.args
        assert "AND state = %s AND merged_at_remote IS NULL" in sql
        assert args == ("p1", "closed")

    async def test_list_by_project_applies_keyset_cursor_and_limit(
        self,
        mock_db: AsyncMock,
    ) -> None:
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_by_project(
            "p1",
            before_updated_at="2026-01-04T00:00:00+00:00",
            before_id="pr-2",
            limit=3,
        )
        sql, args = mock_db.execute.call_args.args
        assert "updated_at_remote < %s" in sql
        assert "updated_at_remote IS NULL" in sql
        assert "id < %s" in sql
        assert "LIMIT %s" in sql
        assert args == (
            "p1",
            "2026-01-04T00:00:00+00:00",
            "2026-01-04T00:00:00+00:00",
            "pr-2",
            3,
        )

    async def test_list_by_project_summary_projects_compact_columns(
        self,
        mock_db: AsyncMock,
    ) -> None:
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_by_project("p1", summary=True)
        sql, args = mock_db.execute.call_args.args
        assert "SELECT *" not in sql
        assert "body" not in sql
        assert "labels_json" not in sql
        assert "comment_count" in sql
        assert args == ("p1",)

    async def test_list_by_project_null_cursor_stays_in_null_partition(
        self,
        mock_db: AsyncMock,
    ) -> None:
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_by_project("p1", before_id="pr-null", limit=2)
        sql, args = mock_db.execute.call_args.args
        assert "updated_at_remote IS NULL AND id < %s" in sql
        assert args == ("p1", "pr-null", 2)


class TestGitHubPRRepoMutations:
    async def test_delete_targets_uuid_pk(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRRepository(mock_db)
        await repo.delete("pr-uuid-1")
        sql, args = mock_db.execute.call_args.args
        assert sql == "DELETE FROM github_prs WHERE id = %s"
        assert args == ("pr-uuid-1",)

    async def test_bulk_upsert_strips_server_columns(self, mock_db: AsyncMock) -> None:
        """Server-managed cols (id, created_at, updated_at) must be dropped before re-upsert."""
        repo = GitHubPRRepository(mock_db)
        mock_db.execute.return_value = []

        await repo.bulk_upsert(
            [
                {
                    "id": "should-be-dropped",
                    "created_at": "ignored",
                    "updated_at": "ignored",
                    "project_id": "p1",
                    "repo_full_name": "o/r",
                    "pr_number": 1,
                    "title": "t1",
                },
                {
                    "project_id": "p1",
                    "repo_full_name": "o/r",
                    "pr_number": 2,
                    "title": "t2",
                },
            ]
        )

        # Each row → 2 calls (upsert + SELECT in get()).
        assert mock_db.execute.call_count == 4
        # The first call's SQL must not name the server-managed columns.
        sql = mock_db.execute.call_args_list[0].args[0]
        assert "created_at" not in sql
        # ``id`` appears nowhere in the INSERT column list.
        cols_block = sql.split("VALUES")[0]
        assert " id" not in cols_block

    async def test_recount_runs_single_statement_with_three_subqueries(
        self, mock_db: AsyncMock
    ) -> None:
        repo = GitHubPRRepository(mock_db)
        await repo.recount("pr-uuid-1")
        sql, args = mock_db.execute.call_args.args
        assert "UPDATE github_prs" in sql
        assert sql.count("SELECT COUNT(*) FROM github_pr_comments") == 3
        assert "kind = 'issue_comment'" in sql
        assert "kind = 'review_comment'" in sql
        assert "kind = 'review'" in sql
        assert args == ("pr-uuid-1", "pr-uuid-1", "pr-uuid-1", "pr-uuid-1")


class TestGitHubPRRecountAccuracy:
    """End-to-end recount semantics against an in-memory fake DB.

    Inserts 2 issue_comments + 1 review_comment + 1 review, runs
    ``recount``, asserts the three counter columns now reflect those
    totals. We mock at the SQL layer because the schema lives in
    Postgres; the assertion is on the SQL we emit, not the actual
    counter update.
    """

    async def test_counts_match_after_inserts(self) -> None:
        # Simulate the DB by stubbing ``execute`` to track INSERTs / UPDATEs
        # and resolve the three correlated subqueries on demand.
        store: dict[str, list[dict]] = {"comments": []}

        async def fake_execute(query: str, args: tuple = ()) -> list[dict]:
            q = query.strip()
            if q.startswith("INSERT INTO github_pr_comments"):
                # Pull (github_comment_id, kind, pr_id) from positional args.
                store["comments"].append(
                    {
                        "pr_id": args[0],
                        "github_comment_id": args[1],
                        "kind": args[2],
                    }
                )
                return []
            if q.startswith("SELECT * FROM github_pr_comments"):
                # Used by the comment upsert's post-write SELECT.
                pr_id, gid, kind = args
                return [
                    c
                    for c in store["comments"]
                    if c["pr_id"] == pr_id and c["github_comment_id"] == gid and c["kind"] == kind
                ]
            if q.startswith("UPDATE github_prs SET"):
                pr_id = args[-1]
                store["pr"] = {
                    "id": pr_id,
                    "comment_count": sum(
                        1
                        for c in store["comments"]
                        if c["pr_id"] == pr_id and c["kind"] == "issue_comment"
                    ),
                    "review_comment_count": sum(
                        1
                        for c in store["comments"]
                        if c["pr_id"] == pr_id and c["kind"] == "review_comment"
                    ),
                    "review_count": sum(
                        1
                        for c in store["comments"]
                        if c["pr_id"] == pr_id and c["kind"] == "review"
                    ),
                }
                return []
            return []

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=fake_execute)
        db.dialect = "postgres"
        db.pool = AsyncMock()

        comments = GitHubPRCommentRepository(db)
        prs = GitHubPRRepository(db)

        await comments.upsert(github_comment_id=1, kind="issue_comment", pr_id="pr-1")
        await comments.upsert(github_comment_id=2, kind="issue_comment", pr_id="pr-1")
        await comments.upsert(github_comment_id=3, kind="review_comment", pr_id="pr-1")
        await comments.upsert(github_comment_id=4, kind="review", pr_id="pr-1")

        await prs.recount("pr-1")

        assert store["pr"] == {
            "id": "pr-1",
            "comment_count": 2,
            "review_comment_count": 1,
            "review_count": 1,
        }


# ----------------------------------------------------------------------
# GitHubPRCommentRepository
# ----------------------------------------------------------------------


class TestGitHubPRCommentRepo:
    async def test_upsert_conflict_target_is_pr_id_and_kind(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRCommentRepository(mock_db)
        mock_db.execute.side_effect = [
            [],
            [
                {
                    "id": "c-uuid-1",
                    "github_comment_id": 12345,
                    "kind": "issue_comment",
                    "pr_id": "pr-1",
                    "body": "hi",
                }
            ],
        ]

        result = await repo.upsert(
            github_comment_id=12345,
            kind="issue_comment",
            pr_id="pr-1",
            body="hi",
        )

        assert result["body"] == "hi"
        sql = mock_db.execute.call_args_list[0].args[0]
        assert "INSERT INTO github_pr_comments" in sql
        # ``pr_id`` is in the key since 073: one repo fans out to one
        # github_prs row per linked project, and the old global key let the
        # last project in a writer's loop steal the row from the others.
        assert "ON CONFLICT (pr_id, github_comment_id, kind)" in sql

    async def test_list_by_pr_orders_oldest_first(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRCommentRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_by_pr("pr-1")
        sql, args = mock_db.execute.call_args.args
        assert "ORDER BY created_at_remote ASC NULLS LAST, id ASC" in sql
        assert args == ("pr-1",)

    async def test_list_by_pr_filters_kind_cursor_and_limit(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRCommentRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_by_pr(
            "pr-1",
            kind="review_comment",
            after_created_at="2026-01-04T00:00:00+00:00",
            after_id="comment-2",
            limit=3,
        )
        sql, args = mock_db.execute.call_args.args
        assert "kind = %s" in sql
        assert "created_at_remote > %s" in sql
        assert "created_at_remote IS NULL" in sql
        assert "created_at_remote = %s AND id > %s" in sql
        assert "LIMIT %s" in sql
        # The ISO cursor half is normalised to an aware datetime before it
        # is bound — see test_list_by_pr_binds_an_iso_cursor_as_a_datetime.
        assert args == (
            "pr-1",
            "review_comment",
            datetime(2026, 1, 4, tzinfo=UTC),
            datetime(2026, 1, 4, tzinfo=UTC),
            "comment-2",
            3,
        )

    async def test_list_by_pr_null_cursor_stays_in_null_partition(
        self,
        mock_db: AsyncMock,
    ) -> None:
        repo = GitHubPRCommentRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_by_pr("pr-1", after_id="comment-null", limit=2)
        sql, args = mock_db.execute.call_args.args
        assert "created_at_remote IS NULL AND id > %s" in sql
        assert args == ("pr-1", "comment-null", 2)

    async def test_delete_uses_natural_key(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRCommentRepository(mock_db)
        await repo.delete(987, "review")
        sql, args = mock_db.execute.call_args.args
        assert "WHERE github_comment_id = %s AND kind = %s" in sql
        assert args == (987, "review")


class TestGitHubPRCommentRepoJsonbAndThreadState:
    """Migration 073 added ``reactions_json`` (JSONB) + GraphQL thread state."""

    async def test_upsert_serializes_reactions_json(self, mock_db: AsyncMock) -> None:
        # asyncpg will not adapt a dict to JSONB — the repo must dumps().
        repo = GitHubPRCommentRepository(mock_db)
        mock_db.execute.side_effect = [[], []]
        await repo.upsert(
            github_comment_id=1,
            kind="issue_comment",
            pr_id="pr-1",
            reactions_json={"total_count": 2, "+1": 2},
            reviewer_kind="human",
        )
        args = mock_db.execute.call_args_list[0].args[1]
        assert json.loads(args[3]) == {"total_count": 2, "+1": 2}
        assert args[4] == "human"

    async def test_upsert_passes_none_reactions_through(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRCommentRepository(mock_db)
        mock_db.execute.side_effect = [[], []]
        await repo.upsert(
            github_comment_id=1,
            kind="issue_comment",
            pr_id="pr-1",
            reactions_json=None,
        )
        assert mock_db.execute.call_args_list[0].args[1][3] is None

    async def test_upsert_decodes_reactions_json_on_the_way_out(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRCommentRepository(mock_db)
        mock_db.execute.side_effect = [
            [],
            [{"github_comment_id": 1, "kind": "issue_comment", "reactions_json": '{"+1": 3}'}],
        ]
        row = await repo.upsert(github_comment_id=1, kind="issue_comment", pr_id="pr-1")
        assert row["reactions_json"] == {"+1": 3}

    async def test_list_by_pr_decodes_reactions_json(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRCommentRepository(mock_db)
        mock_db.execute.return_value = [{"id": "c1", "reactions_json": '{"heart": 1}'}]
        rows = await repo.list_by_pr("pr-1")
        assert rows[0]["reactions_json"] == {"heart": 1}

    async def test_update_thread_state_targets_natural_key(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRCommentRepository(mock_db)
        await repo.update_thread_state(
            github_comment_id=42,
            kind="review_comment",
            thread_id="PRRT_abc",
            is_resolved=True,
        )
        sql, args = mock_db.execute.call_args.args
        assert sql.startswith("UPDATE github_pr_comments SET ")
        assert "thread_id = %s" in sql
        assert "is_resolved = %s" in sql
        assert "WHERE github_comment_id = %s AND kind = %s" in sql
        assert args == ("PRRT_abc", True, 42, "review_comment")

    async def test_update_thread_state_no_fields_is_noop(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRCommentRepository(mock_db)
        await repo.update_thread_state(github_comment_id=42, kind="review_comment")
        mock_db.execute.assert_not_called()

    async def test_update_thread_state_rejects_bad_column_names(self, mock_db: AsyncMock) -> None:
        repo = GitHubPRCommentRepository(mock_db)
        with pytest.raises(ValueError, match="Invalid column name"):
            await repo.update_thread_state(
                github_comment_id=42,
                kind="review_comment",
                **{"thread_id = 1; DROP TABLE x --": "x"},
            )
        mock_db.execute.assert_not_called()

    async def test_list_by_pr_binds_an_iso_cursor_as_a_datetime(self, mock_db: AsyncMock) -> None:
        """``created_at_remote`` is ``timestamptz`` — asyncpg rejects a str.

        The keyset cursor travels as an opaque base64 blob carrying an
        ISO string, so the repository normalises it rather than trusting
        the caller. Binding the raw string raises ``DataError`` inside
        asyncpg and 500s the "load more" request.
        """
        repo = GitHubPRCommentRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_by_pr(
            "pr-1",
            after_created_at="2026-01-03T00:00:00+00:00",
            after_id="c-2",
            limit=2,
        )
        _sql, args = mock_db.execute.call_args.args
        assert args == (
            "pr-1",
            datetime(2026, 1, 3, tzinfo=UTC),
            datetime(2026, 1, 3, tzinfo=UTC),
            "c-2",
            2,
        )

    async def test_list_by_pr_passes_a_datetime_cursor_through(self, mock_db: AsyncMock) -> None:
        """The API layer hands us a ``datetime`` already — don't re-parse."""
        repo = GitHubPRCommentRepository(mock_db)
        mock_db.execute.return_value = []
        cursor_ts = datetime(2026, 1, 3, 4, 5, 6, tzinfo=UTC)
        await repo.list_by_pr("pr-1", after_created_at=cursor_ts, after_id="c-2")
        _sql, args = mock_db.execute.call_args.args
        assert args == ("pr-1", cursor_ts, cursor_ts, "c-2")

    async def test_list_by_pr_leaves_an_unparseable_cursor_alone(self, mock_db: AsyncMock) -> None:
        """Garbage in the cursor must not become a silently-dropped bound."""
        repo = GitHubPRCommentRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_by_pr("pr-1", after_created_at="not-a-date", after_id="c-2")
        _sql, args = mock_db.execute.call_args.args
        assert args == ("pr-1", "not-a-date", "not-a-date", "c-2")
