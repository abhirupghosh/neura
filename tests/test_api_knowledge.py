"""Tests for the Neura knowledge status API."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.config import get_settings
from neura.server.api_auth import get_rate_limiter
from neura.server.api_knowledge import knowledge_router

AUTH_HEADER = {"Authorization": "Bearer test-api-token"}


@pytest.fixture(autouse=True)
def _mock_auth(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    get_settings.cache_clear()
    get_rate_limiter().reset()
    with patch("neura.server.api_auth._get_api_auth_token", return_value="test-api-token"):
        yield
    get_settings.cache_clear()


def _client(ctx: object | None = None) -> TestClient:
    app = FastAPI()
    if ctx is not None:
        app.state.ctx = ctx
    app.include_router(knowledge_router)
    return TestClient(app)


def test_knowledge_status_disabled_by_default() -> None:
    response = _client().get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json()["detail"] == "Knowledge status is disabled"


def test_knowledge_status_returns_neura_native_inventory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "updated_at": "2026-06-15T06:02:07Z",
                "jobs": [
                    {
                        "id": "hermes-job-1",
                        "name": "hermes-gbrain-daily-sync",
                        "display_key": "hermes-gbrain-daily-source-refresh",
                        "display_name": "Hermes Gbrain daily source refresh",
                        "schedule_display": "0 7 * * *",
                        "enabled": True,
                        "state": "scheduled",
                        "last_status": "ok",
                        "last_run_at": "2026-06-14T07:01:04Z",
                        "next_run_at": "2026-06-15T07:00:00Z",
                        "command": "redacted by provider",
                        "env": {"TOKEN": "must-not-surface"},
                    },
                    {
                        "id": "job-2",
                        "name": "company-brain-nightly-dream-cycle",
                        "schedule_display": "0 2 * * *",
                        "enabled": True,
                        "state": "scheduled",
                        "last_status": "ok",
                        "last_run_at": "2026-06-15T02:03:49Z",
                        "next_run_at": "2026-06-16T02:00:00Z",
                    },
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_CONTROL_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    monkeypatch.setenv("GITHUB_APP_ID", "123")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", "test-private-key")
    monkeypatch.setenv("LINEAR_WEBHOOK_SECRET", "linear-webhook-secret")
    monkeypatch.setenv("NOTION_TOKEN", "notion-token")
    monkeypatch.setenv("SLACK_BOT_TOKEN", "slack-token")
    get_settings.cache_clear()
    ctx = SimpleNamespace(
        slack_client=object(),
        project_integration_repo=object(),
        ingest_event_repo=object(),
        graph_grounding_service=object(),
        conversation_repo=object(),
        todo_repo=object(),
        automation_repo=object(),
        mcp_manager=object(),
    )

    response = _client(ctx).get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    data = response.json()
    assert data["enabled"] is True
    assert data["flags"]["intelligence"] is True
    assert data["flags"]["slack_control"] is True
    assert {capability["key"] for capability in data["capabilities"]} >= {
        "slack_conversations",
        "source_bindings",
        "knowledge_graph",
        "conversation_memory",
        "automations",
    }
    assert {scope["scope"] for scope in data["scopes"]} == {
        "organization",
        "user",
        "workspace",
    }
    assert {command["name"] for command in data["commands"]} >= {
        "status",
        "sources",
        "memory",
        "automations",
    }
    assert data["managed_automations_updated_at"] == "2026-06-15T06:02:07Z"
    assert data["managed_automations"] == [
        {
            "key": "daily-source-refresh",
            "name": "Daily Source Refresh",
            "schedule": "0 7 * * *",
            "enabled": True,
            "state": "scheduled",
            "last_status": "ok",
            "last_run_at": "2026-06-14T07:01:04Z",
            "next_run_at": "2026-06-15T07:00:00Z",
        },
        {
            "key": "nightly-knowledge-refresh",
            "name": "Nightly knowledge refresh",
            "schedule": "0 2 * * *",
            "enabled": True,
            "state": "scheduled",
            "last_status": "ok",
            "last_run_at": "2026-06-15T02:03:49Z",
            "next_run_at": "2026-06-16T02:00:00Z",
        },
    ]
    source_coverage = {source["key"]: source for source in data["source_coverage"]}
    assert set(source_coverage) == {"github", "linear", "notion", "slack"}
    assert source_coverage["slack"] == {
        "key": "slack",
        "label": "Slack conversations",
        "scope": "organization",
        "ingest_status": "ready",
        "knowledge_status": "ready",
        "signals": ["messages", "threads", "canvas meeting notes"],
        "detail": "Channel activity can become scoped Neura memory.",
    }
    assert source_coverage["notion"]["label"] == "Notion pages"
    assert source_coverage["notion"]["knowledge_status"] == "ready"
    assert source_coverage["linear"]["label"] == "Linear issues"
    assert source_coverage["github"]["label"] == "GitHub pull requests"
    assert "Hermes" not in response.text
    assert "Gbrain" not in response.text
    assert "hermes" not in response.text
    assert "gbrain" not in response.text
    assert "TOKEN" not in response.text
    assert "cron" not in response.text.lower()


def test_knowledge_status_sanitizes_all_manifest_response_fields(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "updated_at": "Hermes TOKEN should-not-surface",
                "jobs": [
                    {
                        "id": "hermes-secret-id",
                        "name": "github-pr-comments-ingest",
                        "display_name": "Hermes Gbrain TOKEN should-not-surface",
                        "schedule_display": "TOKEN=abc /home/abhirup/.hermes/run",
                        "enabled": True,
                        "state": "scheduled",
                        "last_status": "TOKEN",
                        "last_run_at": "TOKEN 2026-06-15T02:03:49Z",
                        "next_run_at": "https://secret.example/leak",
                        "command": "python sync.py --token must-not-surface",
                        "delivery_target": "#secret-channel",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()

    response = _client().get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    data = response.json()
    assert data["managed_automations_updated_at"] is None
    assert data["managed_automations"] == [
        {
            "key": "github-pr-comment-ingest",
            "name": "GitHub PR comment ingest",
            "schedule": "",
            "enabled": True,
            "state": "scheduled",
            "last_status": "unknown",
            "last_run_at": None,
            "next_run_at": None,
        }
    ]
    forbidden = (
        "Hermes",
        "Gbrain",
        "hermes",
        "gbrain",
        "TOKEN",
        "secret",
        "/home/abhirup",
        "https://",
        "delivery_target",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_status_reports_ingestion_ready_when_polling_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("PHASE1_POLLING_ENABLED", "false")
    get_settings.cache_clear()
    ctx = SimpleNamespace(ingest_event_repo=object())

    response = _client(ctx).get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    capabilities = {capability["key"]: capability for capability in response.json()["capabilities"]}
    assert capabilities["ingestion_queue"]["status"] == "ready"


def test_knowledge_status_reports_source_coverage_disabled_without_queue_or_polling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "GITHUB_APP_ID",
        "GITHUB_APP_WEBHOOK_SECRET",
        "LINEAR_API_KEY",
        "LINEAR_WEBHOOK_SECRET",
        "LINEAR_OAUTH_CLIENT_ID",
        "NOTION_TOKEN",
        "SLACK_BOT_TOKEN",
    ):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("PHASE1_POLLING_ENABLED", "false")
    get_settings.cache_clear()

    response = _client().get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    data = response.json()
    source_coverage = {source["key"]: source for source in data["source_coverage"]}
    assert set(source_coverage) == {"github", "linear", "notion", "slack"}
    assert {source["ingest_status"] for source in source_coverage.values()} == {"disabled"}
    assert {source["knowledge_status"] for source in source_coverage.values()} == {"disabled"}


def test_knowledge_status_does_not_mark_unconfigured_sources_ready_from_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "GITHUB_APP_ID",
        "GITHUB_APP_PRIVATE_KEY",
        "GITHUB_APP_WEBHOOK_SECRET",
        "LINEAR_API_KEY",
        "LINEAR_WEBHOOK_SECRET",
        "LINEAR_OAUTH_CLIENT_ID",
        "NOTION_TOKEN",
        "SLACK_BOT_TOKEN",
    ):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("PHASE1_POLLING_ENABLED", "false")
    get_settings.cache_clear()
    ctx = SimpleNamespace(ingest_event_repo=object(), project_integration_repo=object())

    response = _client(ctx).get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    source_coverage = {source["key"]: source for source in response.json()["source_coverage"]}
    assert {source["ingest_status"] for source in source_coverage.values()} == {"available"}
    assert {source["knowledge_status"] for source in source_coverage.values()} == {"available"}


def test_knowledge_status_does_not_mark_github_ready_from_webhook_secret_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("GITHUB_APP_ID", "")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", "")
    monkeypatch.setenv("GITHUB_APP_WEBHOOK_SECRET", "webhook-secret-only")
    get_settings.cache_clear()
    ctx = SimpleNamespace(ingest_event_repo=object())

    response = _client(ctx).get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    source_coverage = {source["key"]: source for source in response.json()["source_coverage"]}
    assert source_coverage["github"]["ingest_status"] == "available"
    assert source_coverage["github"]["knowledge_status"] == "available"
