"""Tests for :class:`neura.github.sync.GitHubRepoSync`.

Uses an in-memory fake of the three repositories plus respx-mocked
GitHub HTTP responses. We deliberately exercise the orchestration
(upsert order, recount placement, error containment) rather than the
SQL itself — that's covered in ``test_github_pr_repo.py``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx
import pytest
import respx

from neura.github.client import GitHubClient
from neura.github.sync import (
    GitHubRepoSync,
    SyncStats,
    _derive_state,
    _map_issue_comment_fields,
    _map_pr_fields,
    _map_review_comment_fields,
    _map_review_fields,
)

# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------


class _FakePRRepo:
    """In-memory stand-in for :class:`GitHubPRRepository`."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, int], dict[str, Any]] = {}
        self.recounted: list[str] = []
        self._next_id = 0

    async def upsert(
        self,
        *,
        project_id: str,
        repo_full_name: str,
        pr_number: int,
        **fields: Any,
    ) -> dict[str, Any]:
        key = (project_id, repo_full_name, pr_number)
        if key not in self.rows:
            self._next_id += 1
            row = {
                "id": f"pr-uuid-{self._next_id}",
                "project_id": project_id,
                "repo_full_name": repo_full_name,
                "pr_number": pr_number,
            }
            self.rows[key] = row
        self.rows[key].update(fields)
        return dict(self.rows[key])

    async def recount(self, pr_id: str) -> None:
        self.recounted.append(pr_id)


