"""Tests for project CRUD API endpoints (api_projects.py)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import Settings

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_settings_cache():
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
    project_repo: Any = None
    project_integration_repo: Any = None
    task_repo: Any = None


def _make_transaction_cm():
    """Return an async context manager that yields (mock_conn, mock_cursor)."""
    mock_cursor = AsyncMock()
    mock_conn = AsyncMock()

    class _FakeTransactionCM:
        async def __aenter__(self):
            return (mock_conn, mock_cursor)

        async def __aexit__(self, *args):
            return False

    return _FakeTransactionCM(), mock_conn, mock_cursor


@pytest.fixture()
def mock_ctx() -> MockContext:
    ctx = MockContext(
        db_pool=AsyncMock(),
        project_repo=AsyncMock(),
        project_integration_repo=AsyncMock(),
        task_repo=AsyncMock(),
    )
    ctx.project_repo.get_by_slug.return_value = None
    ctx.project_repo.list_all.return_value = []
    ctx.project_integration_repo.get_by_project_ids.return_value = []
    ctx.project_integration_repo.get_by_project.return_value = []
    ctx.project_integration_repo.get_by_type.return_value = None
    # Sensible defaults — individual tests override as needed.
    ctx.task_repo.list_by_project.return_value = ([], 0)
    ctx.task_repo.get.return_value = None

    # Wire up _transaction: must be a regular callable returning an async CM
    # (not an AsyncMock, which wraps return_value in a coroutine)
    tx_cm, _conn, _cur = _make_transaction_cm()
    ctx.project_repo._transaction = MagicMock(return_value=tx_cm)

    return ctx


@pytest.fixture()
def app(mock_ctx: MockContext) -> FastAPI:
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_projects import project_router

    _make_settings()

    application = FastAPI()
    application.dependency_overrides[api_auth_dependency] = lambda: "test-api-token"
    application.include_router(project_router)
    application.state.ctx = mock_ctx

    class InjectUserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = MockUser()
            return await call_next(request)

    application.add_middleware(InjectUserMiddleware)
    return application


@pytest.fixture()
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _project_row(**overrides: Any) -> dict:
    defaults: dict[str, Any] = {
        "project_id": "p-1",
        "project_slug": "my-project",
        "name": "My Project",
        "description": "",
        "linear_project_id": "lp-1",
        "linear_team_id": "lt-1",
        "workspace_root": "",
        "branch_name": "",
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-01T00:00:00",
    }
    defaults.update(overrides)
    return defaults


def _integration_row(**overrides: Any) -> dict:
    defaults: dict[str, Any] = {
        "id": "int-1",
        "project_id": "p-1",
        "integration_type": "linear",
        "config": json.dumps(
            {
                "type": "linear",
                "linear_project_id": "lp-1",
                "linear_team_id": "lt-1",
            }
        ),
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-01T00:00:00",
    }
    defaults.update(overrides)
    return defaults


def _github_integration_row(**overrides: Any) -> dict:
    defaults: dict[str, Any] = {
        "id": "int-2",
        "project_id": "p-1",
        "integration_type": "github",
        "config": json.dumps(
            {
                "type": "github",
                "repo_full_name": "owner/repo",
                "repo_id": 42,
                "default_branch": "main",
            }
        ),
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-01T00:00:00",
    }
    defaults.update(overrides)
    return defaults


def _notion_integration_row(**overrides: Any) -> dict:
    defaults: dict[str, Any] = {
        "id": "int-3",
        "project_id": "p-1",
        "integration_type": "notion",
        "config": json.dumps(
            {
                "type": "notion",
                "workspace_id": "ws-123",
                "workspace_name": "Neura",
                "notion_token": "secret",
            }
        ),
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-01T00:00:00",
    }
    defaults.update(overrides)
    return defaults


def _mock_linear_client_for_create(project_id: str = "lp-new") -> AsyncMock:
    """Return a mock LinearGraphQLClient that resolves a create binding."""
    mock_client = AsyncMock()
    mock_client.create_project.return_value = {
        "success": True,
        "project": {"id": project_id},
    }
    mock_client.close = AsyncMock()
    return mock_client


# ---------------------------------------------------------------------------
# POST /api/projects/ (create)
# ---------------------------------------------------------------------------


class TestCreateProject:
    def test_valid_creation_with_both_integrations(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        """Creating with linear + github returns 201."""
        mock_linear = _mock_linear_client_for_create("lp-new")
        mock_ctx.project_repo.get.return_value = _project_row(
            project_id="p-new", linear_project_id="lp-new"
        )
        mock_ctx.project_integration_repo.get_by_project.return_value = [
            _integration_row(project_id="p-new"),
            _github_integration_row(project_id="p-new"),
        ]

        with patch(
            "neura.server.api_projects._get_linear_client",
            return_value=mock_linear,
        ):
            response = client.post(
                "/api/projects/",
                json={
                    "project_slug": "new-proj",
                    "linear_binding_mode": "create",
                    "linear_team_id": "lt-1",
                    "github_repo_full_name": "owner/repo",
                    "github_repo_id": 42,
                },
            )

        assert response.status_code == 201
        data = response.json()
        assert data["project_slug"] == "my-project"  # from mock get()
        assert len(data["integrations"]) == 2

    def test_valid_creation_without_integrations(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        """Creating a project does not require Linear or GitHub integrations."""
        mock_ctx.project_repo.get.return_value = _project_row(
            project_id="p-new",
            linear_project_id="",
            linear_team_id="",
        )
        mock_ctx.project_integration_repo.get_by_project.return_value = []

        response = client.post(
            "/api/projects/",
            json={
                "project_slug": "proj",
            },
        )

        assert response.status_code == 201
        assert response.json()["integrations"] == []
        mock_ctx.project_repo.create_with_integrations.assert_awaited_once()
        assert mock_ctx.project_repo.create_with_integrations.call_args.kwargs["integrations"] == []

    def test_partial_github_fields_returns_422(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        """Partial GitHub integration data is rejected."""
        response = client.post(
            "/api/projects/",
            json={
                "project_slug": "proj",
                "github_repo_id": 42,
                # github_repo_full_name is missing
            },
        )
        assert response.status_code == 422

    def test_missing_linear_team_id_returns_400(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        """Missing linear_team_id returns 400 when Linear integration is requested."""
        response = client.post(
            "/api/projects/",
            json={
                "project_slug": "proj",
                "linear_binding_mode": "create",
                "linear_team_id": "",
                "github_repo_full_name": "owner/repo",
                "github_repo_id": 42,
            },
        )
        assert response.status_code == 400

    def test_duplicate_slug_returns_409(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Duplicate project_slug returns 409."""
        mock_ctx.project_repo.get_by_slug.return_value = _project_row()
        response = client.post(
            "/api/projects/",
            json={
                "project_slug": "my-project",
                "linear_team_id": "lt-1",
                "github_repo_full_name": "owner/repo",
                "github_repo_id": 42,
            },
        )
        assert response.status_code == 409

    def test_notion_workspace_encrypts_token_and_scrubs_config(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        """Notion project creation stores ciphertext outside config JSON."""
        mock_ctx.project_repo.get.return_value = _project_row(project_id="p-new")
        mock_ctx.project_integration_repo.get_by_project.return_value = [
            _notion_integration_row(
                project_id="p-new",
                config=json.dumps(
                    {
                        "type": "notion",
                        "workspace_id": "ws-123",
                        "workspace_name": "Neura",
                    }
                ),
                notion_token_encrypted="cipher",
            )
        ]

        with patch("neura.server.api_projects.encrypt_notion_token", return_value="cipher"):
            response = client.post(
                "/api/projects/",
                json={
                    "project_slug": "proj",
                    "notion_workspaces": [
                        {
                            "workspace_id": "ws-123",
                            "workspace_name": "Neura",
                            "notion_token": "secret",
                        }
                    ],
                },
            )

        assert response.status_code == 201
        _args, kwargs = mock_ctx.project_repo.create_with_integrations.call_args
        [notion] = [entry for entry in kwargs["integrations"] if entry[0] == "notion"]
        stored_config = json.loads(notion[1])
        assert stored_config == {
            "type": "notion",
            "workspace_id": "ws-123",
            "workspace_name": "Neura",
            "page_ids": [],
        }
        assert notion[3] == "cipher"
        assert "secret" not in response.text


# ---------------------------------------------------------------------------
# GET /api/projects/ (list)
# ---------------------------------------------------------------------------


class TestListProjects:
    def test_list_with_integrations(self, client: TestClient, mock_ctx: MockContext) -> None:
        """List returns projects with batch-loaded integrations."""
        mock_ctx.project_repo.list_all.return_value = [_project_row()]
        mock_ctx.project_integration_repo.get_by_project_ids.return_value = [
            _integration_row(),
            _github_integration_row(),
            _notion_integration_row(),
        ]
        response = client.get("/api/projects/")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert len(data[0]["integrations"]) == 3
        notion = data[0]["integrations"][2]["config"]
        assert notion["type"] == "notion"
        assert "notion_token" not in notion

    def test_list_empty(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Empty project list returns []."""
        mock_ctx.project_repo.list_all.return_value = []
        response = client.get("/api/projects/")
        assert response.status_code == 200
        assert response.json() == []


# ---------------------------------------------------------------------------
# GET /api/projects/{id} (detail)
# ---------------------------------------------------------------------------


class TestGetProject:
    def test_with_integrations(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Returns project with its integrations."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_project.return_value = [
            _integration_row(),
        ]
        response = client.get("/api/projects/p-1")
        assert response.status_code == 200
        data = response.json()
        assert data["project_id"] == "p-1"
        assert len(data["integrations"]) == 1

    def test_nullable_text_fields_are_normalized(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        """Nullable DB text fields do not break ProjectResponse serialization."""
        mock_ctx.project_repo.get.return_value = _project_row(
            description=None,
            workspace_root=None,
            branch_name=None,
        )

        response = client.get("/api/projects/p-1")

        assert response.status_code == 200
        data = response.json()
        assert data["description"] == ""
        assert data["workspace_root"] == ""
        assert data["branch_name"] == ""

    def test_not_found_returns_404(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Missing project returns 404."""
        mock_ctx.project_repo.get.return_value = None
        response = client.get("/api/projects/nonexistent")
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# GET /api/projects/{id}/integrations (list integrations)
# ---------------------------------------------------------------------------


class TestListIntegrations:
    def test_returns_list(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Returns integrations for a project."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_project.return_value = [
            _integration_row(),
            _github_integration_row(),
        ]
        response = client.get("/api/projects/p-1/integrations")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 2
        assert data[0]["integration_type"] == "linear"
        assert data[1]["integration_type"] == "github"

    def test_redacts_notion_token(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Notion integration responses never expose stored API tokens."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_project.return_value = [
            _notion_integration_row(),
        ]

        response = client.get("/api/projects/p-1/integrations")

        assert response.status_code == 200
        config = response.json()[0]["config"]
        assert config["type"] == "notion"
        assert config["workspace_id"] == "ws-123"
        assert "notion_token" not in config


# ---------------------------------------------------------------------------
# POST /api/projects/{id}/integrations (add integration)
# ---------------------------------------------------------------------------


class TestAddIntegration:
    def test_valid_returns_201(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Valid new integration returns 201."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_type.return_value = None
        mock_ctx.project_integration_repo.create.return_value = _github_integration_row()

        response = client.post(
            "/api/projects/p-1/integrations",
            json={
                "type": "github",
                "repo_full_name": "owner/repo",
                "repo_id": 42,
            },
        )
        assert response.status_code == 201
        data = response.json()
        assert data["integration_type"] == "github"

    def test_second_of_same_type_returns_201(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        """Multi-binding (ADR 0026): adding a 2nd linear binding now succeeds."""
        mock_ctx.project_repo.get.return_value = _project_row()
        # A linear binding already exists, but a second is allowed.
        mock_ctx.project_integration_repo.get_by_type.return_value = _integration_row()
        mock_ctx.project_integration_repo.create.return_value = _integration_row(id="int-2")

        response = client.post(
            "/api/projects/p-1/integrations",
            json={
                "type": "linear",
                "linear_project_id": "lp-2",
                "linear_team_id": "lt-2",
            },
        )
        assert response.status_code == 201
        assert response.json()["integration_type"] == "linear"

    def test_slack_binding_returns_201(self, client: TestClient, mock_ctx: MockContext) -> None:
        """A slack channel binding is accepted (new integration type)."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.create.return_value = {
            "id": "int-slack",
            "project_id": "p-1",
            "integration_type": "slack",
            "config": json.dumps({"type": "slack", "channel_id": "C123", "channel_name": "eng"}),
        }

        response = client.post(
            "/api/projects/p-1/integrations",
            json={"type": "slack", "channel_id": "C123", "channel_name": "eng", "label": "Eng"},
        )
        assert response.status_code == 201
        assert response.json()["integration_type"] == "slack"

    def test_notion_binding_encrypts_token_and_scrubs_config(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.create.return_value = _notion_integration_row(
            config=json.dumps(
                {
                    "type": "notion",
                    "workspace_id": "ws-123",
                    "workspace_name": "Neura",
                    "page_ids": [],
                }
            ),
            notion_token_encrypted="cipher",
        )

        with patch("neura.server.api_projects.encrypt_notion_token", return_value="cipher"):
            response = client.post(
                "/api/projects/p-1/integrations",
                json={
                    "type": "notion",
                    "workspace_id": "ws-123",
                    "workspace_name": "Neura",
                    "notion_token": "secret",
                },
            )

        assert response.status_code == 201
        _args, kwargs = mock_ctx.project_integration_repo.create.call_args
        stored_config = json.loads(kwargs["config"])
        assert "notion_token" not in stored_config
        assert kwargs["notion_token_encrypted"] == "cipher"
        assert "secret" not in response.text

    def test_project_not_found_returns_404(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Adding integration to nonexistent project returns 404."""
        mock_ctx.project_repo.get.return_value = None
        response = client.post(
            "/api/projects/p-missing/integrations",
            json={
                "type": "github",
                "repo_full_name": "owner/repo",
                "repo_id": 42,
            },
        )
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# PATCH /api/projects/{id}/integrations/{int_id} (update integration)
# ---------------------------------------------------------------------------


class TestUpdateIntegration:
    def test_valid_merge_returns_200(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Valid merge of mutable GitHub field returns 200."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_id.return_value = _github_integration_row()
        updated_config = json.dumps(
            {
                "type": "github",
                "repo_full_name": "owner/repo",
                "repo_id": 42,
                "default_branch": "develop",
            }
        )
        mock_ctx.project_integration_repo.update.return_value = _github_integration_row(
            config=updated_config
        )

        response = client.patch(
            "/api/projects/p-1/integrations/int-2",
            json={"default_branch": "develop"},
        )
        assert response.status_code == 200
        data = response.json()
        config = data["config"]
        assert config["default_branch"] == "develop"

    def test_immutable_field_returns_400(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Changing an immutable Linear field returns 400."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_id.return_value = _integration_row()

        response = client.patch(
            "/api/projects/p-1/integrations/int-1",
            json={"linear_team_id": "lt-999"},
        )
        assert response.status_code == 400

    def test_not_found_returns_404(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Patching a nonexistent integration returns 404."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_id.return_value = None

        response = client.patch(
            "/api/projects/p-1/integrations/missing",
            json={"default_branch": "develop"},
        )
        assert response.status_code == 404

    def test_wrong_project_returns_404(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Integration belonging to a different project returns 404."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_id.return_value = _github_integration_row(
            project_id="p-other"
        )

        response = client.patch(
            "/api/projects/p-1/integrations/int-2",
            json={"default_branch": "develop"},
        )
        assert response.status_code == 404

    def test_notion_page_update_migrates_legacy_plaintext_token(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_id.return_value = _notion_integration_row()
        mock_ctx.project_integration_repo.update.return_value = _notion_integration_row(
            config=json.dumps(
                {
                    "type": "notion",
                    "workspace_id": "ws-123",
                    "workspace_name": "Neura",
                    "page_ids": ["page-1"],
                }
            ),
            notion_token_encrypted="cipher",
        )

        with patch("neura.server.api_projects.encrypt_notion_token", return_value="cipher"):
            response = client.patch(
                "/api/projects/p-1/integrations/int-3",
                json={"page_ids": ["page-1"]},
            )

        assert response.status_code == 200
        _args, kwargs = mock_ctx.project_integration_repo.update.call_args
        stored_config = json.loads(kwargs["config"])
        assert stored_config["page_ids"] == ["page-1"]
        assert "notion_token" not in stored_config
        assert kwargs["notion_token_encrypted"] == "cipher"

    def test_notion_token_rotation_overwrites_ciphertext(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_id.return_value = _notion_integration_row(
            config=json.dumps(
                {
                    "type": "notion",
                    "workspace_id": "ws-123",
                    "workspace_name": "Neura",
                    "page_ids": [],
                }
            ),
            notion_token_encrypted="old-cipher",
        )
        mock_ctx.project_integration_repo.update.return_value = _notion_integration_row(
            config=json.dumps(
                {
                    "type": "notion",
                    "workspace_id": "ws-123",
                    "workspace_name": "Neura",
                    "page_ids": [],
                }
            ),
            notion_token_encrypted="new-cipher",
        )

        with patch("neura.server.api_projects.encrypt_notion_token", return_value="new-cipher"):
            response = client.patch(
                "/api/projects/p-1/integrations/int-3",
                json={"notion_token": "new-secret"},
            )

        assert response.status_code == 200
        _args, kwargs = mock_ctx.project_integration_repo.update.call_args
        stored_config = json.loads(kwargs["config"])
        assert "notion_token" not in stored_config
        assert kwargs["notion_token_encrypted"] == "new-cipher"


# ---------------------------------------------------------------------------
# DELETE /api/projects/{id}/integrations/{int_id} (delete integration)
# ---------------------------------------------------------------------------


class TestDeleteIntegration:
    def test_valid_delete_returns_204(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Deleting when other integrations of same type exist returns 204."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_id.return_value = _integration_row()
        # Two linear integrations exist, so deleting one is allowed
        mock_ctx.project_integration_repo.get_by_project.return_value = [
            _integration_row(id="int-1"),
            _integration_row(id="int-extra", integration_type="linear"),
        ]
        response = client.delete("/api/projects/p-1/integrations/int-1")
        assert response.status_code == 204
        mock_ctx.project_integration_repo.delete.assert_called_once_with("int-1")

    def test_last_linear_now_deletes(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Multi-binding (ADR 0026): deleting the last linear binding is allowed."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_id.return_value = _integration_row()
        # Only one linear integration — no longer guarded.
        mock_ctx.project_integration_repo.get_by_project.return_value = [
            _integration_row(id="int-1"),
            _github_integration_row(id="int-2"),
        ]
        response = client.delete("/api/projects/p-1/integrations/int-1")
        assert response.status_code == 204
        mock_ctx.project_integration_repo.delete.assert_called_once_with("int-1")

    def test_last_github_now_deletes(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Multi-binding (ADR 0026): deleting the last github binding is allowed."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_id.return_value = _github_integration_row()
        mock_ctx.project_integration_repo.get_by_project.return_value = [
            _integration_row(id="int-1"),
            _github_integration_row(id="int-2"),
        ]
        response = client.delete("/api/projects/p-1/integrations/int-2")
        assert response.status_code == 204
        mock_ctx.project_integration_repo.delete.assert_called_once_with("int-2")

    def test_not_found_returns_404(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Deleting a nonexistent integration returns 404."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.project_integration_repo.get_by_id.return_value = None
        response = client.delete("/api/projects/p-1/integrations/missing")
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# GET /api/projects/{id}/sessions (paginated sessions)
# ---------------------------------------------------------------------------


class TestListProjectSessions:
    def test_paginated(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Returns paginated session list."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.db_pool.execute.side_effect = [
            [{"total": 1}],
            [{"session_id": "s-1", "status": "completed", "created_at": "2026-01-01"}],
        ]
        response = client.get("/api/projects/p-1/sessions")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert data["page"] == 1
        assert len(data["items"]) == 1

    def test_summary_view_uses_projected_session_columns(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        """Summary view avoids SELECT * and returns the page's card fields."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.db_pool.execute.side_effect = [
            [{"total": 1}],
            [
                {
                    "session_id": "s-1",
                    "tool": "codex",
                    "name": "Triage",
                    "status": "completed",
                    "branch": "main",
                    "created_at": 1780380000,
                }
            ],
        ]
        response = client.get("/api/projects/p-1/sessions?view=summary&per_page=25")
        assert response.status_code == 200
        data = response.json()
        assert data["items"] == [
            {
                "session_id": "s-1",
                "tool": "codex",
                "name": "Triage",
                "status": "completed",
                "branch": "main",
                "created_at": 1780380000,
            }
        ]
        query = mock_ctx.db_pool.execute.call_args_list[1].args[0]
        assert "SELECT *" not in query
        assert "id AS session_id" in query
        assert "agent_name AS name" in query
        assert "branch_name AS branch" in query

    def test_cursor_pagination_uses_cursor_offset(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        """Cursor requests avoid page offsets in the frontend contract."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.db_pool.execute.side_effect = [
            [{"total": 4}],
            [
                {"session_id": "s-3", "status": "completed", "created_at": "2026-01-03"},
                {"session_id": "s-4", "status": "completed", "created_at": "2026-01-04"},
            ],
        ]

        response = client.get("/api/projects/p-1/sessions?cursor=2&per_page=2")

        assert response.status_code == 200
        data = response.json()
        assert data["page"] == 2
        assert data["cursor"] == "2"
        assert data["next_cursor"] is None
        query_args = mock_ctx.db_pool.execute.call_args_list[1].args[1]
        assert query_args[-2:] == (2, 2)

    def test_cursor_pagination_rejects_page_mix(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        mock_ctx.project_repo.get.return_value = _project_row()
        response = client.get("/api/projects/p-1/sessions?cursor=25&page=2")
        assert response.status_code == 400

    def test_cursor_pagination_rejects_invalid_cursor(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        mock_ctx.project_repo.get.return_value = _project_row()
        response = client.get("/api/projects/p-1/sessions?cursor=bogus")
        assert response.status_code == 400

    def test_summary_view_reduces_serialized_session_bytes(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.db_pool.execute.side_effect = [
            [{"total": 1}],
            [
                {
                    "id": "s-1",
                    "project_id": "p-1",
                    "session_id": "s-1",
                    "tool": "codex",
                    "agent_name": "Triage",
                    "status": "completed",
                    "branch_name": "main",
                    "raw_transcript": "x" * 5000,
                    "created_at": "2026-01-01T00:00:00Z",
                }
            ],
            [{"total": 1}],
            [
                {
                    "session_id": "s-1",
                    "tool": "codex",
                    "name": "Triage",
                    "status": "completed",
                    "branch": "main",
                    "created_at": 1780380000,
                }
            ],
        ]

        full = client.get("/api/projects/p-1/sessions?per_page=25")
        summary = client.get("/api/projects/p-1/sessions?view=summary&per_page=25")

        assert full.status_code == 200
        assert summary.status_code == 200
        assert len(summary.content) < len(full.content)

    def test_empty_returns_empty_items(self, client: TestClient, mock_ctx: MockContext) -> None:
        """No sessions returns empty items list."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.db_pool.execute.side_effect = [
            [{"total": 0}],
            [],
        ]
        response = client.get("/api/projects/p-1/sessions")
        assert response.status_code == 200
        data = response.json()
        assert data["items"] == []
        assert data["total"] == 0

    def test_project_not_found_returns_404(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Sessions for a missing project returns 404."""
        mock_ctx.project_repo.get.return_value = None
        response = client.get("/api/projects/nonexistent/sessions")
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# GET /api/projects/{id}/tasks (paginated tasks)
# ---------------------------------------------------------------------------


class TestListProjectTasks:
    def test_paginated(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Returns paginated task list via the project-scoped task repo."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.task_repo.list_by_project.return_value = (
            [
                {
                    "id": "t-1",
                    "project_id": "p-1",
                    "title": "Task one",
                    "status": "pending",
                    "labels_json": "[]",
                },
                {
                    "id": "t-2",
                    "project_id": "p-1",
                    "title": "Task two",
                    "status": "completed",
                    "labels_json": "[]",
                },
            ],
            2,
        )
        response = client.get("/api/projects/p-1/tasks")
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 2
        assert len(data["items"]) == 2
        # The route should pass include_canceled=False by default.
        kwargs = mock_ctx.task_repo.list_by_project.call_args.kwargs
        assert kwargs["include_canceled"] is False

    def test_summary_view_uses_task_summary_projection(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        """Summary view returns card fields without expanding full TaskResponse."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.task_repo.list_summaries_by_project.return_value = (
            [
                {
                    "id": "t-1",
                    "title": "Task one",
                    "description": "Short card text",
                    "status": "pending",
                    "assignee": "Ada",
                    "updated_at": "2026-06-02T08:00:00Z",
                }
            ],
            1,
        )
        response = client.get("/api/projects/p-1/tasks?view=summary&status=pending")
        assert response.status_code == 200
        data = response.json()
        assert data == {
            "items": [
                {
                    "id": "t-1",
                    "title": "Task one",
                    "description": "Short card text",
                    "status": "pending",
                    "assignee": "Ada",
                    "updated_at": "2026-06-02T08:00:00Z",
                }
            ],
            "total": 1,
            "page": 1,
            "per_page": 50,
            "cursor": None,
            "next_cursor": None,
        }
        mock_ctx.task_repo.list_by_project.assert_not_awaited()
        kwargs = mock_ctx.task_repo.list_summaries_by_project.call_args.kwargs
        assert kwargs["status"] == "pending"
        assert kwargs["include_canceled"] is False

    def test_task_cursor_pagination_uses_cursor_offset(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        """Cursor requests keep task pages aligned with session pagination."""
        mock_ctx.project_repo.get.return_value = _project_row()
        mock_ctx.task_repo.list_summaries_by_project.return_value = (
            [
                {
                    "id": "t-4",
                    "title": "Task four",
                    "description": None,
                    "status": "pending",
                    "assignee": None,
                    "updated_at": None,
                },
                {
                    "id": "t-5",
                    "title": "Task five",
                    "description": None,
                    "status": "pending",
                    "assignee": None,
                    "updated_at": None,
                },
            ],
            6,
        )

        response = client.get(
            "/api/projects/p-1/tasks?view=summary&status=pending&cursor=3&per_page=2"
        )

        assert response.status_code == 200
        data = response.json()
        assert data["page"] == 2
        assert data["cursor"] == "3"
        assert data["next_cursor"] == "5"
        kwargs = mock_ctx.task_repo.list_summaries_by_project.call_args.kwargs
        assert kwargs["page"] == 2
        assert kwargs["per_page"] == 2
        assert kwargs["offset"] == 3

    def test_task_cursor_pagination_rejects_page_mix(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        mock_ctx.project_repo.get.return_value = _project_row()
        response = client.get("/api/projects/p-1/tasks?cursor=25&page=2")
        assert response.status_code == 400

    def test_task_cursor_pagination_rejects_invalid_cursor(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        mock_ctx.project_repo.get.return_value = _project_row()
        response = client.get("/api/projects/p-1/tasks?cursor=bogus")
        assert response.status_code == 400

    def test_summary_view_reduces_serialized_task_bytes(
        self, client: TestClient, mock_ctx: MockContext
    ) -> None:
        mock_ctx.project_repo.get.return_value = _project_row()
        full_row = {
            "id": "t-1",
            "project_id": "p-1",
            "title": "Task one",
            "description": "Short card text",
            "status": "pending",
            "status_detail": "Detailed task status",
            "assignee": "Ada",
            "assignee_email": "ada@example.com",
            "assignee_linear_user_id": "lin-ada",
            "priority": 1,
            "labels_json": json.dumps(["payload", "efficiency", "backend"]),
            "linear_issue_id": "li-1",
            "linear_issue_identifier": "ENG-1",
            "linear_url": "https://linear.app/platform/issue/ENG-1",
            "linear_workflow_state_id": "state-1",
            "linear_workflow_state_type": "unstarted",
            "sync_status": "synced",
            "sync_error_message": None,
            "linear_synced_at": "2026-06-02T08:00:00Z",
            "created_at": "2026-06-01T08:00:00Z",
            "updated_at": "2026-06-02T08:00:00Z",
            "source": "linear",
            "source_id": "li-1",
            "repo_owner": "abhirupghosh",
            "repo_name": "neura",
        }
        summary_row = {
            "id": "t-1",
            "title": "Task one",
            "description": "Short card text",
            "status": "pending",
            "assignee": "Ada",
            "updated_at": "2026-06-02T08:00:00Z",
        }
        mock_ctx.task_repo.list_by_project.return_value = ([full_row], 1)
        mock_ctx.task_repo.list_summaries_by_project.return_value = ([summary_row], 1)

        full = client.get("/api/projects/p-1/tasks?status=pending")
        summary = client.get("/api/projects/p-1/tasks?view=summary&status=pending")

        assert full.status_code == 200
        assert summary.status_code == 200
        assert len(summary.content) < len(full.content)

    def test_project_not_found_returns_404(self, client: TestClient, mock_ctx: MockContext) -> None:
        """Tasks for a missing project returns 404."""
        mock_ctx.project_repo.get.return_value = None
        response = client.get("/api/projects/nonexistent/tasks")
        assert response.status_code == 404


class TestProjectsLinearClientAuth:
    async def test_client_sends_api_key_without_bearer_prefix(self) -> None:
        """Linear binding during project creation must send the personal API key
        raw — ``Bearer <api_key>`` is rejected with INPUT_ERROR (regression guard
        for the create-project 500 introduced in #225).
        """
        from neura.server.api_projects import _get_linear_client

        with patch(
            "neura.config.get_settings",
            return_value=_make_settings(LINEAR_API_KEY="lin_api_test"),
        ):
            linear_client = await _get_linear_client(request=None)  # request unused
        try:
            assert linear_client._client.headers["Authorization"] == "lin_api_test"
        finally:
            await linear_client.close()
