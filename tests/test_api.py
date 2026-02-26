"""Tests for the REST API endpoints (NEURA-308)."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.server.api import (
    _actions,
    _mcp_servers,
    _memory,
    _repo_configs,
    _sessions,
    _tasks,
)
from neura.server.api import router as api_router
from neura.server.api_auth import get_rate_limiter


@pytest.fixture(autouse=True)
def _clear_stores() -> None:
    """Clear all in-memory stores before each test."""
    _tasks.clear()
    _sessions.clear()
    _actions.clear()
    _memory.clear()
    _repo_configs.clear()
    _mcp_servers.clear()
    get_rate_limiter().reset()


@pytest.fixture
def _auth_disabled() -> None:
    """Disable API auth for tests that do not exercise auth."""


@pytest.fixture
def app() -> FastAPI:
    """Create a test FastAPI app with the API router."""
    test_app = FastAPI()
    test_app.include_router(api_router)
    return test_app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    """Create an authenticated test client."""
    return TestClient(app)


AUTH_HEADER = {"Authorization": "Bearer test-api-token"}


@pytest.fixture(autouse=True)
def _mock_auth() -> None:
    """Mock auth to always succeed for API tests."""
    with patch("neura.server.api_auth._get_api_auth_token", return_value="test-api-token"):
        yield


# ---------------------------------------------------------------------------
# Task endpoints
# ---------------------------------------------------------------------------


class TestTaskEndpoints:
    def test_create_task(self, client: TestClient) -> None:
        """POST /api/tasks creates a task and returns its ID."""
        resp = client.post(
            "/api/tasks",
            json={"title": "Fix bug", "description": "Fix the auth bug"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["status"] == "created"
        assert "id" in data

    def test_list_tasks_empty(self, client: TestClient) -> None:
        """GET /api/tasks returns empty list when no tasks exist."""
        resp = client.get("/api/tasks", headers=AUTH_HEADER)
        assert resp.status_code == 200
        data = resp.json()
        assert data["tasks"] == []
        assert data["count"] == 0

    def test_list_tasks_after_create(self, client: TestClient) -> None:
        """GET /api/tasks returns created tasks."""
        client.post("/api/tasks", json={"title": "Task 1"}, headers=AUTH_HEADER)
        client.post("/api/tasks", json={"title": "Task 2"}, headers=AUTH_HEADER)
        resp = client.get("/api/tasks", headers=AUTH_HEADER)
        data = resp.json()
        assert data["count"] == 2
        assert len(data["tasks"]) == 2

    def test_list_tasks_with_status_filter(self, client: TestClient) -> None:
        """GET /api/tasks?status=pending filters by status."""
        client.post("/api/tasks", json={"title": "Pending task"}, headers=AUTH_HEADER)
        resp = client.get("/api/tasks", params={"status": "pending"}, headers=AUTH_HEADER)
        data = resp.json()
        assert data["count"] == 1

        resp = client.get("/api/tasks", params={"status": "completed"}, headers=AUTH_HEADER)
        data = resp.json()
        assert data["count"] == 0

    def test_create_task_with_assigned_to(self, client: TestClient) -> None:
        """POST /api/tasks accepts an assigned_to field."""
        resp = client.post(
            "/api/tasks",
            json={"title": "Review PR", "assigned_to": "agent-1"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 201
        # Verify it shows up in the list
        resp = client.get("/api/tasks", headers=AUTH_HEADER)
        tasks = resp.json()["tasks"]
        assert tasks[0]["assigned_to"] == "agent-1"


# ---------------------------------------------------------------------------
# Session endpoints
# ---------------------------------------------------------------------------


class TestSessionEndpoints:
    def test_list_sessions_empty(self, client: TestClient) -> None:
        """GET /api/sessions returns empty list initially."""
        resp = client.get("/api/sessions", headers=AUTH_HEADER)
        assert resp.status_code == 200
        data = resp.json()
        assert data["sessions"] == []
        assert data["count"] == 0

    def test_list_session_actions_empty(self, client: TestClient) -> None:
        """GET /api/sessions/{id}/actions returns empty for unknown session."""
        resp = client.get("/api/sessions/unknown-sess/actions", headers=AUTH_HEADER)
        assert resp.status_code == 200
        assert resp.json() == []


# ---------------------------------------------------------------------------
# Tool endpoints
# ---------------------------------------------------------------------------


class TestToolEndpoints:
    def test_list_tools_empty(self, client: TestClient) -> None:
        """GET /api/tools returns list from tool registry."""
        resp = client.get("/api/tools", headers=AUTH_HEADER)
        assert resp.status_code == 200
        data = resp.json()
        assert "tools" in data
        assert "count" in data

    def test_list_tools_with_category_filter(self, client: TestClient) -> None:
        """GET /api/tools?category=x filters by category."""
        resp = client.get("/api/tools", params={"category": "nonexistent"}, headers=AUTH_HEADER)
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] == 0


# ---------------------------------------------------------------------------
# Skill endpoints
# ---------------------------------------------------------------------------


class TestSkillEndpoints:
    def test_list_skills_empty(self, client: TestClient) -> None:
        """GET /api/skills returns empty list initially."""
        resp = client.get("/api/skills", headers=AUTH_HEADER)
        assert resp.status_code == 200
        data = resp.json()
        assert data["skills"] == []
        assert data["count"] == 0


# ---------------------------------------------------------------------------
# Memory endpoints
# ---------------------------------------------------------------------------


class TestMemoryEndpoints:
    def test_read_memory_empty(self, client: TestClient) -> None:
        """GET /api/memory returns empty when no entries exist."""
        resp = client.get("/api/memory", headers=AUTH_HEADER)
        assert resp.status_code == 200
        data = resp.json()
        assert data["entries"] == []
        assert data["count"] == 0

    def test_write_and_read_memory(self, client: TestClient) -> None:
        """POST /api/memory writes an entry that can be read back."""
        resp = client.post(
            "/api/memory",
            json={"key": "project-context", "value": "This is the project context"},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["key"] == "project-context"
        assert data["value"] == "This is the project context"

        # Read it back
        resp = client.get(
            "/api/memory", params={"key": "project-context"}, headers=AUTH_HEADER
        )
        data = resp.json()
        assert data["count"] == 1
        assert data["entries"][0]["key"] == "project-context"

    def test_write_memory_custom_namespace(self, client: TestClient) -> None:
        """POST /api/memory supports custom namespaces."""
        client.post(
            "/api/memory",
            json={"key": "k1", "value": "v1", "namespace": "custom-ns"},
            headers=AUTH_HEADER,
        )
        # Default namespace should be empty
        resp = client.get("/api/memory", headers=AUTH_HEADER)
        assert resp.json()["count"] == 0

        # Custom namespace should have the entry
        resp = client.get("/api/memory", params={"namespace": "custom-ns"}, headers=AUTH_HEADER)
        assert resp.json()["count"] == 1

    def test_read_memory_key_not_found(self, client: TestClient) -> None:
        """GET /api/memory?key=missing returns empty entries."""
        resp = client.get("/api/memory", params={"key": "missing"}, headers=AUTH_HEADER)
        data = resp.json()
        assert data["count"] == 0
        assert data["entries"] == []


# ---------------------------------------------------------------------------
# Repo config endpoints
# ---------------------------------------------------------------------------


class TestRepoConfigEndpoints:
    def test_get_repo_config_default(self, client: TestClient) -> None:
        """GET /api/repos/{owner}/{name} returns default config."""
        resp = client.get("/api/repos/abhirupghosh/platform", headers=AUTH_HEADER)
        assert resp.status_code == 200
        data = resp.json()
        assert data["owner"] == "abhirupghosh"
        assert data["name"] == "platform"
        assert data["default_branch"] == "main"

    def test_update_repo_config(self, client: TestClient) -> None:
        """PUT /api/repos/{owner}/{name} updates configuration."""
        resp = client.put(
            "/api/repos/abhirupghosh/platform",
            json={"default_branch": "develop", "agent_config": {"model": "claude-3"}},
            headers=AUTH_HEADER,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["default_branch"] == "develop"
        assert data["agent_config"]["model"] == "claude-3"

        # Verify persisted
        resp = client.get("/api/repos/abhirupghosh/platform", headers=AUTH_HEADER)
        data = resp.json()
        assert data["default_branch"] == "develop"

    def test_update_repo_config_partial(self, client: TestClient) -> None:
        """PUT /api/repos/{owner}/{name} with partial data preserves other fields."""
        client.put(
            "/api/repos/test/repo",
            json={"default_branch": "staging"},
            headers=AUTH_HEADER,
        )
        client.put(
            "/api/repos/test/repo",
            json={"agent_config": {"key": "value"}},
            headers=AUTH_HEADER,
        )
        resp = client.get("/api/repos/test/repo", headers=AUTH_HEADER)
        data = resp.json()
        assert data["default_branch"] == "staging"
        assert data["agent_config"]["key"] == "value"


# ---------------------------------------------------------------------------
# MCP servers endpoint
# ---------------------------------------------------------------------------


class TestMCPServerEndpoints:
    def test_list_mcp_servers_empty(self, client: TestClient) -> None:
        """GET /api/mcp/servers returns empty list initially."""
        resp = client.get("/api/mcp/servers", headers=AUTH_HEADER)
        assert resp.status_code == 200
        data = resp.json()
        assert data["servers"] == []
        assert data["count"] == 0


# ---------------------------------------------------------------------------
# Auth integration tests
# ---------------------------------------------------------------------------


class TestAPIAuth:
    def test_missing_auth_header_rejected(self, client: TestClient) -> None:
        """Requests without Authorization header are rejected."""
        resp = client.get("/api/tasks")
        assert resp.status_code in (401, 403)

    def test_invalid_token_rejected(self, client: TestClient) -> None:
        """Requests with wrong bearer token return 401."""
        resp = client.get(
            "/api/tasks", headers={"Authorization": "Bearer wrong-token"}
        )
        assert resp.status_code == 401

    def test_valid_token_accepted(self, client: TestClient) -> None:
        """Requests with correct bearer token succeed."""
        resp = client.get("/api/tasks", headers=AUTH_HEADER)
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Rate limiting integration tests
# ---------------------------------------------------------------------------


class TestRateLimiting:
    def test_rate_limit_enforced(self, client: TestClient) -> None:
        """After exceeding the limit, further requests are rejected."""
        limiter = get_rate_limiter()
        # Set a very low limit for the test
        original_max = limiter.max_requests
        limiter.max_requests = 3
        try:
            for _ in range(3):
                resp = client.get("/api/tasks", headers=AUTH_HEADER)
                assert resp.status_code == 200

            resp = client.get("/api/tasks", headers=AUTH_HEADER)
            assert resp.status_code == 429
        finally:
            limiter.max_requests = original_max