class _FakeCommentRepo:
    """In-memory stand-in for :class:`GitHubPRCommentRepository`."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.thread_patches: list[dict[str, Any]] = []

    async def update_thread_state(
        self,
        *,
        github_comment_id: int,
        kind: str,
        **fields: Any,
    ) -> None:
        self.thread_patches.append({"github_comment_id": github_comment_id, "kind": kind, **fields})

    async def upsert(
        self,
        *,
        github_comment_id: int,
        kind: str,
        pr_id: str,
        **fields: Any,
    ) -> dict[str, Any]:
        row = {
            "github_comment_id": github_comment_id,
            "kind": kind,
            "pr_id": pr_id,
            **fields,
        }
        self.rows.append(row)
        return row


class _FakeIntegrationRepo:
    """In-memory stand-in for :class:`ProjectIntegrationRepository`."""

    def __init__(self, github_config: dict[str, Any] | None) -> None:
        self._github_config = github_config

    async def get_by_type(self, project_id: str, integration_type: str) -> dict[str, Any] | None:
        rows = await self.list_by_type(project_id, integration_type)
        return rows[0] if rows else None

    async def list_by_type(self, project_id: str, integration_type: str) -> list[dict[str, Any]]:
        if integration_type != "github" or self._github_config is None:
            return []
        import json

        return [
            {
                "id": "int-1",
                "project_id": project_id,
                "integration_type": "github",
                "config": json.dumps(self._github_config),
            }
        ]


# ----------------------------------------------------------------------
# Pure-function helpers
# ----------------------------------------------------------------------


class TestDeriveState:
    def test_open_pr(self) -> None:
        assert _derive_state({"state": "open", "merged_at": None}) == "open"

    def test_closed_unmerged_pr(self) -> None:
        assert _derive_state({"state": "closed", "merged_at": None}) == "closed"

    def test_merged_pr(self) -> None:
        assert _derive_state({"state": "closed", "merged_at": "2026-01-01T00:00:00Z"}) == "merged"


class TestMapPRFields:
    def test_labels_projected_with_name_and_color(self) -> None:
        import json

        mapped = _map_pr_fields(
            {
                "title": "T",
                "labels": [
                    {"name": "bug", "color": "ff0000", "extra": "ignored"},
                    {"name": "p1", "color": "00ff00"},
                ],
            }
        )
        labels = json.loads(mapped["labels_json"])
        assert labels == [
            {"name": "bug", "color": "ff0000"},
            {"name": "p1", "color": "00ff00"},
        ]

    def test_branch_extraction(self) -> None:
        mapped = _map_pr_fields(
            {
                "head": {"ref": "feature/foo"},
                "base": {"ref": "main"},
            }
        )
        assert mapped["head_branch"] == "feature/foo"
        assert mapped["base_branch"] == "main"

    def test_remote_timestamps_parsed_to_datetime(self) -> None:
        # NEURA-621: asyncpg binds the *_remote columns (timestamptz) via a
        # prepared statement and rejects raw ISO strings, so _map_pr_fields
        # must emit aware datetimes — not the GitHub "...Z" strings.
        from datetime import datetime

        mapped = _map_pr_fields(
            {
                "created_at": "2026-05-27T04:54:22Z",
                "updated_at": "2026-05-27T05:00:00Z",
                "merged_at": None,
                "closed_at": None,
            }
        )
        assert isinstance(mapped["created_at_remote"], datetime)
        assert mapped["created_at_remote"].tzinfo is not None
        assert isinstance(mapped["updated_at_remote"], datetime)
        # null/blank/malformed input nulls the column out
        assert mapped["merged_at_remote"] is None
        assert mapped["closed_at_remote"] is None
        assert _map_pr_fields({"updated_at": "not-a-date"})["updated_at_remote"] is None


class TestCommentMapperTimestamps:
    """Project 031: the three comment mappers had the NEURA-621 bug.

    ``_map_pr_fields`` was fixed to emit aware datetimes but the comment
    mappers kept passing GitHub's raw ISO strings straight into the
    ``timestamptz`` columns. asyncpg rejects a ``str`` there with
    ``DataError``, the per-PR handler swallowed it into ``stats.errors``,
    and ``github_pr_comments`` stayed structurally empty. Every existing
    comment test used an in-memory fake repo, so nothing caught it.
    """

    @pytest.mark.parametrize(
        "mapper",
        [_map_issue_comment_fields, _map_review_comment_fields],
    )
    def test_comment_mappers_emit_datetimes(self, mapper: Any) -> None:
        mapped = mapper(
            {
                "created_at": "2026-02-26T10:00:00Z",
                "updated_at": "2026-02-27T11:30:00Z",
            }
        )
        assert isinstance(mapped["created_at_remote"], datetime)
        assert mapped["created_at_remote"].tzinfo is not None
        assert isinstance(mapped["updated_at_remote"], datetime)
        assert isinstance(mapped["edited_at"], datetime)

    @pytest.mark.parametrize(
        "mapper",
        [_map_issue_comment_fields, _map_review_comment_fields],
    )
    def test_comment_mappers_null_out_missing_and_malformed(self, mapper: Any) -> None:
        assert mapper({})["created_at_remote"] is None
        assert mapper({"created_at": ""})["created_at_remote"] is None
        assert mapper({"updated_at": "not-a-date"})["updated_at_remote"] is None
        # An unedited comment (updated == created) leaves edited_at NULL
        # rather than claiming an edit at creation time.
        unedited = mapper(
            {"created_at": "2026-02-26T10:00:00Z", "updated_at": "2026-02-26T10:00:00Z"}
        )
        assert unedited["edited_at"] is None

    def test_review_mapper_emits_datetimes(self) -> None:
        mapped = _map_review_fields({"submitted_at": "2026-02-26T10:00:00Z", "state": "APPROVED"})
        assert isinstance(mapped["created_at_remote"], datetime)
        assert mapped["created_at_remote"].tzinfo is not None
        assert isinstance(mapped["updated_at_remote"], datetime)
        assert mapped["state"] == "approved"

    def test_review_mapper_nulls_out_missing_and_malformed(self) -> None:
        assert _map_review_fields({})["created_at_remote"] is None
        assert _map_review_fields({"submitted_at": ""})["updated_at_remote"] is None
        assert _map_review_fields({"submitted_at": "nope"})["created_at_remote"] is None
        assert _map_review_fields({})["edited_at"] is None


class TestCommentMapperMiningColumns:
    """Project 031 DECISION #9: the review-feedback corpus columns."""

    def test_issue_comment_authorship_and_reactions(self) -> None:
        mapped = _map_issue_comment_fields(
            {
                "body": "nit: rename this",
                "user": {"login": "greptile-apps[bot]", "type": "Bot"},
                "reactions": {
                    "url": "https://api.github.com/x/reactions",
                    "total_count": 2,
                    "+1": 2,
                },
            }
        )
        assert mapped["reviewer_kind"] == "ai_reviewer"
        assert mapped["is_bot"] is True
        assert mapped["author_type"] == "Bot"
        # `url` is stripped; the counts survive as a plain dict for the
        # repository to json.dumps.
        assert mapped["reactions_json"] == {"total_count": 2, "+1": 2}

    def test_reactions_absent_or_url_only_is_none(self) -> None:
        assert _map_issue_comment_fields({})["reactions_json"] is None
        url_only = _map_issue_comment_fields({"reactions": {"url": "https://x"}})
        assert url_only["reactions_json"] is None

    def test_review_comment_inline_anchor_and_threading(self) -> None:
        mapped = _map_review_comment_fields(
            {
                "user": {"login": "abhirup", "type": "User"},
                "path": "src/widget.py",
                "line": 42,
                "original_line": 40,
                "start_line": 38,
                "original_start_line": 36,
                "side": "RIGHT",
                "start_side": "RIGHT",
                "commit_id": "abc123",
                "original_commit_id": "def456",
                "pull_request_review_id": 555,
                "in_reply_to_id": 777,
            }
        )
        assert mapped["reviewer_kind"] == "human"
        assert mapped["is_bot"] is False
        assert mapped["line"] == 42
        assert mapped["original_line"] == 40
        assert mapped["start_line"] == 38
        assert mapped["original_start_line"] == 36
        assert mapped["side"] == "RIGHT"
        assert mapped["start_side"] == "RIGHT"
        assert mapped["commit_id"] == "abc123"
        assert mapped["original_commit_id"] == "def456"
        assert mapped["pull_request_review_id"] == 555
        assert mapped["in_reply_to_id"] == 777

    def test_review_comment_outdated_nulls_coerce_defensively(self) -> None:
        # GitHub sends null for `line` on outdated comments, and a
        # string would blow up the INTEGER bind.
        mapped = _map_review_comment_fields(
            {
                "line": None,
                "start_line": "38",
                "in_reply_to_id": None,
                "side": "",
            }
        )
        assert mapped["line"] is None
        assert mapped["start_line"] is None
        assert mapped["in_reply_to_id"] is None
        assert mapped["side"] is None

    def test_review_self_identifies_its_thread_group(self) -> None:
        mapped = _map_review_fields(
            {
                "id": 999,
                "commit_id": "cafe01",
                "user": {"login": "github-actions[bot]", "type": "Bot"},
            }
        )
        assert mapped["pull_request_review_id"] == 999
        assert mapped["commit_id"] == "cafe01"
        assert mapped["reviewer_kind"] == "ci_bot"
        assert mapped["is_bot"] is True


