"""Tests for :class:`neura.github.sync.GitHubRepoSync`.

Uses an in-memory fake of the three repositories plus respx-mocked
GitHub HTTP responses. We deliberately exercise the orchestration
(upsert order, recount placement, error containment) rather than the
SQL itself — that's covered in ``test_github_pr_repo.py``.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx

from neura.github.client import GitHubClient
from neura.github.sync import GitHubRepoSync, SyncStats, _derive_state, _map_pr_fields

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
                "config": json.dumps(
                    {"type": "github", "repo_full_name": name, "repo_id": i + 1}
                ),
            }
            for i, name in enumerate(self._repos)
        ]


class TestSyncProjectFanOut:
    """Multi-binding (ADR 0026): sync_project walks every linked repo."""

    @respx.mock
    async def test_sync_project_fans_out_over_all_repos(
        self, github_client: GitHubClient
    ) -> None:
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
