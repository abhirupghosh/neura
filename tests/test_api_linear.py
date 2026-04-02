"""Tests for Linear API routes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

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


@dataclass
class MockContext:
    db_pool: Any = None
    linear_oauth_config_repo: Any = None
    user_linear_tokens_repo: Any = None
    linear_issue_repo: Any = None
    linear_workflow_state_repo: Any = None
    linear_team_repo: Any = None
    project_repo: Any = None


@pytest.fixture
def mock_ctx() -> MockContext:
    ctx = MockContext(
        db_pool=AsyncMock(),
        linear_oauth_config_repo=AsyncMock(),
        user_linear_tokens_repo=AsyncMock(),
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

    from neura.server.api_linear import linear_public_router, linear_router
    from neura.server.api_projects import project_router

    _make_settings()

    with patch("neura.server.api_auth._get_api_auth_token", return_value=""):
        application = FastAPI()
        application.include_router(linear_router)
        application.include_router(linear_public_router)
        application.include_router(project_router)
        application.state.ctx = mock_ctx

    # Inject a mock admin user on every request for testing
    class InjectUserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = MockUser()
            return await call_next(request)

    application.add_middleware(InjectUserMiddleware)

    return application


@pytest.fixture
def client(app: Any) -> TestClient:
    return TestClient(app)


class TestOAuthStatus:
    def test_not_connected(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.user_linear_tokens_repo.get_by_user.return_value = None
        response = client.get("/api/linear/oauth/status")
        assert response.status_code == 200
        data = response.json()
        assert data["connected"] is False

    def test_connected(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.user_linear_tokens_repo.get_by_user.return_value = {
            "linear_user_id": "lu1",
            "token_expires_at": "2026-12-31T00:00:00",
        }
        response = client.get("/api/linear/oauth/status")
        assert response.status_code == 200
        data = response.json()
        assert data["connected"] is True
        assert data["linear_user_id"] == "lu1"


class TestOAuthDisconnect:
    def test_disconnect(self, client: TestClient, mock_ctx: MockContext) -> None:
        response = client.delete("/api/linear/oauth/disconnect")
        assert response.status_code == 200
        mock_ctx.user_linear_tokens_repo.delete.assert_called_once()


class TestAdminConfig:
    def test_get_config_unconfigured(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.linear_oauth_config_repo.get.return_value = None
        response = client.get("/api/linear/admin/config")
        assert response.status_code == 200
        data = response.json()
        assert data["configured"] is False

    def test_get_config_configured(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.linear_oauth_config_repo.get.return_value = {
            "client_id": "cid",
            "redirect_uri": "https://app/cb",
            "webhook_secret": "ws",
        }
        response = client.get("/api/linear/admin/config")
        assert response.status_code == 200
        data = response.json()
        assert data["configured"] is True
        assert data["client_id"] == "cid"
        assert data["webhook_secret_configured"] is True

    def test_save_config(self, client: TestClient, mock_ctx: MockContext) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(LINEAR_TOKEN_ENCRYPTION_KEY=key)

        with patch("neura.linear.crypto.get_settings", return_value=settings):
            response = client.put(
                "/api/linear/admin/config",
                json={
                    "client_id": "new-cid",
                    "client_secret": "new-secret",
                    "redirect_uri": "https://app/cb",
                },
            )
        assert response.status_code == 200
        data = response.json()
        assert data["client_id"] == "new-cid"
        mock_ctx.linear_oauth_config_repo.upsert.assert_called_once()


class TestFrontendOrigin:
    def _make_request(self, headers: dict[str, str]) -> Request:
        raw_headers = [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in headers.items()
        ]
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/linear/oauth/authorize",
            "query_string": b"",
            "headers": raw_headers,
        }
        return Request(scope)

    def test_uses_frontend_url_setting_for_custom_domain(self) -> None:
        from neura.server.api_linear import _get_frontend_origin

        request = self._make_request({"origin": "https://ignored.example.com"})
        settings = _make_settings(FRONTEND_URL="https://neura.abhirupghosh.com")

        with patch("neura.config.get_settings", return_value=settings):
            assert _get_frontend_origin(request) == "https://neura.abhirupghosh.com"

    def test_allows_railway_origin_when_frontend_url_missing(self) -> None:
        from neura.server.api_linear import _get_frontend_origin

        request = self._make_request({"origin": "https://preview.up.railway.app"})
        settings = _make_settings(FRONTEND_URL="")

        with patch("neura.config.get_settings", return_value=settings):
            assert _get_frontend_origin(request) == "https://preview.up.railway.app"

    def test_prefers_explicit_return_to_over_frontend_url(self) -> None:
        from neura.server.api_linear import _get_frontend_origin

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/linear/oauth/authorize",
            "query_string": (
                b"return_to=https%3A%2F%2Fneura-frontend-pr-41.up.railway.app"
            ),
            "headers": [],
        }
        request = Request(scope)
        settings = _make_settings(FRONTEND_URL="https://neura.abhirupghosh.com")

        with patch("neura.config.get_settings", return_value=settings):
            assert (
                _get_frontend_origin(request)
                == "https://neura-frontend-pr-41.up.railway.app"
            )

    def test_rejects_non_http_return_to_scheme(self) -> None:
        from neura.server.api_linear import _get_frontend_origin

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/linear/oauth/authorize",
            "query_string": (
                b"return_to=javascript%3A%2F%2Fneura-frontend-pr-41.up.railway.app"
            ),
            "headers": [],
        }
        request = Request(scope)
        settings = _make_settings(FRONTEND_URL="https://neura.abhirupghosh.com")

        with patch("neura.config.get_settings", return_value=settings):
            assert _get_frontend_origin(request) == "https://neura.abhirupghosh.com"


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
        mock_linear_client.get_labels.return_value = [
            {"id": "l1", "name": "Bug", "color": "#f00"}
        ]

        with patch("neura.server.api_linear._get_linear_client", return_value=mock_linear_client):
            response = client.get("/api/linear/labels/t1")

        assert response.status_code == 200
        data = response.json()
        assert data == [{"id": "l1", "name": "Bug", "color": "#f00"}]


class TestProjectsAPI:
    def test_list_projects(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.project_repo.list_all.return_value = [
            {
                "project_id": "p1",
                "project_slug": "my-project",
                "linear_project_id": "",
                "linear_team_id": "",
                "notion_root_page_id": "",
                "workspace_root": "",
                "branch_name": "",
                "created_at": None,
                "updated_at": None,
            }
        ]
        response = client.get("/api/projects/")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["project_slug"] == "my-project"

    def test_create_project(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.project_repo.create.return_value = {
            "project_id": "p1",
            "project_slug": "new-project",
            "linear_project_id": "",
            "linear_team_id": "",
        }
        response = client.post(
            "/api/projects/",
            json={"project_slug": "new-project"},
        )
        assert response.status_code == 201
        data = response.json()
        assert data["project_slug"] == "new-project"

    def test_create_project_rejects_duplicate_slug(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get_by_slug.return_value = {
            "project_id": "p1",
            "project_slug": "existing-project",
        }

        response = client.post(
            "/api/projects/",
            json={"project_slug": "existing-project"},
        )

        assert response.status_code == 409

    def test_create_project_with_existing_linear_binding(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_linear_client = AsyncMock()
        mock_linear_client.get_project.return_value = {
            "id": "lp1",
            "name": "Alpha",
            "teams": {"nodes": [{"id": "t1", "name": "Engineering"}]},
        }
        mock_ctx.project_repo.create.return_value = {
            "project_id": "p1",
            "project_slug": "bound-project",
            "linear_project_id": "lp1",
            "linear_team_id": "t1",
            "notion_root_page_id": "",
            "workspace_root": "",
            "branch_name": "",
            "created_at": None,
            "updated_at": None,
        }

        with patch("neura.server.api_projects._get_linear_client", return_value=mock_linear_client):
            response = client.post(
                "/api/projects/",
                json={
                    "project_slug": "bound-project",
                    "linear_binding_mode": "attach",
                    "linear_project_id": "lp1",
                    "linear_team_id": "t1",
                },
            )

        assert response.status_code == 201
        data = response.json()
        assert data["linear_project_id"] == "lp1"

    def test_get_project_not_found(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.project_repo.get.return_value = None
        response = client.get("/api/projects/nonexistent")
        assert response.status_code == 404

    def test_update_project(self, client: TestClient, mock_ctx: MockContext) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "project_slug": "proj",
            "linear_project_id": "",
            "linear_team_id": "",
            "notion_root_page_id": "",
            "workspace_root": "",
            "branch_name": "",
            "created_at": None,
            "updated_at": None,
        }
        mock_ctx.project_repo.update.return_value = {
            "project_id": "p1",
            "project_slug": "proj",
            "linear_project_id": "lp1",
            "linear_team_id": "t1",
            "notion_root_page_id": "",
            "workspace_root": "",
            "branch_name": "",
            "created_at": None,
            "updated_at": None,
        }
        response = client.patch(
            "/api/projects/p1",
            json={"linear_team_id": "t1", "linear_project_id": "lp1"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["linear_team_id"] == "t1"

    def test_update_project_rejects_rebinding(
        self,
        client: TestClient,
        mock_ctx: MockContext,
    ) -> None:
        mock_ctx.project_repo.get.return_value = {
            "project_id": "p1",
            "project_slug": "proj",
            "linear_project_id": "lp1",
            "linear_team_id": "t1",
            "notion_root_page_id": "",
            "workspace_root": "",
            "branch_name": "",
            "created_at": None,
            "updated_at": None,
        }

        response = client.patch(
            "/api/projects/p1",
            json={"linear_project_id": "lp2"},
        )

        assert response.status_code == 400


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