# ----------------------------------------------------------------------
# sync_project
# ----------------------------------------------------------------------


@pytest.fixture
def github_client() -> GitHubClient:
    return GitHubClient(token="t", base_url="https://api.github.com")


def _make_sync(
    github_config: dict[str, Any] | None, client: GitHubClient
) -> tuple[GitHubRepoSync, _FakePRRepo, _FakeCommentRepo]:
    pr_repo = _FakePRRepo()
    comment_repo = _FakeCommentRepo()
    int_repo = _FakeIntegrationRepo(github_config)
    sync = GitHubRepoSync(
        client=client,
        pr_repo=pr_repo,
        comment_repo=comment_repo,
        project_integration_repo=int_repo,  # type: ignore[arg-type]
    )
    return sync, pr_repo, comment_repo


class TestSyncProject:
    async def test_no_integration_is_noop(self, github_client: GitHubClient) -> None:
        sync, pr_repo, comment_repo = _make_sync(None, github_client)
        stats = await sync.sync_project("p1")
        assert isinstance(stats, SyncStats)
        assert stats.prs == 0 and stats.comments == 0 and stats.errors == []
        assert pr_repo.rows == {}

    @respx.mock
    async def test_empty_repo(self, github_client: GitHubClient) -> None:
        respx.get("https://api.github.com/repos/o/r/pulls").mock(
            return_value=httpx.Response(200, json=[])
        )
        sync, pr_repo, _ = _make_sync(
            {"type": "github", "repo_full_name": "o/r", "repo_id": 1}, github_client
        )
        stats = await sync.sync_project("p1")
        assert stats.prs == 0
        assert pr_repo.rows == {}

    @respx.mock
    async def test_single_pr_with_all_three_comment_kinds(
        self, github_client: GitHubClient
    ) -> None:
        respx.get("https://api.github.com/repos/o/r/pulls").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "number": 42,
                        "title": "Add foo",
                        "body": "hello",
                        "state": "open",
                        "draft": False,
                        "user": {"login": "alice", "avatar_url": "http://a"},
                        "head": {"ref": "feature/foo"},
                        "base": {"ref": "main"},
                        "additions": 10,
                        "deletions": 2,
                        "changed_files": 3,
                        "labels": [{"name": "bug", "color": "ff0000"}],
                        "html_url": "https://github.com/o/r/pull/42",
                        "created_at": "2026-01-01T00:00:00Z",
                        "updated_at": "2026-01-02T00:00:00Z",
                        "merged_at": None,
                        "closed_at": None,
                    }
                ],
            )
        )
        respx.get("https://api.github.com/repos/o/r/issues/42/comments").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "id": 100,
                        "user": {"login": "bob", "avatar_url": ""},
                        "body": "lgtm",
                        "html_url": "https://github.com/o/r/pull/42#c100",
                        "created_at": "2026-01-03T00:00:00Z",
                        "updated_at": "2026-01-03T00:00:00Z",
                    }
                ],
            )
        )
        respx.get("https://api.github.com/repos/o/r/pulls/42/comments").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "id": 200,
                        "user": {"login": "carol", "avatar_url": ""},
                        "body": "nit: rename this",
                        "path": "src/main.py",
                        "diff_hunk": "@@ -1 +1 @@",
                        "html_url": "https://github.com/o/r/pull/42#rc200",
                        "created_at": "2026-01-04T00:00:00Z",
                        "updated_at": "2026-01-04T00:00:00Z",
                    }
                ],
            )
        )
        respx.get("https://api.github.com/repos/o/r/pulls/42/reviews").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "id": 300,
                        "user": {"login": "dave", "avatar_url": ""},
                        "body": "approving",
                        "state": "APPROVED",
                        "html_url": "https://github.com/o/r/pull/42#r300",
                        "submitted_at": "2026-01-05T00:00:00Z",
                    }
                ],
            )
        )

        sync, pr_repo, comment_repo = _make_sync(
            {"type": "github", "repo_full_name": "o/r", "repo_id": 1}, github_client
        )
        stats = await sync.sync_project("p1")

        assert stats.prs == 1
        assert stats.comments == 3
        assert stats.errors == []

        # PR row landed with derived state and projected fields.
        pr_row = next(iter(pr_repo.rows.values()))
        assert pr_row["state"] == "open"
        assert pr_row["title"] == "Add foo"
        assert pr_row["head_branch"] == "feature/foo"
        assert pr_row["base_branch"] == "main"

        # Recount must run AFTER comment upserts so the counts reflect
        # the freshly-inserted rows (Phase 1 risk #2).
        assert pr_repo.recounted == [pr_row["id"]]

        # All three kinds persisted with the right kind tag.
        kinds = [c["kind"] for c in comment_repo.rows]
        assert sorted(kinds) == ["issue_comment", "review", "review_comment"]

        # Review state was lowercased.
        review_row = next(c for c in comment_repo.rows if c["kind"] == "review")
        assert review_row["state"] == "approved"

    @respx.mock
    async def test_pr_list_paginates_via_link_header(self, github_client: GitHubClient) -> None:
        # Two-page PR list with empty comment surfaces on each PR.
        page1 = httpx.Response(
            200,
            json=[{"number": 1, "state": "open"}],
            headers={
                "Link": ('<https://api.github.com/repos/o/r/pulls?page=2&state=all>; rel="next"'),
            },
        )
        page2 = httpx.Response(200, json=[{"number": 2, "state": "closed"}])
        route = respx.get("https://api.github.com/repos/o/r/pulls")
        route.side_effect = [page1, page2]

        # All 3 comment endpoints respond empty for both PRs.
        respx.get("https://api.github.com/repos/o/r/issues/1/comments").mock(
            return_value=httpx.Response(200, json=[])
        )
        respx.get("https://api.github.com/repos/o/r/pulls/1/comments").mock(
            return_value=httpx.Response(200, json=[])
        )
        respx.get("https://api.github.com/repos/o/r/pulls/1/reviews").mock(
            return_value=httpx.Response(200, json=[])
        )
        respx.get("https://api.github.com/repos/o/r/issues/2/comments").mock(
            return_value=httpx.Response(200, json=[])
        )
        respx.get("https://api.github.com/repos/o/r/pulls/2/comments").mock(
            return_value=httpx.Response(200, json=[])
        )
        respx.get("https://api.github.com/repos/o/r/pulls/2/reviews").mock(
            return_value=httpx.Response(200, json=[])
        )

        sync, pr_repo, _ = _make_sync(
            {"type": "github", "repo_full_name": "o/r", "repo_id": 1}, github_client
        )
        stats = await sync.sync_project("p1")
        assert stats.prs == 2
        assert {pr["pr_number"] for pr in pr_repo.rows.values()} == {1, 2}

    @respx.mock
    async def test_mid_sync_error_does_not_abort(self, github_client: GitHubClient) -> None:
        """A failing comment fetch on PR #1 must not block PR #2."""
        respx.get("https://api.github.com/repos/o/r/pulls").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"number": 1, "state": "open"},
                    {"number": 2, "state": "open"},
                ],
            )
        )
        # PR #1's issue comments endpoint blows up
        respx.get("https://api.github.com/repos/o/r/issues/1/comments").mock(
            return_value=httpx.Response(500, text="boom")
        )
        # PR #2's three endpoints respond empty
        respx.get("https://api.github.com/repos/o/r/issues/2/comments").mock(
            return_value=httpx.Response(200, json=[])
        )
        respx.get("https://api.github.com/repos/o/r/pulls/2/comments").mock(
            return_value=httpx.Response(200, json=[])
        )
        respx.get("https://api.github.com/repos/o/r/pulls/2/reviews").mock(
            return_value=httpx.Response(200, json=[])
        )

        sync, pr_repo, _ = _make_sync(
            {"type": "github", "repo_full_name": "o/r", "repo_id": 1}, github_client
        )
        stats = await sync.sync_project("p1")

        # PR #2 should still have synced, PR #1's error is recorded.
        assert stats.prs == 1
        assert len(stats.errors) == 1
        assert "PR #1" in stats.errors[0]
        assert 2 in {pr["pr_number"] for pr in pr_repo.rows.values()}


