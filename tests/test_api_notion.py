"""Tests for the Notion integration API (api_notion.py).

Covers the picker (proxied Notion search), per-binding sync status, and the
manual resync trigger. Notion HTTP calls are mocked with respx; project
repos are AsyncMock. Token redaction is asserted explicitly.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

NOTION_BASE = "https://api.notion.com/v1"


@dataclass
class MockUser:
    id: str = "test-user-1"
    role: str = "admin"


@dataclass
class MockContext:
    project_integration_repo: Any = None
    ingest_event_repo: Any = None


def _notion_row(**overrides: Any) -> dict:
    config = {
        "type": "notion",
        "workspace_id": "ws-123",
        "workspace_name": "Neura",
        "notion_token": "secret-token-XYZ",
        "page_ids": [],
    }
    config.update(overrides.pop("config_overrides", {}))
    defaults: dict[str, Any] = {
        "id": "int-notion-1",
        "project_id": "p-1",
        "integration_type": "notion",
        "config": json.dumps(config),
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-01T00:00:00",
    }
    defaults.update(overrides)
    return defaults


@pytest.fixture()
def mock_ctx() -> MockContext:
    ctx = MockContext(
        project_integration_repo=AsyncMock(),
        ingest_event_repo=AsyncMock(),
    )
    ctx.project_integration_repo.get_by_id.return_value = _notion_row()
    ctx.ingest_event_repo.notion_workspace_sync_status.return_value = {
        "workspace_id": "ws-123",
        "total_events": 12,
        "processed_events": 9,
        "pending_events": 2,
        "failed_events": 1,
        "last_enqueued_at": "2026-06-14T10:00:00",
        "last_processed_at": "2026-06-14T10:05:00",
    }
    return ctx


@pytest.fixture()
def app(mock_ctx: MockContext) -> FastAPI:
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_notion import notion_router

    application = FastAPI()
    application.dependency_overrides[api_auth_dependency] = lambda: "test-api-token"
    application.include_router(notion_router)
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
# Picker / search
# ---------------------------------------------------------------------------


@respx.mock
def test_search_proxies_notion_and_redacts_token(client: TestClient) -> None:
    respx.post(f"{NOTION_BASE}/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "object": "page",
                        "id": "page-1",
                        "url": "https://notion.so/page-1",
                        "last_edited_time": "2026-06-01T00:00:00.000Z",
                        "properties": {
                            "Name": {
                                "type": "title",
                                "title": [{"plain_text": "Roadmap"}],
                            }
                        },
                    },
                    {
                        "object": "database",
                        "id": "db-1",
                        "url": "https://notion.so/db-1",
                        "title": [{"plain_text": "Tasks DB"}],
                    },
                ]
            },
        )
    )

    resp = client.get("/api/projects/p-1/notion/int-notion-1/search?q=road")
    assert resp.status_code == 200
    body = resp.json()
    assert body["integration_id"] == "int-notion-1"
    assert body["workspace_id"] == "ws-123"
    titles = {item["title"] for item in body["results"]}
    assert titles == {"Roadmap", "Tasks DB"}
    # Token must never leak into the response anywhere.
    assert "secret-token-XYZ" not in resp.text
    # Authorization header carried the token to Notion.
    sent = respx.calls.last.request
    assert sent.headers["authorization"] == "Bearer secret-token-XYZ"


@respx.mock
def test_search_flags_selected_pages(client: TestClient, mock_ctx: MockContext) -> None:
    mock_ctx.project_integration_repo.get_by_id.return_value = _notion_row(
        config_overrides={"page_ids": ["page-1"]}
    )
    respx.post(f"{NOTION_BASE}/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"object": "page", "id": "page-1", "title": [{"plain_text": "A"}]},
                    {"object": "page", "id": "page-2", "title": [{"plain_text": "B"}]},
                ]
            },
        )
    )
    resp = client.get("/api/projects/p-1/notion/int-notion-1/search")
    assert resp.status_code == 200
    by_id = {i["id"]: i["selected"] for i in resp.json()["results"]}
    assert by_id == {"page-1": True, "page-2": False}


@respx.mock
def test_search_upstream_failure_returns_502(client: TestClient) -> None:
    respx.post(f"{NOTION_BASE}/search").mock(
        return_value=httpx.Response(401, json={"message": "unauthorized"})
    )
    resp = client.get("/api/projects/p-1/notion/int-notion-1/search")
    assert resp.status_code == 502


def test_search_404_when_not_notion(client: TestClient, mock_ctx: MockContext) -> None:
    mock_ctx.project_integration_repo.get_by_id.return_value = {
        "id": "int-notion-1",
        "project_id": "p-1",
        "integration_type": "github",
        "config": "{}",
    }
    resp = client.get("/api/projects/p-1/notion/int-notion-1/search")
    assert resp.status_code == 404


def test_search_404_when_wrong_project(client: TestClient, mock_ctx: MockContext) -> None:
    mock_ctx.project_integration_repo.get_by_id.return_value = _notion_row(project_id="other")
    resp = client.get("/api/projects/p-1/notion/int-notion-1/search")
    assert resp.status_code == 404


@respx.mock
def test_search_uses_encrypted_token_when_present(
    client: TestClient,
    mock_ctx: MockContext,
) -> None:
    mock_ctx.project_integration_repo.get_by_id.return_value = _notion_row(
        notion_token_encrypted="ciphertext",
        config_overrides={"notion_token": ""},
    )
    respx.post(f"{NOTION_BASE}/search").mock(return_value=httpx.Response(200, json={"results": []}))

    with patch("neura.server.api_notion.decrypt_notion_token", return_value="decrypted-token"):
        resp = client.get("/api/projects/p-1/notion/int-notion-1/search")

    assert resp.status_code == 200
    sent = respx.calls.last.request
    assert sent.headers["authorization"] == "Bearer decrypted-token"


def test_search_503_when_token_missing(client: TestClient, mock_ctx: MockContext) -> None:
    mock_ctx.project_integration_repo.get_by_id.return_value = _notion_row(
        config_overrides={"notion_token": ""},
    )
    resp = client.get("/api/projects/p-1/notion/int-notion-1/search")
    assert resp.status_code == 503


# ---------------------------------------------------------------------------
# Sync status
# ---------------------------------------------------------------------------


def test_sync_status_returns_counts(client: TestClient) -> None:
    resp = client.get("/api/projects/p-1/notion/int-notion-1/sync-status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_events"] == 12
    assert body["processed_events"] == 9
    assert body["pending_events"] == 2
    assert body["failed_events"] == 1
    assert body["last_processed_at"] == "2026-06-14T10:05:00"
    assert body["workspace_name"] == "Neura"
    assert "secret-token-XYZ" not in resp.text


def test_sync_status_includes_selected_page_ids(client: TestClient, mock_ctx: MockContext) -> None:
    mock_ctx.project_integration_repo.get_by_id.return_value = _notion_row(
        config_overrides={"page_ids": ["page-1", "page-2"]}
    )
    resp = client.get("/api/projects/p-1/notion/int-notion-1/sync-status")
    assert resp.status_code == 200
    assert resp.json()["selected_page_ids"] == ["page-1", "page-2"]


# ---------------------------------------------------------------------------
# Resync
# ---------------------------------------------------------------------------


def test_resync_scope_all_when_no_pages(client: TestClient) -> None:
    resp = client.post("/api/projects/p-1/notion/int-notion-1/resync")
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "scheduled"
    assert body["scope"] == "all"
    assert body["page_count"] == 0


def test_resync_scope_selected_when_pages_set(client: TestClient, mock_ctx: MockContext) -> None:
    mock_ctx.project_integration_repo.get_by_id.return_value = _notion_row(
        config_overrides={"page_ids": ["page-1", "page-2"]}
    )
    resp = client.post("/api/projects/p-1/notion/int-notion-1/resync")
    assert resp.status_code == 202
    body = resp.json()
    assert body["scope"] == "selected"
    assert body["page_count"] == 2
