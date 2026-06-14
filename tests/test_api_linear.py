"""Tests for Linear API routes.

Per-user Linear OAuth was retired (migration
``046_drop_linear_oauth_surfaces``); every Linear API call now
authenticates with the org-wide ``LINEAR_API_KEY``. The OAuth status /
disconnect / admin-config endpoints and their frontend-origin helpers
were removed, so the tests that covered them are gone too.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from neura.config import Settings
from neura.db.repositories.linear_issue_repo import LinearIssueRepository
from neura.db.repositories.linear_team_repo import LinearTeamRepository


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "GITHUB_WEBHOOK_SECRET": "test-secret",
        "API_AUTH_TOKEN": "",
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


@dataclass
class MockUser:
    id: str = "test-user-1"
    role: str = "admin"
    is_active: bool = True


@dataclass
class MockContext:
    db_pool: Any = None
    linear_issue_repo: Any = None
    linear_workflow_state_repo: Any = None
    linear_team_repo: Any = None
    project_repo: Any = None


@pytest.fixture
def mock_ctx() -> MockContext:
    ctx = MockContext(
        db_pool=AsyncMock(),
        linear_issue_repo=AsyncMock(),
        linear_workflow_state_repo=AsyncMock(),
        linear_team_repo=AsyncMock(),
        project_repo=AsyncMock(),
    )
    ctx.project_repo.get_by_slug.return_value = None
    return ctx


@pytest.fixture
def app(mock_ctx: MockContext) -> Any:
    from fastapi import FastAPI
    from starlette.middleware.base import BaseHTTPMiddleware

    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_linear import linear_router
    from neura.server.api_projects import project_router

    _make_settings()

    application = FastAPI()
    application.dependency_overrides[api_auth_dependency] = lambda: "test-api-token"
    application.include_router(linear_router)
    application.include_router(project_router)
    application.state.ctx = mock_ctx
    application.state.mock_user = MockUser()

    # Inject a mock admin user on every request for testing
    class InjectUserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = application.state.mock_user
            return await call_next(request)

    application.add_middleware(InjectUserMiddleware)

    return application


@pytest.fixture
def client(app: Any) -> TestClient:
    return TestClient(app)


class TestTeams:
    def test_list_teams_from_cache(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.linear_team_repo.list_all.return_value = [
            {"id": "t1", "name": "Engineering", "key": "ENG"}
        ]
        response = client.get("/api/linear/teams")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["name"] == "Engineering"


class TestLinearMetadata:
    def test_list_linear_projects(self, client: TestClient) -> None:
        mock_linear_client = AsyncMock()
        mock_linear_client.get_projects.return_value = [
            {
                "id": "lp1",
                "name": "Alpha",
                "description": "Test project",
                "state": "planned",
                "url": "https://linear.app/project/alpha",
                "teams": {"nodes": [{"id": "t1", "name": "Engineering", "key": "ENG"}]},
            }
        ]

        with patch("neura.server.api_linear._get_linear_client", return_value=mock_linear_client):
            response = client.get("/api/linear/projects")

        assert response.status_code == 200
        data = response.json()
        assert data[0]["id"] == "lp1"
        assert data[0]["team_ids"] == ["t1"]
        mock_linear_client.close.assert_called_once()

    def test_get_linear_project_detail(self, client: TestClient) -> None:
        mock_linear_client = AsyncMock()
        mock_linear_client.get_project.return_value = {
            "id": "lp1",
            "name": "Alpha",
            "description": "Test project",
            "state": "planned",
            "url": "https://linear.app/project/alpha",
            "teams": {"nodes": [{"id": "t1", "name": "Engineering", "key": "ENG"}]},
        }

        with patch("neura.server.api_linear._get_linear_client", return_value=mock_linear_client):
            response = client.get("/api/linear/projects/lp1")

        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Alpha"
        assert data["team_names"] == ["Engineering"]

    def test_list_linear_users_for_team(self, client: TestClient) -> None:
        mock_linear_client = AsyncMock()
        mock_linear_client.get_users.return_value = [
            {
                "id": "u1",
                "name": "Alice",
                "email": "alice@example.com",
                "displayName": "Alice",
                "avatarUrl": None,
                "active": True,
                "teams": {"nodes": [{"id": "t1"}]},
            },
            {
                "id": "u2",
                "name": "Inactive",
                "active": False,
                "teams": {"nodes": [{"id": "t1"}]},
            },
        ]

        with patch("neura.server.api_linear._get_linear_client", return_value=mock_linear_client):
            response = client.get("/api/linear/users?team_id=t1")

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["id"] == "u1"
        assert data[0]["avatar_url"] is None

    def test_list_linear_labels(self, client: TestClient) -> None:
        mock_linear_client = AsyncMock()
        mock_linear_client.get_labels.return_value = [{"id": "l1", "name": "Bug", "color": "#f00"}]

        with patch("neura.server.api_linear._get_linear_client", return_value=mock_linear_client):
            response = client.get("/api/linear/labels/t1")

        assert response.status_code == 200
        data = response.json()
        assert data == [{"id": "l1", "name": "Bug", "color": "#f00"}]


class TestLinearClientAuth:
    def test_missing_api_key_returns_503(self, client: TestClient) -> None:
        """With no ``LINEAR_API_KEY`` configured, Linear API reads 503."""
        # No team cache → falls through to the live client, which needs a key.
        client.app.state.ctx.linear_team_repo.list_all.return_value = []
        with patch(
            "neura.config.get_settings",
            return_value=_make_settings(LINEAR_API_KEY=""),
        ):
            response = client.get("/api/linear/teams")
        assert response.status_code == 503

    async def test_client_sends_api_key_without_bearer_prefix(self) -> None:
        """Personal API keys must go in the Authorization header raw — Linear
        rejects ``Bearer <api_key>`` with INPUT_ERROR (regression guard for #225).
        """
        from neura.server.api_linear import _get_linear_client

        with patch(
            "neura.config.get_settings",
            return_value=_make_settings(LINEAR_API_KEY="lin_api_test"),
        ):
            linear_client = await _get_linear_client(request=None)  # request unused
        try:
            assert linear_client._client.headers["Authorization"] == "lin_api_test"
        finally:
            await linear_client.close()


class TestBoard:
    def test_board_no_team(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "",
            "linear_project_id": "",
        }
        response = client.get("/api/linear/projects/p1/board")
        assert response.status_code == 200
        data = response.json()
        assert data["columns"] == []

    def test_board_with_data(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "t1",
            "linear_project_id": "lp1",
        }
        mock_ctx.linear_workflow_state_repo.list_by_team.return_value = [
            {"id": "s1", "name": "Todo", "type": "unstarted", "position": 0, "color": "#ccc"}
        ]
        mock_ctx.linear_issue_repo.list_by_project.return_value = [
            {
                "id": "i1",
                "identifier": "ENG-1",
                "title": "Issue",
                "description": "Heavy board description",
                "state_id": "s1",
                "sort_order": 1,
                "priority": 0,
            }
        ]
        response = client.get("/api/linear/projects/p1/board")
        assert response.status_code == 200
        data = response.json()
        assert len(data["columns"]) == 1
        assert len(data["columns"][0]["issues"]) == 1
        assert data["columns"][0]["issues"][0]["description"] == "Heavy board description"

    def test_board_summary_omits_issue_description(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "t1",
            "linear_project_id": "lp1",
        }
        mock_ctx.linear_workflow_state_repo.list_by_team.return_value = [
            {"id": "s1", "name": "Todo", "type": "unstarted", "position": 0, "color": "#ccc"}
        ]
        mock_ctx.linear_issue_repo.list_summaries_by_project.return_value = [
            {
                "id": "i1",
                "identifier": "ENG-1",
                "title": "Issue",
                "state_id": "s1",
                "sort_order": 1,
                "priority": 0,
            }
        ]

        response = client.get("/api/linear/projects/p1/board?view=summary")

        assert response.status_code == 200
        issue = response.json()["columns"][0]["issues"][0]
        assert issue["id"] == "i1"
        assert "description" not in issue
        mock_ctx.linear_issue_repo.list_summaries_by_project.assert_awaited_once_with(
            "lp1",
            limit=None,
        )
        mock_ctx.linear_issue_repo.list_by_project.assert_not_awaited()

    def test_board_summary_per_column_limit_uses_state_scoped_repo_queries(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "t1",
            "linear_project_id": "lp1",
        }
        mock_ctx.linear_workflow_state_repo.list_by_team.return_value = [
            {"id": "s1", "name": "Todo", "type": "unstarted", "position": 0, "color": "#ccc"},
            {
                "id": "s2",
                "name": "In Progress",
                "type": "started",
                "position": 1,
                "color": "#0ea5e9",
            },
        ]
        mock_ctx.linear_issue_repo.list_filtered_summaries.side_effect = [
            [
                {
                    "id": "i1",
                    "identifier": "ENG-1",
                    "title": "Issue",
                    "state_id": "s1",
                    "sort_order": 1,
                    "priority": 0,
                }
            ],
            [],
        ]
        mock_ctx.linear_issue_repo.count_filtered.side_effect = [3, 0]

        response = client.get("/api/linear/projects/p1/board?view=summary&per_column_limit=2")

        assert response.status_code == 200
        payload = response.json()
        assert len(payload["columns"]) == 2
        assert payload["columns"][0]["total"] == 3
        assert payload["columns"][0]["limit"] == 2
        assert payload["columns"][0]["next_cursor"] == "2"
        assert payload["columns"][0]["issues"][0]["id"] == "i1"
        assert payload["columns"][1]["total"] == 0
        assert "next_cursor" not in payload["columns"][1]
        mock_ctx.linear_issue_repo.list_filtered_summaries.assert_any_await(
            project_id="lp1",
            state_id="s1",
            limit=2,
            offset=0,
        )
        mock_ctx.linear_issue_repo.list_filtered_summaries.assert_any_await(
            project_id="lp1",
            state_id="s2",
            limit=2,
            offset=0,
        )
        mock_ctx.linear_issue_repo.count_filtered.assert_any_await(
            project_id="lp1",
            state_id="s1",
        )
        mock_ctx.linear_issue_repo.count_filtered.assert_any_await(
            project_id="lp1",
            state_id="s2",
        )
        mock_ctx.linear_issue_repo.list_summaries_by_project.assert_not_awaited()

    def test_board_rejects_invalid_per_column_limit(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "t1",
            "linear_project_id": "lp1",
        }
        response = client.get("/api/linear/projects/p1/board?per_column_limit=0")
        assert response.status_code == 422

    def test_board_summary_reduces_serialized_issue_bytes(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "t1",
            "linear_project_id": "lp1",
        }
        mock_ctx.linear_workflow_state_repo.list_by_team.return_value = [
            {"id": "s1", "name": "Todo", "type": "unstarted", "position": 0, "color": "#ccc"}
        ]
        full_row = {
            "id": "i1",
            "identifier": "ENG-1",
            "title": "Issue",
            "description": "Heavy board description " * 500,
            "state_id": "s1",
            "sort_order": 1,
            "priority": 0,
        }
        summary_row = {key: value for key, value in full_row.items() if key != "description"}
        mock_ctx.linear_issue_repo.list_by_project.return_value = [full_row]
        mock_ctx.linear_issue_repo.list_summaries_by_project.return_value = [summary_row]

        full = client.get("/api/linear/projects/p1/board")
        summary = client.get("/api/linear/projects/p1/board?view=summary")

        assert full.status_code == 200
        assert summary.status_code == 200
        assert len(summary.content) < len(full.content)
        assert "description" not in summary.json()["columns"][0]["issues"][0]

    def test_board_project_not_found(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.project_repo.get.return_value = None
        response = client.get("/api/linear/projects/nonexistent/board")
        assert response.status_code == 404


class TestIssueList:
    def test_list_issues_legacy_shape_uses_repo_scope(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "t1",
            "linear_project_id": "lp1",
        }
        mock_ctx.linear_issue_repo.list_filtered.return_value = [
            {
                "id": "i1",
                "identifier": "ENG-1",
                "title": "Issue",
                "description": "Heavy issue description",
                "state_id": "s1",
                "sort_order": 1,
                "priority": 0,
            }
        ]

        response = client.get("/api/linear/projects/p1/issues")

        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert data[0]["id"] == "i1"
        assert data[0]["description"] == "Heavy issue description"
        mock_ctx.linear_issue_repo.list_filtered.assert_awaited_once_with(
            project_id="lp1",
            team_id=None,
            state_id=None,
            q=None,
            limit=None,
            offset=0,
        )
        mock_ctx.linear_issue_repo.count_filtered.assert_not_awaited()

    def test_list_issues_paginates_and_pushes_filters_to_repo(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "t1",
            "linear_project_id": "lp1",
        }
        mock_ctx.linear_issue_repo.list_filtered.return_value = [
            {
                "id": "i3",
                "identifier": "ENG-3",
                "title": "Auth bug",
                "description": "Heavy auth description",
                "state_id": "s1",
                "sort_order": 3,
                "priority": 0,
            }
        ]
        mock_ctx.linear_issue_repo.count_filtered.return_value = 5

        response = client.get("/api/linear/projects/p1/issues?state_id=s1&limit=2&page=2&q=auth")

        assert response.status_code == 200
        data = response.json()
        assert data["items"][0]["id"] == "i3"
        assert data["total"] == 5
        assert data["limit"] == 2
        assert data["page"] == 2
        assert data["next_cursor"] == "4"
        assert data["items"][0]["description"] == "Heavy auth description"
        # Single binding (the common case): offset/limit pushed straight to
        # the repo. Multi-binding pooling is exercised in the new fan-out tests.
        mock_ctx.linear_issue_repo.list_filtered.assert_awaited_once_with(
            project_id="lp1",
            team_id=None,
            state_id="s1",
            q="auth",
            limit=2,
            offset=2,
        )
        mock_ctx.linear_issue_repo.count_filtered.assert_awaited_once_with(
            project_id="lp1",
            team_id=None,
            state_id="s1",
            q="auth",
        )

    def test_list_issues_summary_omits_description(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "t1",
            "linear_project_id": "lp1",
        }
        mock_ctx.linear_issue_repo.list_filtered_summaries.return_value = [
            {
                "id": "i3",
                "identifier": "ENG-3",
                "title": "Auth bug",
                "state_id": "s1",
                "sort_order": 3,
                "priority": 0,
            }
        ]
        mock_ctx.linear_issue_repo.count_filtered.return_value = 1

        response = client.get(
            "/api/linear/projects/p1/issues?state_id=s1&limit=2&q=auth&view=summary"
        )

        assert response.status_code == 200
        data = response.json()
        assert data["items"][0]["id"] == "i3"
        assert "description" not in data["items"][0]
        assert data["total"] == 1
        mock_ctx.linear_issue_repo.list_filtered_summaries.assert_awaited_once_with(
            project_id="lp1",
            team_id=None,
            state_id="s1",
            q="auth",
            limit=2,
            offset=0,
        )
        mock_ctx.linear_issue_repo.list_filtered.assert_not_awaited()

    def test_list_issues_summary_reduces_serialized_issue_bytes(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "t1",
            "linear_project_id": "lp1",
        }
        full_row = {
            "id": "i3",
            "identifier": "ENG-3",
            "title": "Auth bug",
            "description": "Heavy auth description " * 500,
            "state_id": "s1",
            "sort_order": 3,
            "priority": 0,
        }
        summary_row = {key: value for key, value in full_row.items() if key != "description"}
        mock_ctx.linear_issue_repo.list_filtered.return_value = [full_row]
        mock_ctx.linear_issue_repo.list_filtered_summaries.return_value = [summary_row]
        mock_ctx.linear_issue_repo.count_filtered.return_value = 1

        full = client.get("/api/linear/projects/p1/issues?state_id=s1&limit=2&q=auth")
        summary = client.get(
            "/api/linear/projects/p1/issues?state_id=s1&limit=2&q=auth&view=summary"
        )

        assert full.status_code == 200
        assert summary.status_code == 200
        assert len(summary.content) < len(full.content)
        assert "description" not in summary.json()["items"][0]

    def test_list_issues_team_scope_when_project_has_no_linear_project(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "t1",
            "linear_project_id": "",
        }
        mock_ctx.linear_issue_repo.list_filtered.return_value = []
        mock_ctx.linear_issue_repo.count_filtered.return_value = 0

        response = client.get("/api/linear/projects/p1/issues?cursor=20&limit=10")

        assert response.status_code == 200
        assert response.json()["cursor"] == "20"
        mock_ctx.linear_issue_repo.list_filtered.assert_awaited_once_with(
            project_id=None,
            team_id="t1",
            state_id=None,
            q=None,
            limit=10,
            offset=20,
        )

    def test_list_issues_rejects_invalid_cursor(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "t1",
            "linear_project_id": "",
        }

        response = client.get("/api/linear/projects/p1/issues?cursor=bad&limit=10")

        assert response.status_code == 400

    def test_list_issues_without_linear_scope_does_not_count_all_issues(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "linear_team_id": "",
            "linear_project_id": "",
        }

        response = client.get("/api/linear/projects/p1/issues?limit=10")

        assert response.status_code == 200
        assert response.json() == {
            "items": [],
            "total": 0,
            "limit": 10,
            "page": None,
            "cursor": None,
            "next_cursor": None,
        }
        mock_ctx.linear_issue_repo.list_filtered.assert_not_awaited()
        mock_ctx.linear_issue_repo.count_filtered.assert_not_awaited()


class TestLinearIssueRepository:
    async def test_list_filtered_pushes_filters_limit_and_offset_to_sql(self) -> None:
        mock_db = AsyncMock()
        mock_db.execute.return_value = []
        repo = LinearIssueRepository(mock_db)

        await repo.list_filtered(
            project_id="lp1",
            team_id="t1",
            state_id="s1",
            q="Auth",
            limit=25,
            offset=50,
        )

        sql, args = mock_db.execute.call_args.args
        assert "project_id = %s" in sql
        assert "team_id = %s" in sql
        assert "state_id = %s" in sql
        assert "LOWER(identifier) LIKE %s" in sql
        assert "LOWER(title) LIKE %s" in sql
        assert "LOWER(COALESCE(description, '')) LIKE %s" in sql
        assert "ORDER BY sort_order, id LIMIT %s OFFSET %s" in sql
        assert args == ("lp1", "t1", "s1", "%auth%", "%auth%", "%auth%", 25, 50)

    async def test_count_filtered_uses_same_filters(self) -> None:
        mock_db = AsyncMock()
        mock_db.execute.return_value = [{"count": 7}]
        repo = LinearIssueRepository(mock_db)

        total = await repo.count_filtered(project_id="lp1", state_id="s1", q="ENG-")

        sql, args = mock_db.execute.call_args.args
        assert total == 7
        assert sql.startswith("SELECT COUNT(*) AS count FROM linear_issues WHERE")
        assert "project_id = %s" in sql
        assert "state_id = %s" in sql
        assert args == ("lp1", "s1", "%eng-%", "%eng-%", "%eng-%")

    async def test_list_filtered_summaries_uses_filters_and_projection(self) -> None:
        mock_db = AsyncMock()
        mock_db.execute.return_value = []
        repo = LinearIssueRepository(mock_db)

        await repo.list_filtered_summaries(
            project_id="lp1",
            team_id="t1",
            state_id="s1",
            q="Auth",
            limit=25,
            offset=50,
        )

        sql, args = mock_db.execute.call_args.args
        select_clause = sql.split(" FROM ", 1)[0]
        assert sql.startswith("SELECT id, identifier, title")
        assert "SELECT *" not in sql
        assert "description" not in select_clause
        assert "project_id = %s" in sql
        assert "team_id = %s" in sql
        assert "state_id = %s" in sql
        assert "LOWER(identifier) LIKE %s" in sql
        assert "LOWER(title) LIKE %s" in sql
        assert "LOWER(COALESCE(description, '')) LIKE %s" in sql
        assert "ORDER BY sort_order, id LIMIT %s OFFSET %s" in sql
        assert args == ("lp1", "t1", "s1", "%auth%", "%auth%", "%auth%", 25, 50)

    async def test_get_summary_projects_compact_columns(self) -> None:
        mock_db = AsyncMock()
        mock_db.execute.side_effect = [[{"id": "i1"}]]
        repo = LinearIssueRepository(mock_db)

        row = await repo.get_summary("i1")

        sql, args = mock_db.execute.call_args.args
        assert row == {"id": "i1"}
        assert sql.startswith("SELECT id, identifier, title")
        assert "SELECT *" not in sql
        assert "description" not in sql
        assert "WHERE id = %s" in sql
        assert args == ("i1",)

    async def test_list_summaries_by_project_omits_description(self) -> None:
        mock_db = AsyncMock()
        mock_db.execute.return_value = []
        repo = LinearIssueRepository(mock_db)

        await repo.list_summaries_by_project("lp1")

        sql, args = mock_db.execute.call_args.args
        assert "SELECT *" not in sql
        assert "description" not in sql
        assert "WHERE project_id = %s" in sql
        assert "ORDER BY sort_order, id" in sql
        assert args == ("lp1",)

    async def test_list_summaries_by_project_supports_limit(self) -> None:
        mock_db = AsyncMock()
        mock_db.execute.return_value = []
        repo = LinearIssueRepository(mock_db)

        await repo.list_summaries_by_project("lp1", limit=50, offset=100)

        sql, args = mock_db.execute.call_args.args
        assert "ORDER BY sort_order, id LIMIT %s OFFSET %s" in sql
        assert args == ("lp1", 50, 100)

    async def test_list_child_summaries_omits_description(self) -> None:
        mock_db = AsyncMock()
        mock_db.execute.return_value = []
        repo = LinearIssueRepository(mock_db)

        await repo.list_child_summaries("NEU-1")

        sql, args = mock_db.execute.call_args.args
        assert "SELECT *" not in sql
        assert "description" not in sql
        assert "WHERE parent_id = %s" in sql
        assert "ORDER BY sort_order, id" in sql
        assert args == ("NEU-1",)

    async def test_list_child_summaries_supports_limit(self) -> None:
        mock_db = AsyncMock()
        mock_db.execute.return_value = []
        repo = LinearIssueRepository(mock_db)

        await repo.list_child_summaries("NEU-1", limit=25, offset=50)

        sql, args = mock_db.execute.call_args.args
        assert "ORDER BY sort_order, id LIMIT %s OFFSET %s" in sql
        assert args == ("NEU-1", 25, 50)

    async def test_list_team_root_summaries_with_child_counts_uses_projection(self) -> None:
        mock_db = AsyncMock()
        mock_db.execute.return_value = []
        repo = LinearIssueRepository(mock_db)

        await repo.list_team_root_summaries_with_child_counts("team-1")

        sql, args = mock_db.execute.call_args.args
        assert "SELECT *" not in sql
        assert "description" not in sql
        assert "COUNT(*) AS child_count" in sql
        assert "parent_id IS NOT NULL" in sql
        assert "i.parent_id IS NULL OR i.parent_id = ''" in sql
        assert "ORDER BY i.sort_order, i.id" in sql
        assert args == ("team-1", "team-1")

    async def test_list_team_root_summaries_with_child_counts_supports_limit(
        self,
    ) -> None:
        mock_db = AsyncMock()
        mock_db.execute.return_value = []
        repo = LinearIssueRepository(mock_db)

        await repo.list_team_root_summaries_with_child_counts(
            "team-1",
            limit=100,
            offset=200,
        )

        sql, args = mock_db.execute.call_args.args
        assert "LIMIT %s OFFSET %s" in sql
        assert args == ("team-1", "team-1", 100, 200)


class TestLinearTeamRepository:
    async def test_list_with_issue_counts_uses_aggregate_query(self) -> None:
        mock_db = AsyncMock()
        mock_db.dialect = "postgres"
        mock_db.execute.return_value = [{"id": "team-1", "issue_count": 2}]
        repo = LinearTeamRepository(mock_db)

        rows = await repo.list_with_issue_counts()

        sql, args = mock_db.execute.call_args.args
        assert rows == [{"id": "team-1", "issue_count": 2}]
        assert "COUNT(i.id) AS issue_count" in sql
        assert "LEFT JOIN linear_issues i ON i.team_id = t.id" in sql
        assert 't."key" AS key' in sql
        assert 'GROUP BY t.id, t.name, t."key"' in sql
        assert "description" not in sql
        assert args == ()


class TestIssueUpdates:
    def test_update_issue_normalizes_empty_assignee(
        self,
        client: TestClient,
    ) -> None:
        mock_linear_client = AsyncMock()
        mock_linear_client.update_issue.return_value = {
            "issue": {
                "id": "i1",
                "identifier": "L6-1",
                "title": "Issue",
                "url": "https://linear.app/issue/L6-1",
                "state": {"id": "s1", "name": "Backlog", "type": "backlog"},
                "assignee": {},
                "labels": {"nodes": []},
            }
        }

        with patch("neura.server.api_linear._get_linear_client", return_value=mock_linear_client):
            response = client.patch(
                "/api/linear/issues/i1",
                json={"description": "updated", "assignee_id": "", "label_ids": []},
            )

        assert response.status_code == 200
        mock_linear_client.update_issue.assert_called_once_with(
            "i1",
            {"description": "updated", "assigneeId": None, "labelIds": []},
        )
        mock_ctx = client.app.state.ctx
        mock_ctx.linear_issue_repo.update.assert_called_once()