class _MultiRepoIntegrationRepo:
    """Integration repo that returns multiple github bindings."""

    def __init__(self, repos: list[str]) -> None:
        self._repos = repos

    async def get_by_type(self, project_id: str, integration_type: str) -> dict[str, Any] | None:
        rows = await self.list_by_type(project_id, integration_type)
        return rows[0] if rows else None

    async def list_by_type(self, project_id: str, integration_type: str) -> list[dict[str, Any]]:
        import json

        if integration_type != "github":
            return []
        return [
            {
                "id": f"g{i}",
                "project_id": project_id,
                "integration_type": "github",
                "config": json.dumps({"type": "github", "repo_full_name": name, "repo_id": i + 1}),
            }
            for i, name in enumerate(self._repos)
        ]


class TestSyncProjectFanOut:
    """Multi-binding (ADR 0026): sync_project walks every linked repo."""

    @respx.mock
    async def test_sync_project_fans_out_over_all_repos(self, github_client: GitHubClient) -> None:
        for repo_name in ("o/a", "o/b"):
            respx.get(f"https://api.github.com/repos/{repo_name}/pulls").mock(
                return_value=httpx.Response(200, json=[])
            )
        pr_repo = _FakePRRepo()
        comment_repo = _FakeCommentRepo()
        sync = GitHubRepoSync(
            client=github_client,
            pr_repo=pr_repo,
            comment_repo=comment_repo,
            project_integration_repo=_MultiRepoIntegrationRepo(["o/a", "o/b"]),  # type: ignore[arg-type]
        )
        stats = await sync.sync_project("p1")
        assert isinstance(stats, SyncStats)
        # Both repos were walked (two empty repos → 0 PRs, no errors).
        assert stats.errors == []
        assert respx.calls.call_count == 2

    @respx.mock
    async def test_sync_repo_targets_named_repo(self, github_client: GitHubClient) -> None:
        respx.get("https://api.github.com/repos/o/only/pulls").mock(
            return_value=httpx.Response(200, json=[])
        )
        pr_repo = _FakePRRepo()
        comment_repo = _FakeCommentRepo()
        sync = GitHubRepoSync(
            client=github_client,
            pr_repo=pr_repo,
            comment_repo=comment_repo,
            project_integration_repo=_MultiRepoIntegrationRepo([]),  # type: ignore[arg-type]
        )
        stats = await sync.sync_repo("p1", "o/only")
        assert stats.errors == []
        assert respx.calls.call_count == 1


