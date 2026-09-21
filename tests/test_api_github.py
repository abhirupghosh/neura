"""Tests for the GitHub PR cache API (:mod:`neura.server.api_github`).

Uses the same Settings-isolation + mock-ctx pattern as
``test_api_linear.py``. The repository layer is mocked because the
underlying SQL is covered by ``test_github_pr_repo.py``; what we want
to exercise here is the routing, response shaping, state filter,
cursor pagination, comment grouping, and the sync trigger contract.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.config import Settings


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_settings() -> Settings:
    return Settings(
        _env_file=None,
        GITHUB_WEBHOOK_SECRET="test-secret",
        API_AUTH_TOKEN="",
    )


@dataclass
class MockUser:
    id: str = "u1"
    role: str = "admin"
    is_active: bool = True


@dataclass
class MockCtx:
    github_pr_repo: Any = None
    github_pr_comment_repo: Any = None
    project_integration_repo: Any = None
    project_repo: Any = None
    rows: list[dict[str, Any]] = field(default_factory=list)
    comments: list[dict[str, Any]] = field(default_factory=list)


@pytest.fixture
def mock_ctx() -> MockCtx:
    ctx = MockCtx(
        github_pr_repo=AsyncMock(),
        github_pr_comment_repo=AsyncMock(),
        project_integration_repo=AsyncMock(),
        project_repo=AsyncMock(),
    )
    ctx.project_repo.get.return_value = {"project_id": "p1"}
    ctx.project_integration_repo.get_by_type.return_value = None
    return ctx


@pytest.fixture
def app(mock_ctx: MockCtx) -> FastAPI:
    _make_settings()
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_github import github_project_router, github_router

    application = FastAPI()
    application.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    application.include_router(github_project_router)
    application.include_router(github_router)
    application.state.ctx = mock_ctx
    return application


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


# ----------------------------------------------------------------------
# Fixtures: cached PR / comment rows
# ----------------------------------------------------------------------


def _pr_row(pr_number: int, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": f"pr-uuid-{pr_number}",
        "project_id": "p1",
        "repo_full_name": "o/r",
        "pr_number": pr_number,
        "title": f"PR {pr_number}",
        "body": "hi",
        "state": "open",
        "draft": False,
        "author_login": "alice",
        "author_avatar_url": "http://a",
        "base_branch": "main",
        "head_branch": "feat/x",
        "additions": 1,
        "deletions": 0,
        "changed_files": 1,
        "comment_count": 2,
        "review_comment_count": 1,
        "review_count": 1,
        "labels_json": "[]",
        "url": f"https://github.com/o/r/pull/{pr_number}",
        "created_at_remote": datetime(2026, 1, 1, tzinfo=UTC),
        "updated_at_remote": datetime(2026, 1, 2, tzinfo=UTC),
        "merged_at_remote": None,
        "closed_at_remote": None,
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        "updated_at": datetime(2026, 1, 2, tzinfo=UTC),
    }
    base.update(overrides)
    return base


def _comment_row(github_comment_id: int, kind: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": f"c-uuid-{github_comment_id}",
        "pr_id": "pr-uuid-1",
        "github_comment_id": github_comment_id,
        "kind": kind,
        "author_login": "bob",
        "author_avatar_url": "",
        "body": "lgtm",
        "path": None,
        "diff_hunk": None,
        "state": None,
        "url": "",
        "created_at_remote": datetime(2026, 1, 3, tzinfo=UTC),
        "updated_at_remote": datetime(2026, 1, 3, tzinfo=UTC),
        "created_at": datetime(2026, 1, 3, tzinfo=UTC),
        "updated_at": datetime(2026, 1, 3, tzinfo=UTC),
    }
    base.update(overrides)
    return base


# ----------------------------------------------------------------------
# GET /api/projects/{id}/prs
# ----------------------------------------------------------------------


class TestListPRs:
    def test_returns_paginated_rows_with_counts(
        self, client: TestClient, mock_ctx: MockCtx
    ) -> None:
        mock_ctx.github_pr_repo.list_by_project.return_value = [
            _pr_row(1, comment_count=3),
            _pr_row(2),
        ]
        r = client.get("/api/projects/p1/prs?state=all&limit=50")
        assert r.status_code == 200
        body = r.json()
        assert len(body["prs"]) == 2
        assert body["prs"][0]["pr_number"] == 1
        # Denormalized counts ride along — frontend doesn't need a 2nd fetch.
        assert body["prs"][0]["comment_count"] == 3
        assert body["prs"][0]["body"] is not None
        assert body["next_cursor"] is None

    def test_summary_view_omits_large_fields(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_by_project.return_value = [_pr_row(1, body="large")]
        r = client.get("/api/projects/p1/prs?view=summary")
        assert r.status_code == 200
        body = r.json()
        assert body["prs"][0]["pr_number"] == 1
        assert "body" not in body["prs"][0]
        assert "labels_json" not in body["prs"][0]
        kwargs = mock_ctx.github_pr_repo.list_by_project.call_args.kwargs
        assert kwargs["summary"] is True

    def test_summary_view_reduces_serialized_pr_list_bytes(
        self, client: TestClient, mock_ctx: MockCtx
    ) -> None:
        row = _pr_row(
            1,
            body="large body " * 500,
            labels_json='["payload","efficiency","backend","frontend"]',
        )
        mock_ctx.github_pr_repo.list_by_project.side_effect = [[row], [row]]

        full = client.get("/api/projects/p1/prs")
        summary = client.get("/api/projects/p1/prs?view=summary")

        assert full.status_code == 200
        assert summary.status_code == 200
        assert len(summary.content) < len(full.content)
        assert "body" not in summary.json()["prs"][0]
        assert "labels_json" not in summary.json()["prs"][0]

    def test_state_filter_passes_through_to_repo(
        self, client: TestClient, mock_ctx: MockCtx
    ) -> None:
        mock_ctx.github_pr_repo.list_by_project.return_value = [_pr_row(1, state="merged")]
        r = client.get("/api/projects/p1/prs?state=merged")
        assert r.status_code == 200
        # SQL filter forwarded with state="merged", not state="all"
        mock_ctx.github_pr_repo.list_by_project.assert_awaited_once()
        kwargs = mock_ctx.github_pr_repo.list_by_project.call_args.kwargs
        assert kwargs.get("state") == "merged"
        assert kwargs.get("limit") == 51

    def test_state_all_skips_sql_filter(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_by_project.return_value = []
        client.get("/api/projects/p1/prs?state=all")
        kwargs = mock_ctx.github_pr_repo.list_by_project.call_args.kwargs
        assert kwargs.get("state") is None
        assert kwargs.get("limit") == 51

    def test_cursor_pagination_advances_through_rows(
        self, client: TestClient, mock_ctx: MockCtx
    ) -> None:
        # 3 rows, limit=2 → first call returns 2 + next_cursor;
        # second call returns 1 row and no cursor.
        all_rows = [
            _pr_row(3, updated_at_remote=datetime(2026, 1, 5, tzinfo=UTC)),
            _pr_row(2, updated_at_remote=datetime(2026, 1, 4, tzinfo=UTC)),
            _pr_row(1, updated_at_remote=datetime(2026, 1, 3, tzinfo=UTC)),
        ]
        mock_ctx.github_pr_repo.list_by_project.return_value = all_rows
        r1 = client.get("/api/projects/p1/prs?limit=2")
        assert r1.status_code == 200
        page1 = r1.json()
        assert [p["pr_number"] for p in page1["prs"]] == [3, 2]
        assert page1["next_cursor"]

        r2 = client.get(f"/api/projects/p1/prs?limit=2&cursor={page1['next_cursor']}")
        assert r2.status_code == 200
        page2 = r2.json()
        assert [p["pr_number"] for p in page2["prs"]] == [1]
        assert page2["next_cursor"] is None
        kwargs = mock_ctx.github_pr_repo.list_by_project.call_args.kwargs
        assert kwargs["before_updated_at"] == "2026-01-04T00:00:00+00:00"
        assert kwargs["before_id"] == "pr-uuid-2"
        assert kwargs["limit"] == 3

    def test_invalid_state_rejected(self, client: TestClient) -> None:
        r = client.get("/api/projects/p1/prs?state=bogus")
        assert r.status_code == 422

    def test_503_when_repo_missing(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo = None
        r = client.get("/api/projects/p1/prs")
        assert r.status_code == 503


# ----------------------------------------------------------------------
# GET /api/projects/{id}/prs/{number}
# ----------------------------------------------------------------------


class TestGetPR:
    def test_returns_pr_when_found(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.get.return_value = _pr_row(42)
        r = client.get("/api/projects/p1/prs/42")
        assert r.status_code == 200
        body = r.json()
        assert body["pr_number"] == 42
        assert body["state"] == "open"

    def test_404_when_missing(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.get.return_value = None
        r = client.get("/api/projects/p1/prs/99")
        assert r.status_code == 404

    def test_repo_query_param_disambiguates(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.get.return_value = _pr_row(7, repo_full_name="o/r2")
        r = client.get("/api/projects/p1/prs/7?repo=o/r2")
        assert r.status_code == 200
        # The repo_full_name kwarg must have been forwarded so a multi-
        # repo project pulls the right row (Phase 1 risk #1).
        kwargs = mock_ctx.github_pr_repo.get.call_args.kwargs
        assert kwargs.get("repo_full_name") == "o/r2"


# ----------------------------------------------------------------------
# GET /api/projects/{id}/prs/{number}/comments
# ----------------------------------------------------------------------


class TestGetPRComments:
    def test_groups_by_kind(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.get.return_value = _pr_row(1)
        mock_ctx.github_pr_comment_repo.list_by_pr.return_value = [
            _comment_row(100, "issue_comment"),
            _comment_row(200, "review_comment", path="src/a.py"),
            _comment_row(300, "review", state="approved"),
            _comment_row(101, "issue_comment"),
        ]
        r = client.get("/api/projects/p1/prs/1/comments")
        assert r.status_code == 200
        body = r.json()
        assert len(body["issue_comments"]) == 2
        assert len(body["review_comments"]) == 1
        assert len(body["reviews"]) == 1
        assert body["next_cursor"] is None
        assert body["review_comments"][0]["path"] == "src/a.py"
        assert body["reviews"][0]["state"] == "approved"

    def test_kind_limit_and_cursor_are_forwarded(
        self, client: TestClient, mock_ctx: MockCtx
    ) -> None:
        mock_ctx.github_pr_repo.get.return_value = _pr_row(1)
        mock_ctx.github_pr_comment_repo.list_by_pr.return_value = [
            _comment_row(100, "issue_comment"),
            _comment_row(101, "issue_comment"),
            _comment_row(102, "issue_comment"),
        ]
        r1 = client.get("/api/projects/p1/prs/1/comments?kind=issue_comment&limit=2")
        assert r1.status_code == 200
        page1 = r1.json()
        assert len(page1["issue_comments"]) == 2
        assert page1["review_comments"] == []
        assert page1["reviews"] == []
        assert page1["next_cursor"]
        kwargs = mock_ctx.github_pr_comment_repo.list_by_pr.call_args.kwargs
        assert kwargs["kind"] == "issue_comment"
        assert kwargs["limit"] == 3

        mock_ctx.github_pr_comment_repo.list_by_pr.return_value = [
            _comment_row(102, "issue_comment"),
        ]
        r2 = client.get(
            f"/api/projects/p1/prs/1/comments?kind=issue_comment&limit=2&cursor={page1['next_cursor']}"
        )
        assert r2.status_code == 200
        kwargs = mock_ctx.github_pr_comment_repo.list_by_pr.call_args.kwargs
        # Bound against the ``timestamptz`` column ``created_at_remote``,
        # where asyncpg rejects a ``str`` with DataError — so the cursor's
        # ISO half has to come back out of the decoder already parsed.
        assert isinstance(kwargs["after_created_at"], datetime)
        assert kwargs["after_created_at"] == datetime(2026, 1, 3, tzinfo=UTC)
        assert kwargs["after_id"] == "c-uuid-101"

    def test_repo_query_param_disambiguates_pr_before_comments(
        self,
        client: TestClient,
        mock_ctx: MockCtx,
    ) -> None:
        mock_ctx.github_pr_repo.get.return_value = _pr_row(1, repo_full_name="o/r2")
        mock_ctx.github_pr_comment_repo.list_by_pr.return_value = []

        r = client.get("/api/projects/p1/prs/1/comments?repo=o/r2")

        assert r.status_code == 200
        kwargs = mock_ctx.github_pr_repo.get.call_args.kwargs
        assert kwargs.get("repo_full_name") == "o/r2"

    def test_404_when_pr_not_in_cache(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.get.return_value = None
        r = client.get("/api/projects/p1/prs/99/comments")
        assert r.status_code == 404


# ----------------------------------------------------------------------
# POST /api/github/sync/{project_id}
# ----------------------------------------------------------------------


class TestSyncTrigger:
    def test_returns_queued(self, client: TestClient, mock_ctx: MockCtx) -> None:
        r = client.post("/api/github/sync/p1")
        assert r.status_code == 200
        body = r.json()
        assert body == {"status": "queued", "project_id": "p1"}

    def test_404_when_project_missing(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.project_repo.get.return_value = None
        r = client.post("/api/github/sync/missing")
        assert r.status_code == 404

    def test_503_when_repos_missing(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo = None
        r = client.post("/api/github/sync/p1")
        assert r.status_code == 503

    def test_manual_sync_fans_out_per_repo_with_own_client(
        self, client: TestClient, mock_ctx: MockCtx, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression: manual re-sync must resolve a client *per repo owner*.

        A project may link N repos under different GitHub App installations
        (ADR 0026). Using the first repo's client for every repo would
        404/403 on repos owned elsewhere. We assert one client per owner and
        ``sync_repo`` (not ``sync_project``) called once per binding.
        """

        # Two bindings under two different owners.
        async def _list_github(int_repo: Any, project_id: str) -> list[Any]:
            from neura.projects.integrations import GitHubIntegrationConfig

            return [
                GitHubIntegrationConfig(repo_full_name="owner-a/repo1", repo_id=1),
                GitHubIntegrationConfig(repo_full_name="owner-b/repo2", repo_id=2),
            ]

        resolved_owners: list[str] = []

        async def _resolve(owner_login: str) -> AsyncMock:
            resolved_owners.append(owner_login)
            cli = AsyncMock()
            cli.close = AsyncMock()
            return cli

        synced_repos: list[str] = []

        class _FakeSync:
            def __init__(self, **kwargs: Any) -> None:
                self._client = kwargs["client"]

            async def sync_repo(self, project_id: str, repo_full_name: str) -> Any:
                synced_repos.append(repo_full_name)
                return SimpleNamespace(prs=0, comments=0, errors=[])

            async def sync_project(self, project_id: str) -> Any:  # pragma: no cover
                raise AssertionError("manual sync must call sync_repo per repo, not sync_project")

        monkeypatch.setattr("neura.projects.integrations.list_github_integrations", _list_github)
        monkeypatch.setattr("neura.github.app_auth.resolve_github_client_for_repo", _resolve)
        monkeypatch.setattr("neura.github.sync.GitHubRepoSync", _FakeSync)

        r = client.post("/api/github/sync/p1")
        assert r.status_code == 200
        # One client resolved per distinct owner; each repo synced exactly once.
        assert resolved_owners == ["owner-a", "owner-b"]
        assert synced_repos == ["owner-a/repo1", "owner-b/repo2"]
