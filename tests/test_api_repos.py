"""Tests for the org-wide Repositories API (:mod:`neura.server.api_repos`).

Same Settings-isolation + mock-ctx pattern as ``test_api_github.py``.
Exercises empty-DB defaults, the aggregated repo rollup, the firehose
list with ``state`` + ``repo`` filters, pagination, and the
``state='merged'`` semantics that the repository layer special-cases.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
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
class MockCtx:
    github_pr_repo: Any = None
    gitnexus_snapshot_repo: Any = None
    redis: Any = None
    rows: list[dict[str, Any]] = field(default_factory=list)


@pytest.fixture
def mock_ctx() -> MockCtx:
    snap = AsyncMock()
    snap.get = AsyncMock(return_value=None)
    return MockCtx(github_pr_repo=AsyncMock(), gitnexus_snapshot_repo=snap)


@pytest.fixture(autouse=True)
def _stub_app_enumeration(monkeypatch: pytest.MonkeyPatch, request: Any) -> None:
    """Default: the GitHub App sees no repos.

    Most existing tests only seed the ``github_prs`` rollup and assert on
    it, so the App enumeration must be neutral (empty) unless a test
    opts in. The endpoint left-joins App repos with rollups and falls
    back to surfacing orphan cache rows for repos that aren't
    App-accessible — which keeps the legacy "rollup rows show up"
    assertions valid even with an empty App list.

    A test opts into a specific App-accessible repo set with the
    ``@pytest.mark.app_repos([...])`` marker.
    """
    from neura.github.repos_enumerator import AppAccessibleRepo

    marker = request.node.get_closest_marker("app_repos")
    repos: list[AppAccessibleRepo] = marker.args[0] if marker else []

    async def _fake_enumerate(**_: Any) -> list[AppAccessibleRepo]:
        return repos

    monkeypatch.setattr(
        "neura.server.api_repos.enumerate_app_accessible_repos",
        _fake_enumerate,
    )


@pytest.fixture
def app(mock_ctx: MockCtx) -> FastAPI:
    _make_settings()
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_repos import repos_router

    application = FastAPI()
    application.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    application.include_router(repos_router)
    application.state.ctx = mock_ctx
    return application


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


# ----------------------------------------------------------------------
# Helpers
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
        "comment_count": 0,
        "review_comment_count": 0,
        "review_count": 0,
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


# ----------------------------------------------------------------------
# GET /api/repos
# ----------------------------------------------------------------------


class TestListRepos:
    def test_empty_db_returns_empty_list(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_repos_summary.return_value = []
        r = client.get("/api/repos")
        assert r.status_code == 200
        assert r.json() == {"repos": []}

    def test_returns_aggregated_rows_after_seeding(
        self, client: TestClient, mock_ctx: MockCtx
    ) -> None:
        mock_ctx.github_pr_repo.list_repos_summary.return_value = [
            {
                "repo_full_name": "abhirupghosh/neura",
                "open_pr_count": 12,
                "closed_pr_count": 4,
                "merged_pr_count": 87,
                "total_pr_count": 103,
                "last_activity_at": datetime(2026, 5, 27, 22, 14, 1, tzinfo=UTC),
                "linked_project_ids": ["proj-uuid-1", "proj-uuid-2"],
            },
            {
                "repo_full_name": "abhirupghosh/pepper",
                "open_pr_count": 3,
                "closed_pr_count": 0,
                "merged_pr_count": 5,
                "total_pr_count": 8,
                "last_activity_at": datetime(2026, 5, 20, tzinfo=UTC),
                "linked_project_ids": ["proj-uuid-3"],
            },
        ]
        r = client.get("/api/repos")
        assert r.status_code == 200
        body = r.json()
        assert len(body["repos"]) == 2
        first = body["repos"][0]
        assert first["repo_full_name"] == "abhirupghosh/neura"
        assert first["open_pr_count"] == 12
        assert first["closed_pr_count"] == 4
        assert first["merged_pr_count"] == 87
        assert first["total_pr_count"] == 103
        assert first["linked_project_ids"] == ["proj-uuid-1", "proj-uuid-2"]
        assert first["last_activity_at"].startswith("2026-05-27T22:14:01")

    def test_503_when_repo_missing(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo = None
        r = client.get("/api/repos")
        assert r.status_code == 503

    def test_null_last_activity_serialized_as_none(
        self, client: TestClient, mock_ctx: MockCtx
    ) -> None:
        mock_ctx.github_pr_repo.list_repos_summary.return_value = [
            {
                "repo_full_name": "x/y",
                "open_pr_count": 0,
                "closed_pr_count": 0,
                "merged_pr_count": 0,
                "total_pr_count": 0,
                "last_activity_at": None,
                "linked_project_ids": ["p1"],
            }
        ]
        body = client.get("/api/repos").json()
        assert body["repos"][0]["last_activity_at"] is None


# ----------------------------------------------------------------------
# GET /api/repos — NEURA-620 broadened enumeration (App repos left-merge)
# ----------------------------------------------------------------------


def _app_repo(full_name: str) -> Any:
    from neura.github.repos_enumerator import AppAccessibleRepo

    return AppAccessibleRepo(
        repo_full_name=full_name,
        html_url=f"https://github.com/{full_name}",
        description=f"desc {full_name}",
        installation_id=1,
    )


class TestListReposBroadened:
    """The endpoint must surface every App-accessible repo, with PR
    rollups left-merged in (zeros when no cache row exists)."""

    @pytest.mark.app_repos([_app_repo("o/has-prs"), _app_repo("o/no-prs")])
    def test_app_repo_without_cache_appears_with_zero_counts(
        self, client: TestClient, mock_ctx: MockCtx
    ) -> None:
        mock_ctx.github_pr_repo.list_repos_summary.return_value = [
            {
                "repo_full_name": "o/has-prs",
                "open_pr_count": 5,
                "closed_pr_count": 1,
                "merged_pr_count": 9,
                "total_pr_count": 15,
                "last_activity_at": datetime(2026, 5, 1, tzinfo=UTC),
                "linked_project_ids": ["p1"],
            }
        ]
        body = client.get("/api/repos").json()
        by_name = {r["repo_full_name"]: r for r in body["repos"]}
        assert set(by_name) == {"o/has-prs", "o/no-prs"}

        # Repo with cache keeps its rollup.
        assert by_name["o/has-prs"]["open_pr_count"] == 5
        assert by_name["o/has-prs"]["merged_pr_count"] == 9

        # Repo with no cache still appears, zeroed, with no last activity.
        assert by_name["o/no-prs"]["open_pr_count"] == 0
        assert by_name["o/no-prs"]["total_pr_count"] == 0
        assert by_name["o/no-prs"]["last_activity_at"] is None
        assert by_name["o/no-prs"]["linked_project_ids"] == []

    @pytest.mark.app_repos([_app_repo("o/has-prs")])
    def test_html_url_and_description_surfaced(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_repos_summary.return_value = []
        body = client.get("/api/repos").json()
        repo = body["repos"][0]
        assert repo["html_url"] == "https://github.com/o/has-prs"
        assert repo["description"] == "desc o/has-prs"

    @pytest.mark.app_repos([_app_repo("o/b"), _app_repo("o/a")])
    def test_sorted_activity_desc_then_name_asc(
        self, client: TestClient, mock_ctx: MockCtx
    ) -> None:
        # o/a has recent activity; o/b has none. Active repo leads, then
        # the inactive tail sorts alphabetically.
        mock_ctx.github_pr_repo.list_repos_summary.return_value = [
            {
                "repo_full_name": "o/a",
                "open_pr_count": 1,
                "closed_pr_count": 0,
                "merged_pr_count": 0,
                "total_pr_count": 1,
                "last_activity_at": datetime(2026, 5, 27, tzinfo=UTC),
                "linked_project_ids": [],
            }
        ]
        body = client.get("/api/repos").json()
        assert [r["repo_full_name"] for r in body["repos"]] == ["o/a", "o/b"]

    def test_orphan_cache_row_still_shown_when_app_lists_nothing(
        self, client: TestClient, mock_ctx: MockCtx
    ) -> None:
        # App enumeration is empty (no marker) but a cache row exists —
        # e.g. an installation was removed. Don't lose the history.
        mock_ctx.github_pr_repo.list_repos_summary.return_value = [
            {
                "repo_full_name": "o/orphan",
                "open_pr_count": 2,
                "closed_pr_count": 0,
                "merged_pr_count": 0,
                "total_pr_count": 2,
                "last_activity_at": datetime(2026, 5, 10, tzinfo=UTC),
                "linked_project_ids": ["p1"],
            }
        ]
        body = client.get("/api/repos").json()
        assert [r["repo_full_name"] for r in body["repos"]] == ["o/orphan"]
        assert body["repos"][0]["open_pr_count"] == 2
        # Orphan rows have no App metadata.
        assert body["repos"][0]["html_url"] is None

    @pytest.mark.app_repos([_app_repo("o/a")])
    def test_enumeration_failure_degrades_to_cache_only(
        self, client: TestClient, mock_ctx: MockCtx, monkeypatch: Any
    ) -> None:
        async def _boom(**_: Any) -> Any:
            raise RuntimeError("github exploded")

        monkeypatch.setattr(
            "neura.server.api_repos.enumerate_app_accessible_repos",
            _boom,
        )
        mock_ctx.github_pr_repo.list_repos_summary.return_value = [
            {
                "repo_full_name": "o/cached",
                "open_pr_count": 3,
                "closed_pr_count": 0,
                "merged_pr_count": 0,
                "total_pr_count": 3,
                "last_activity_at": None,
                "linked_project_ids": [],
            }
        ]
        # Endpoint must not 500 — it degrades to the cache rollup only.
        r = client.get("/api/repos")
        assert r.status_code == 200
        assert [x["repo_full_name"] for x in r.json()["repos"]] == ["o/cached"]


# ----------------------------------------------------------------------
# GET /api/repos/prs
# ----------------------------------------------------------------------


class TestListRepoPRs:
    def test_empty_db_returns_empty_page(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_all.return_value = []
        r = client.get("/api/repos/prs")
        assert r.status_code == 200
        assert r.json() == {"prs": [], "next_cursor": None}

    def test_summary_view_omits_large_fields(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_all.return_value = [_pr_row(1, body="large")]
        r = client.get("/api/repos/prs?view=summary")
        assert r.status_code == 200
        body = r.json()
        assert body["prs"][0]["pr_number"] == 1
        assert "body" not in body["prs"][0]
        assert "labels_json" not in body["prs"][0]
        kwargs = mock_ctx.github_pr_repo.list_all.call_args.kwargs
        assert kwargs["summary"] is True

    def test_summary_view_reduces_serialized_pr_list_bytes(
        self, client: TestClient, mock_ctx: MockCtx
    ) -> None:
        row = _pr_row(
            1,
            body="large body " * 500,
            labels_json='["payload","efficiency","backend","frontend"]',
        )
        mock_ctx.github_pr_repo.list_all.side_effect = [[row], [row]]

        full = client.get("/api/repos/prs")
        summary = client.get("/api/repos/prs?view=summary")

        assert full.status_code == 200
        assert summary.status_code == 200
        assert len(summary.content) < len(full.content)
        assert "body" not in summary.json()["prs"][0]
        assert "labels_json" not in summary.json()["prs"][0]

    def test_default_state_is_open(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_all.return_value = []
        client.get("/api/repos/prs")
        kwargs = mock_ctx.github_pr_repo.list_all.call_args.kwargs
        assert kwargs.get("state") == "open"
        assert kwargs.get("limit") == 21

    def test_state_all_passes_none_to_repo(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_all.return_value = []
        client.get("/api/repos/prs?state=all")
        kwargs = mock_ctx.github_pr_repo.list_all.call_args.kwargs
        assert kwargs.get("state") is None
        assert kwargs.get("limit") == 21

    def test_filters_by_state_and_repo(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_all.return_value = [
            _pr_row(1, repo_full_name="o/r"),
        ]
        r = client.get("/api/repos/prs?state=open&repo=o/r&limit=10")
        assert r.status_code == 200
        body = r.json()
        assert len(body["prs"]) == 1
        assert body["prs"][0]["repo_full_name"] == "o/r"
        kwargs = mock_ctx.github_pr_repo.list_all.call_args.kwargs
        assert kwargs["state"] == "open"
        assert kwargs["repo_full_name"] == "o/r"
        assert kwargs["author_login"] is None
        assert kwargs["limit"] == 11

    def test_author_filter_forwarded(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_all.return_value = []
        client.get("/api/repos/prs?author=alice")
        kwargs = mock_ctx.github_pr_repo.list_all.call_args.kwargs
        assert kwargs.get("author_login") == "alice"

    def test_paginates_with_cursor(self, client: TestClient, mock_ctx: MockCtx) -> None:
        all_rows = [
            _pr_row(3, updated_at_remote=datetime(2026, 1, 5, tzinfo=UTC)),
            _pr_row(2, updated_at_remote=datetime(2026, 1, 4, tzinfo=UTC)),
            _pr_row(1, updated_at_remote=datetime(2026, 1, 3, tzinfo=UTC)),
        ]
        mock_ctx.github_pr_repo.list_all.return_value = all_rows
        r1 = client.get("/api/repos/prs?state=all&limit=2")
        page1 = r1.json()
        assert [p["pr_number"] for p in page1["prs"]] == [3, 2]
        assert page1["next_cursor"]

        r2 = client.get(f"/api/repos/prs?state=all&limit=2&cursor={page1['next_cursor']}")
        page2 = r2.json()
        assert [p["pr_number"] for p in page2["prs"]] == [1]
        assert page2["next_cursor"] is None
        kwargs = mock_ctx.github_pr_repo.list_all.call_args.kwargs
        assert kwargs["before_updated_at"] == "2026-01-04T00:00:00+00:00"
        assert kwargs["before_id"] == "pr-uuid-2"
        assert kwargs["limit"] == 3

    def test_paginates_with_uuid_ids(self, client: TestClient, mock_ctx: MockCtx) -> None:
        # NEURA-621 regression: asyncpg returns the id column as uuid.UUID.
        # _encode_cursor must json-serialize it and _apply_cursor must not
        # compare UUID < str — both raised 500s once the cache held real rows.
        import uuid

        all_rows = [
            _pr_row(3, id=uuid.uuid4(), updated_at_remote=datetime(2026, 1, 5, tzinfo=UTC)),
            _pr_row(2, id=uuid.uuid4(), updated_at_remote=datetime(2026, 1, 4, tzinfo=UTC)),
            _pr_row(1, id=uuid.uuid4(), updated_at_remote=datetime(2026, 1, 3, tzinfo=UTC)),
        ]
        mock_ctx.github_pr_repo.list_all.return_value = all_rows
        r1 = client.get("/api/repos/prs?state=all&limit=2")
        assert r1.status_code == 200
        page1 = r1.json()
        assert [p["pr_number"] for p in page1["prs"]] == [3, 2]
        assert page1["next_cursor"]

        r2 = client.get(f"/api/repos/prs?state=all&limit=2&cursor={page1['next_cursor']}")
        assert r2.status_code == 200
        page2 = r2.json()
        assert [p["pr_number"] for p in page2["prs"]] == [1]
        assert page2["next_cursor"] is None

    def test_invalid_state_rejected(self, client: TestClient) -> None:
        assert client.get("/api/repos/prs?state=bogus").status_code == 422

    def test_limit_bounds_enforced(self, client: TestClient) -> None:
        assert client.get("/api/repos/prs?limit=0").status_code == 422
        assert client.get("/api/repos/prs?limit=101").status_code == 422

    def test_503_when_repo_missing(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo = None
        r = client.get("/api/repos/prs")
        assert r.status_code == 503


# ----------------------------------------------------------------------
# Repository-level: list_all + list_repos_summary
# ----------------------------------------------------------------------


class TestRepoLayer:
    """Direct unit tests for the repository methods feeding the API."""

    @pytest.fixture
    def mock_db(self) -> AsyncMock:
        db = AsyncMock()
        db.execute = AsyncMock(return_value=[])
        db.pool = AsyncMock()
        db.dialect = "postgres"
        return db

    async def test_list_repos_summary_uses_group_by_and_array_agg(self, mock_db: AsyncMock) -> None:
        from neura.db.repositories.github_pr_repo import GitHubPRRepository

        repo = GitHubPRRepository(mock_db)
        mock_db.execute.return_value = []
        await repo.list_repos_summary()
        sql, args = mock_db.execute.call_args.args
        assert "GROUP BY repo_full_name" in sql
        assert "ARRAY_AGG(DISTINCT project_id)" in sql
        # Conditional aggregation, one round-trip.
        assert "FILTER (WHERE state = 'open')" in sql
        assert "merged_at_remote IS NOT NULL" in sql
        # Ordering must match the API contract.
        assert "ORDER BY MAX(updated_at_remote) DESC NULLS LAST" in sql
        assert args == ()

    async def test_list_all_no_filters(self, mock_db: AsyncMock) -> None:
        from neura.db.repositories.github_pr_repo import GitHubPRRepository

        repo = GitHubPRRepository(mock_db)
        await repo.list_all()
        sql, args = mock_db.execute.call_args.args
        assert "WHERE" not in sql
        assert "ORDER BY updated_at_remote DESC NULLS LAST, id DESC" in sql
        assert args == ()

    async def test_list_all_state_merged_uses_merged_at_remote(self, mock_db: AsyncMock) -> None:
        from neura.db.repositories.github_pr_repo import GitHubPRRepository

        repo = GitHubPRRepository(mock_db)
        await repo.list_all(state="merged")
        sql, args = mock_db.execute.call_args.args
        assert "merged_at_remote IS NOT NULL" in sql
        assert args == ()

    async def test_list_all_state_closed_excludes_merged(self, mock_db: AsyncMock) -> None:
        from neura.db.repositories.github_pr_repo import GitHubPRRepository

        repo = GitHubPRRepository(mock_db)
        await repo.list_all(state="closed")
        sql, args = mock_db.execute.call_args.args
        assert "state = %s AND merged_at_remote IS NULL" in sql
        assert args == ("closed",)

    async def test_list_all_combines_filters(self, mock_db: AsyncMock) -> None:
        from neura.db.repositories.github_pr_repo import GitHubPRRepository

        repo = GitHubPRRepository(mock_db)
        await repo.list_all(state="open", repo_full_name="o/r", author_login="alice")
        sql, args = mock_db.execute.call_args.args
        assert "state = %s" in sql
        assert "repo_full_name = %s" in sql
        assert "author_login ILIKE %s" in sql
        assert args == ("open", "o/r", "%alice%")

    async def test_list_all_applies_keyset_cursor_and_limit(
        self,
        mock_db: AsyncMock,
    ) -> None:
        from neura.db.repositories.github_pr_repo import GitHubPRRepository

        repo = GitHubPRRepository(mock_db)
        await repo.list_all(
            state="open",
            repo_full_name="o/r",
            author_login="alice",
            before_updated_at="2026-01-04T00:00:00+00:00",
            before_id="pr-uuid-2",
            limit=3,
        )
        sql, args = mock_db.execute.call_args.args
        assert "state = %s" in sql
        assert "repo_full_name = %s" in sql
        assert "author_login ILIKE %s" in sql
        assert "updated_at_remote < %s" in sql
        assert "updated_at_remote IS NULL" in sql
        assert "updated_at_remote = %s AND id < %s" in sql
        assert "ORDER BY updated_at_remote DESC NULLS LAST, id DESC" in sql
        assert "LIMIT %s" in sql
        assert args == (
            "open",
            "o/r",
            "%alice%",
            "2026-01-04T00:00:00+00:00",
            "2026-01-04T00:00:00+00:00",
            "pr-uuid-2",
            3,
        )

    async def test_list_all_summary_projects_compact_columns(
        self,
        mock_db: AsyncMock,
    ) -> None:
        from neura.db.repositories.github_pr_repo import GitHubPRRepository

        repo = GitHubPRRepository(mock_db)
        await repo.list_all(summary=True)
        sql, args = mock_db.execute.call_args.args
        assert "SELECT *" not in sql
        assert "body" not in sql
        assert "labels_json" not in sql
        assert "comment_count" in sql
        assert args == ()

    async def test_list_all_null_cursor_stays_in_null_partition(
        self,
        mock_db: AsyncMock,
    ) -> None:
        from neura.db.repositories.github_pr_repo import GitHubPRRepository

        repo = GitHubPRRepository(mock_db)
        await repo.list_all(before_id="pr-null", limit=2)
        sql, args = mock_db.execute.call_args.args
        assert "updated_at_remote IS NULL AND id < %s" in sql
        assert "ORDER BY updated_at_remote DESC NULLS LAST, id DESC" in sql
        assert "LIMIT %s" in sql
        assert args == ("pr-null", 2)

    async def test_upsert_with_project_uses_named_constraint(self, mock_db: AsyncMock) -> None:
        """The linked path conflict-targets the 3-column natural key."""
        from neura.db.repositories.github_pr_repo import GitHubPRRepository

        repo = GitHubPRRepository(mock_db)
        await repo.upsert(
            project_id="p1",
            repo_full_name="o/r",
            pr_number=7,
            title="hi",
        )
        # First call is the INSERT ... ON CONFLICT.
        sql, args = mock_db.execute.call_args_list[0].args
        assert "ON CONFLICT (project_id, repo_full_name, pr_number)" in sql
        assert "WHERE project_id IS NULL" not in sql
        assert args[0] == "p1"

    async def test_upsert_unlinked_uses_partial_index_conflict(self, mock_db: AsyncMock) -> None:
        """project_id=None routes through the partial-index conflict target."""
        from neura.db.repositories.github_pr_repo import GitHubPRRepository

        repo = GitHubPRRepository(mock_db)
        await repo.upsert(
            project_id=None,
            repo_full_name="o/r",
            pr_number=7,
            title="hi",
        )
        sql, args = mock_db.execute.call_args_list[0].args
        assert "ON CONFLICT (repo_full_name, pr_number)" in sql
        assert "WHERE project_id IS NULL" in sql
        # project_id placeholder is bound to None.
        assert args[0] is None
        assert args[1] == "o/r"
        assert args[2] == 7

    async def test_get_with_null_project_uses_is_null(self, mock_db: AsyncMock) -> None:
        from neura.db.repositories.github_pr_repo import GitHubPRRepository

        repo = GitHubPRRepository(mock_db)
        await repo.get(None, 7, repo_full_name="o/r")
        sql, args = mock_db.execute.call_args.args
        assert "project_id IS NULL" in sql
        assert args == ("o/r", 7)


class TestRepoHub:
    @pytest.mark.app_repos([_app_repo("abhirupghosh/neura")])
    def test_returns_hub_without_gitnexus(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_repos_summary.return_value = []
        r = client.get("/api/repos/abhirupghosh/neura/hub")
        assert r.status_code == 200
        body = r.json()
        assert body["repo"]["repo_full_name"] == "abhirupghosh/neura"
        assert body["gitnexus"] is None

    @pytest.mark.app_repos([_app_repo("abhirupghosh/neura")])
    def test_includes_gitnexus_snapshot(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_repos_summary.return_value = []
        mock_ctx.gitnexus_snapshot_repo.get.return_value = {
            "repo_full_name": "abhirupghosh/neura",
            "indexed_at": datetime(2026, 8, 29, 5, 0, tzinfo=UTC),
            "last_commit": "abc123",
            "stats": {"nodes": 10, "communities": 2},
            "clusters": [{"name": "auth", "size": 4}],
            "processes": [{"name": "login"}],
        }
        r = client.get("/api/repos/abhirupghosh/neura/hub")
        assert r.status_code == 200
        gn = r.json()["gitnexus"]
        assert gn["last_commit"] == "abc123"
        assert gn["clusters"][0]["name"] == "auth"

    def test_unknown_repo_404(self, client: TestClient, mock_ctx: MockCtx) -> None:
        mock_ctx.github_pr_repo.list_repos_summary.return_value = []
        r = client.get("/api/repos/nope/missing")
        assert r.status_code == 404

    def test_invalid_slug_404(self, client: TestClient) -> None:
        r = client.get("/api/repos/bad owner/name")
        assert r.status_code == 404

    @pytest.mark.app_repos([_app_repo("abhirupghosh/neura")])
    def test_gitnexus_endpoint_404_when_empty(self, client: TestClient, mock_ctx: MockCtx) -> None:
        r = client.get("/api/repos/abhirupghosh/neura/gitnexus")
        assert r.status_code == 404


def test_hub_path_is_not_shadowed_by_repo_config_router() -> None:
    """Bare ``/api/repos/{owner}/{name}`` is shadowed by the repo-config stub.

    ``neura.main`` includes ``api_router`` before ``repos_router``, so the
    frontend relies on ``/hub`` reaching :func:`get_repo_hub`. Mirror that
    include order here (building the full app reconfigures logging).
    """
    from starlette.routing import Match

    from neura.server.api import api_router
    from neura.server.api_repos import repos_router

    app = FastAPI()
    app.include_router(api_router)
    app.include_router(repos_router)

    def _endpoint(path: str) -> str:
        scope = {"type": "http", "path": path, "method": "GET", "root_path": ""}
        for route in app.router.routes:
            match, _ = route.matches(scope)
            if match == Match.FULL:
                return route.endpoint.__name__
        return ""

    assert _endpoint("/api/repos/abhirupghosh/platform") == "get_repo_config"
    assert _endpoint("/api/repos/abhirupghosh/platform/hub") == "get_repo_hub"