# ----------------------------------------------------------------------
# GraphQL review-thread overlay (Project 031, item A2)
# ----------------------------------------------------------------------


def _mock_pr_with_two_comment_surfaces() -> None:
    """One PR (#42) with two inline review comments and one issue comment."""
    respx.get("https://api.github.com/repos/o/r/pulls").mock(
        return_value=httpx.Response(200, json=[{"number": 42, "state": "open"}])
    )
    respx.get("https://api.github.com/repos/o/r/issues/42/comments").mock(
        return_value=httpx.Response(
            200,
            json=[{"id": 100, "user": {"login": "bob"}, "body": "spam"}],
        )
    )
    respx.get("https://api.github.com/repos/o/r/pulls/42/comments").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": 200, "user": {"login": "carol"}, "body": "nit"},
                {"id": 201, "user": {"login": "carol"}, "body": "reply"},
            ],
        )
    )
    respx.get("https://api.github.com/repos/o/r/pulls/42/reviews").mock(
        return_value=httpx.Response(200, json=[])
    )


def _graphql_payload(threads: list[dict[str, Any]], issue_comments: list[dict[str, Any]]) -> dict:
    return {
        "data": {
            "repository": {
                "pullRequest": {
                    "comments": {"nodes": issue_comments},
                    "reviewThreads": {
                        "pageInfo": {"endCursor": None, "hasNextPage": False},
                        "nodes": threads,
                    },
                }
            }
        }
    }


