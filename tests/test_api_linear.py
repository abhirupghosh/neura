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

    def test_board_project_not_found(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.project_repo.get.return_value = None
        response = client.get("/api/linear/projects/nonexistent/board")
        assert response.status_code == 404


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