class TestSyncReviewThreads:
    """The GraphQL overlay patches resolution state onto REST-written rows.

    ``databaseId`` in GraphQL *is* the REST comment id, which is our
    ``github_comment_id`` natural key — that is the whole join.
    """

    @respx.mock
    async def test_patches_resolution_state_onto_comment_rows(
        self, github_client: GitHubClient
    ) -> None:
        _mock_pr_with_two_comment_surfaces()
        respx.post("https://api.github.com/graphql").mock(
            return_value=httpx.Response(
                200,
                json=_graphql_payload(
                    threads=[
                        {
                            "id": "PRRT_kw1",
                            "isResolved": True,
                            "isOutdated": False,
                            "resolvedBy": {"login": "alice"},
                            "comments": {
                                "nodes": [
                                    {
                                        "databaseId": 200,
                                        "isMinimized": False,
                                        "minimizedReason": None,
                                        "replyTo": None,
                                    },
                                    {
                                        "databaseId": 201,
                                        "isMinimized": True,
                                        "minimizedReason": "OUTDATED",
                                        "replyTo": {"databaseId": 200},
                                    },
                                ]
                            },
                        }
                    ],
                    issue_comments=[
                        {"databaseId": 100, "isMinimized": True, "minimizedReason": "SPAM"}
                    ],
                ),
            )
        )

        sync, _, comment_repo = _make_sync(
            {"type": "github", "repo_full_name": "o/r", "repo_id": 1}, github_client
        )
        stats = await sync.sync_project("p1")

        assert stats.comments == 3
        assert stats.threads == 1
        assert stats.errors == []

        patches = {(p["github_comment_id"], p["kind"]): p for p in comment_repo.thread_patches}
        assert set(patches) == {
            (200, "review_comment"),
            (201, "review_comment"),
            (100, "issue_comment"),
        }

        root = patches[(200, "review_comment")]
        assert root["thread_id"] == "PRRT_kw1"
        assert root["is_resolved"] is True
        assert root["is_outdated"] is False
        assert root["resolved_by"] == "alice"
        assert root["is_minimized"] is False
        assert root["in_reply_to_id"] is None

        reply = patches[(201, "review_comment")]
        assert reply["in_reply_to_id"] == 200
        assert reply["is_minimized"] is True
        assert reply["minimized_reason"] == "OUTDATED"

        # Conversation comments carry minimized state but no thread.
        issue = patches[(100, "issue_comment")]
        assert issue["is_minimized"] is True
        assert issue["minimized_reason"] == "SPAM"
        assert "thread_id" not in issue

    @respx.mock
    async def test_graphql_rate_limit_leaves_rest_rows_intact(
        self, github_client: GitHubClient
    ) -> None:
        """A 403 from GraphQL is not a PR failure.

        GraphQL needs a token scope REST does not. When it is missing (or
        the GraphQL budget is exhausted) the REST comment rows must still
        land and the resolution columns simply stay NULL.
        """
        _mock_pr_with_two_comment_surfaces()
        respx.post("https://api.github.com/graphql").mock(
            return_value=httpx.Response(
                200,
                json={"errors": [{"type": "RATE_LIMITED", "message": "exceeded"}]},
            )
        )

        sync, pr_repo, comment_repo = _make_sync(
            {"type": "github", "repo_full_name": "o/r", "repo_id": 1}, github_client
        )
        stats = await sync.sync_project("p1")

        assert stats.prs == 1
        assert stats.comments == 3
        assert stats.threads == 0
        assert stats.errors == []
        assert sorted(c["github_comment_id"] for c in comment_repo.rows) == [100, 200, 201]
        # Nothing was patched — the columns stay NULL for a later run.
        assert comment_repo.thread_patches == []
        # The PR still counted as synced and was recounted.
        assert len(pr_repo.recounted) == 1

    @respx.mock
    async def test_graphql_server_error_is_also_tolerated(
        self, github_client: GitHubClient
    ) -> None:
        """Non-rate-limit GraphQL errors surface as 502 and are swallowed too."""
        _mock_pr_with_two_comment_surfaces()
        respx.post("https://api.github.com/graphql").mock(
            return_value=httpx.Response(
                200,
                json={"errors": [{"type": "FORBIDDEN", "message": "no scope"}]},
            )
        )

        sync, _, comment_repo = _make_sync(
            {"type": "github", "repo_full_name": "o/r", "repo_id": 1}, github_client
        )
        stats = await sync.sync_project("p1")

        assert stats.comments == 3
        assert stats.threads == 0
        assert stats.errors == []
        assert comment_repo.thread_patches == []

    @respx.mock
    async def test_comment_node_without_database_id_is_skipped(
        self, github_client: GitHubClient
    ) -> None:
        """No ``databaseId`` means no REST row to join on."""
        _mock_pr_with_two_comment_surfaces()
        respx.post("https://api.github.com/graphql").mock(
            return_value=httpx.Response(
                200,
                json=_graphql_payload(
                    threads=[
                        {
                            "id": "PRRT_kw2",
                            "isResolved": False,
                            "isOutdated": True,
                            "resolvedBy": None,
                            "comments": {
                                "nodes": [
                                    {"databaseId": None, "isMinimized": False},
                                    {"databaseId": 200, "isMinimized": False},
                                ]
                            },
                        }
                    ],
                    issue_comments=[{"databaseId": None, "isMinimized": True}],
                ),
            )
        )

        sync, _, comment_repo = _make_sync(
            {"type": "github", "repo_full_name": "o/r", "repo_id": 1}, github_client
        )
        stats = await sync.sync_project("p1")

        # The thread still counts — one of its comments was patchable.
        assert stats.threads == 1
        assert [p["github_comment_id"] for p in comment_repo.thread_patches] == [200]
        assert comment_repo.thread_patches[0]["is_outdated"] is True
        assert comment_repo.thread_patches[0]["resolved_by"] is None
