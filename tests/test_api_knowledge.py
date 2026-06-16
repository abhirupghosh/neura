"""Tests for the Neura knowledge status API."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.config import get_settings
from neura.intelligence import status as intelligence_status_module
from neura.intelligence.memory_query import (
    MCPMemoryQueryProvider,
    MemoryCitation,
    MemoryQueryRequest,
    MemoryQueryResult,
    MemoryQueryService,
)
from neura.intelligence.memory_runtime import MemoryRuntimeStatus
from neura.intelligence.source_health import build_source_health_snapshot, source_health_by_key
from neura.server import api_knowledge as api_knowledge_module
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


def _signed_auth_headers(user_id: str = "user-1", *, role: str = "viewer") -> dict[str, str]:
    signature = hmac.new(b"test-api-token", user_id.encode(), "sha256").hexdigest()
    return {
        **AUTH_HEADER,
        "X-User-Id": user_id,
        "X-User-Id-Signature": signature,
        "X-User-Email": "person@abhirupghosh.com",
        "X-User-Name": "Person",
        "X-User-Role": role,
    }


class FakeMemoryCredentialRepo:
    def __init__(self) -> None:
        self.row: dict | None = None

    async def upsert(self, **kwargs):
        now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
        self.row = {
            "credential_key": kwargs["credential_key"],
            "tenant_id": kwargs["tenant_id"],
            "token_url": kwargs["token_url"],
            "client_id": kwargs["client_id"],
            "client_secret_encrypted": kwargs["client_secret_encrypted"],
            "scope": kwargs["scope"],
            "created_at": now,
            "updated_at": now,
            "revoked_at": None,
        }
        return dict(self.row)

    async def get(self, **_kwargs):
        return dict(self.row) if self.row else None

    async def get_active(self, **_kwargs):
        if not self.row or self.row.get("revoked_at") is not None:
            return None
        return dict(self.row)

    async def revoke(self, **_kwargs):
        if self.row and self.row.get("revoked_at") is None:
            now = datetime(2026, 6, 15, 12, 5, tzinfo=UTC)
            self.row["revoked_at"] = now
            self.row["updated_at"] = now
        return dict(self.row) if self.row else None


class FakeControlEventRepo:
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def record_event(self, **kwargs):
        self.events.append(dict(kwargs))


class FailingControlEventRepo(FakeControlEventRepo):
    async def record_event(self, **kwargs):
        self.events.append(dict(kwargs))
        raise RuntimeError("insert failed memory-client-abcdef secret-value /home/private")


class FakeLogger:
    def __init__(self) -> None:
        self.warnings: list[tuple[str, dict]] = []

    def warning(self, event: str, **kwargs):
        self.warnings.append((event, dict(kwargs)))


def test_knowledge_status_disabled_by_default() -> None:
    response = _client().get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json()["detail"] == "Knowledge status is disabled"


def test_knowledge_sources_disabled_by_default() -> None:
    response = _client().get("/api/knowledge/sources", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json()["detail"] == "Knowledge sources are disabled"


def test_knowledge_store_disabled_by_default() -> None:
    response = _client().get("/api/knowledge/store", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json()["detail"] == "Knowledge store is disabled"


def test_knowledge_schedules_disabled_by_default() -> None:
    response = _client().get("/api/knowledge/schedules", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json()["detail"] == "Schedule ownership is disabled"


def test_knowledge_review_disabled_by_default() -> None:
    response = _client().get("/api/knowledge/review", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json()["detail"] == "Review queue is disabled"


def test_knowledge_conversations_disabled_by_default() -> None:
    response = _client().get("/api/knowledge/conversations", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json()["detail"] == "Conversation activity is disabled"


def test_knowledge_reasoning_disabled_by_default() -> None:
    response = _client().get("/api/knowledge/reasoning", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json()["detail"] == "Reasoning activity is disabled"


def test_knowledge_briefs_disabled_by_default() -> None:
    response = _client().get("/api/knowledge/briefs", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json()["detail"] == "Brief activity is disabled"


def test_knowledge_source_refresh_disabled_by_default() -> None:
    response = _client().post("/api/knowledge/sources/github/refresh", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json()["detail"] == "Source refresh is disabled"


def test_knowledge_schedule_adoption_disabled_by_default() -> None:
    class FakeScheduleAdoptionAutomationRepo:
        def __init__(self) -> None:
            self.create_calls: list[dict[str, object]] = []

        async def create(self, **kwargs: object) -> dict[str, object]:
            self.create_calls.append(dict(kwargs))
            return {"id": "unexpected", **kwargs}

    automation_repo = FakeScheduleAdoptionAutomationRepo()
    response = _client(SimpleNamespace(automation_repo=automation_repo)).post(
        "/api/knowledge/schedules/notion-meeting-autofill/adopt",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Schedule adoption is disabled"
    assert automation_repo.create_calls == []


def test_knowledge_all_source_refresh_disabled_by_default() -> None:
    response = _client().post("/api/knowledge/sources/refresh", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json()["detail"] == "Source refresh is disabled"


def test_knowledge_direct_automation_control_route_is_not_exposed() -> None:
    response = _client().post(
        "/api/knowledge/automations/auto-1/control",
        headers=AUTH_HEADER,
        json={"action": "run"},
    )

    assert response.status_code == 404


def test_memory_credentials_disabled_by_default() -> None:
    response = _client(SimpleNamespace(memory_mcp_credentials_repo=FakeMemoryCredentialRepo())).get(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="admin"),
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Memory credential storage is disabled"


def test_memory_credentials_require_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIALS_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace(memory_mcp_credentials_repo=FakeMemoryCredentialRepo())).get(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="viewer"),
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Admin access required"


def test_memory_credentials_policy_marks_missing_audit_store_for_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIALS_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace(memory_mcp_credentials_repo=FakeMemoryCredentialRepo())).get(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="admin"),
    )

    assert response.status_code == 200
    requirements = {item["key"]: item for item in response.json()["policy_requirements"]}
    assert requirements["credential_provisioning"]["status"] == "needs_setup"
    assert requirements["timeout_posture"]["status"] == "ready"
    assert requirements["audit_trail"]["status"] == "needs_review"
    assert requirements["data_residency"]["status"] == "ready"
    assert response.json()["policy_summary"] == {
        "total": 4,
        "ready": 2,
        "needs_setup": 1,
        "needs_review": 1,
        "next_review": "credential_setup",
    }
    assert "secret" not in response.text.lower()


def test_memory_credentials_store_status_and_revoke_without_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIALS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    repo = FakeMemoryCredentialRepo()
    control_repo = FakeControlEventRepo()
    client = _client(
        SimpleNamespace(
            memory_mcp_credentials_repo=repo,
            slack_control_event_repo=control_repo,
        )
    )

    missing_consent = client.post(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="admin"),
        json={
            "token_url": "http://127.0.0.1:8765/token",
            "client_id": "memory-client-abcdef",
            "client_secret": "secret-value",
            "scope": "read",
        },
    )
    assert missing_consent.status_code == 400
    assert control_repo.events == []

    stored = client.post(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="admin"),
        json={
            "token_url": "http://127.0.0.1:8765/token",
            "client_id": "memory-client-abcdef",
            "client_secret": "secret-value",
            "scope": "read",
            "consent": True,
        },
    )
    assert stored.status_code == 200
    payload = stored.json()
    assert payload == {
        "configured": True,
        "revoked": False,
        "token_url_configured": True,
        "scope_configured": True,
        "client_id_suffix": "cdef",
        "updated_at": "2026-06-15T12:00:00+00:00",
        "revoked_at": None,
        "policy_requirements": [
            {
                "key": "credential_provisioning",
                "label": "Credential provisioning",
                "status": "ready",
                "detail": "Stored access is configured for runtime use.",
            },
            {
                "key": "timeout_posture",
                "label": "Timeout posture",
                "status": "ready",
                "detail": "Memory answers use Neura request timeouts.",
            },
            {
                "key": "audit_trail",
                "label": "Audit trail",
                "status": "ready",
                "detail": "Control activity metadata is available for credential actions.",
            },
            {
                "key": "data_residency",
                "label": "Data residency",
                "status": "ready",
                "detail": (
                    "Approved Neura residency boundary covers hosted files, "
                    "structured records, metadata, indexes, citations, and audit state."
                ),
            },
        ],
        "policy_summary": {
            "total": 4,
            "ready": 4,
            "needs_setup": 0,
            "needs_review": 0,
            "next_review": "none",
        },
    }
    assert "memory-client-abcdef" not in stored.text
    assert "secret-value" not in stored.text
    assert repo.row is not None
    assert repo.row["client_secret_encrypted"] != "secret-value"
    assert control_repo.events == [
        {
            "actor_user_id": "user-1",
            "intent": "memory_credentials",
            "action": "store",
            "target_kind": "memory_credentials",
            "target_ref": None,
            "status": "responded",
            "surface": "web",
        }
    ]

    status = client.get(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="admin"),
    )
    assert status.status_code == 200
    assert status.json()["client_id_suffix"] == "cdef"
    assert status.json()["policy_requirements"][2]["status"] == "ready"
    assert status.json()["policy_summary"]["next_review"] == "none"
    assert "secret-value" not in status.text

    revoked = client.delete(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="admin"),
    )
    assert revoked.status_code == 200
    assert revoked.json()["configured"] is False
    assert revoked.json()["revoked"] is True
    assert revoked.json()["policy_requirements"][0]["status"] == "needs_setup"
    assert revoked.json()["policy_requirements"][2]["status"] == "ready"
    assert revoked.json()["policy_summary"] == {
        "total": 4,
        "ready": 3,
        "needs_setup": 1,
        "needs_review": 0,
        "next_review": "credential_setup",
    }
    assert "secret-value" not in revoked.text
    assert control_repo.events[-1] == {
        "actor_user_id": "user-1",
        "intent": "memory_credentials",
        "action": "revoke",
        "target_kind": "memory_credentials",
        "target_ref": None,
        "status": "responded",
        "surface": "web",
    }
    assert "memory-client-abcdef" not in json.dumps(control_repo.events)
    assert "secret-value" not in json.dumps(control_repo.events)


def test_memory_credentials_validation_does_not_echo_large_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIALS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    control_repo = FakeControlEventRepo()
    client = _client(
        SimpleNamespace(
            memory_mcp_credentials_repo=FakeMemoryCredentialRepo(),
            slack_control_event_repo=control_repo,
        )
    )
    oversized_secret = "secret-value-" * 400

    response = client.post(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="admin"),
        json={
            "token_url": "https://provider.example.test/token",
            "client_id": "memory-client-abcdef",
            "client_secret": oversized_secret,
            "scope": "read",
            "consent": True,
        },
    )

    assert response.status_code == 400
    assert oversized_secret not in response.text
    assert "secret-value" not in response.text
    assert control_repo.events == []


def test_memory_credentials_require_store_and_encryption_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIALS_ENABLED", "true")
    monkeypatch.delenv("NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY", raising=False)
    get_settings.cache_clear()

    unavailable = _client().get(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="admin"),
    )
    assert unavailable.status_code == 503
    assert unavailable.json()["detail"] == "Memory credential store unavailable"

    control_repo = FakeControlEventRepo()
    no_key = _client(
        SimpleNamespace(
            memory_mcp_credentials_repo=FakeMemoryCredentialRepo(),
            slack_control_event_repo=control_repo,
        )
    ).post(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="admin"),
        json={
            "token_url": "http://127.0.0.1:8765/token",
            "client_id": "memory-client-abcdef",
            "client_secret": "secret-value",
            "scope": "read",
            "consent": True,
        },
    )
    assert no_key.status_code == 503
    assert no_key.json()["detail"] == "Memory credential encryption is not configured"
    assert control_repo.events == []


def test_memory_credentials_audit_failure_is_logged_and_non_blocking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIALS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY", key)
    logger = FakeLogger()
    monkeypatch.setattr(api_knowledge_module, "logger", logger)
    get_settings.cache_clear()
    control_repo = FailingControlEventRepo()
    client = _client(
        SimpleNamespace(
            memory_mcp_credentials_repo=FakeMemoryCredentialRepo(),
            slack_control_event_repo=control_repo,
        )
    )

    response = client.post(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="admin"),
        json={
            "token_url": "http://127.0.0.1:8765/token",
            "client_id": "memory-client-abcdef",
            "client_secret": "secret-value",
            "scope": "read",
            "consent": True,
        },
    )

    assert response.status_code == 200
    assert control_repo.events[0]["surface"] == "web"
    assert logger.warnings == [
        (
            "knowledge.web_control_event_failed",
            {
                "intent": "memory_credentials",
                "action": "store",
                "target_kind": "memory_credentials",
                "status": "responded",
            },
        )
    ]
    assert "memory-client-abcdef" not in json.dumps(logger.warnings)
    assert "secret-value" not in json.dumps(logger.warnings)
    assert "/home/private" not in json.dumps(logger.warnings)
    assert "exc_info" not in json.dumps(logger.warnings)


def test_memory_credentials_reject_unsafe_token_url_without_reflection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIALS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    client = _client(SimpleNamespace(memory_mcp_credentials_repo=FakeMemoryCredentialRepo()))
    unsafe_url = "https://client:secret@provider.example.test/token?client_secret=leak"

    response = client.post(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="admin"),
        json={
            "token_url": unsafe_url,
            "client_id": "memory-client-abcdef",
            "client_secret": "secret-value",
            "scope": "read",
            "consent": True,
        },
    )

    assert response.status_code == 400
    assert "provider.example.test" not in response.text
    assert "client_secret=leak" not in response.text
    assert "secret-value" not in response.text


def test_memory_credentials_reject_scope_without_reflection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIALS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    client = _client(SimpleNamespace(memory_mcp_credentials_repo=FakeMemoryCredentialRepo()))
    unsafe_scope = "read client_secret=leak"

    response = client.post(
        "/api/knowledge/memory/credentials",
        headers=_signed_auth_headers(role="admin"),
        json={
            "token_url": "https://provider.example.test/token",
            "client_id": "memory-client-abcdef",
            "client_secret": "secret-value",
            "scope": unsafe_scope,
            "consent": True,
        },
    )

    assert response.status_code == 400
    assert unsafe_scope not in response.text
    assert "client_secret=leak" not in response.text
    assert "secret-value" not in response.text


def test_knowledge_schedules_reconciles_metadata_without_content_leak(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleAutomationRepo:
        async def list(
            self,
            *,
            scope: str | None = None,
            owner_user_id: str | None = None,
            paused: bool | None = None,
        ) -> list[dict]:
            assert scope == "org"
            assert owner_user_id is None
            assert paused is None
            return [
                {
                    "id": "auto-github-source",
                    "scope": "org",
                    "kind": "github_pr_comment_ingest",
                    "name": "GitHub PR comment ingest",
                    "schedule_cron": "*/15 * * * *",
                    "paused": False,
                    "inputs": {
                        "managed_schedule_key": "github-pr-comment-ingest",
                        "TOKEN": "must-not-surface",
                    },
                },
                {
                    "id": "auto-circleback-1",
                    "scope": "org",
                    "kind": "circleback_import",
                    "name": "Circleback source import",
                    "schedule_cron": "*/30 * * * *",
                    "paused": False,
                    "inputs": {
                        "source_key": "circleback",
                        "managed_schedule_key": "circleback-incremental-import",
                    },
                },
                {
                    "id": "auto-circleback-2",
                    "scope": "org",
                    "kind": "circleback_source_sync",
                    "name": "Circleback source sync",
                    "schedule_cron": "*/30 * * * *",
                    "paused": False,
                    "inputs": {
                        "source_key": "circleback",
                        "managed_schedule_key": "circleback-incremental-import",
                    },
                },
                {
                    "id": "auto-github-loose",
                    "scope": "org",
                    "kind": "github_source_sync",
                    "name": "GitHub source sync",
                    "schedule_cron": "*/20 * * * *",
                    "paused": False,
                    "inputs": {"source_key": "github"},
                },
                {
                    "id": "auto-linear",
                    "scope": "org",
                    "kind": "linear_source_sync",
                    "name": "auto-linear",
                    "schedule_cron": "0 7 * * *",
                    "paused": False,
                    "inputs": {
                        "source_key": "linear",
                        "prompt": "must-not-surface",
                        "url": "https://secret.example",
                    },
                },
                {
                    "id": "auto-notion-digest",
                    "scope": "org",
                    "kind": "notion_daily_digest",
                    "name": "/home/abhirup/private notion digest",
                    "schedule_cron": "0 9 * * *",
                    "paused": False,
                    "inputs": {"source_key": "notion"},
                },
                {
                    "id": "auto-memory",
                    "scope": "org",
                    "kind": "mcp_memory_sync",
                    "name": "mcp-memory-sync",
                    "schedule_cron": "0 4 * * *",
                    "paused": False,
                    "inputs": {"source_key": "knowledge"},
                },
            ]

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "updated_at": "2026-06-15T06:02:07Z",
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    },
                    {
                        "name": "circleback-incremental-import",
                        "schedule_display": "*/30 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    },
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    },
                    {
                        "name": "github-source-refresh",
                        "schedule_display": "*/20 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    },
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_AUTOMATION_CONTROL_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()

    response = _client(SimpleNamespace(automation_repo=FakeScheduleAutomationRepo())).get(
        "/api/knowledge/schedules",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 200
    data = response.json()
    assert data["enabled"] is True
    assert data["status"] == "ready"
    assert data["unavailable"] == []
    assert data["summary"] == {
        "total": 8,
        "neura_controlled": 5,
        "adoption_candidates": 2,
        "needs_review": 1,
        "observed_only": 0,
        "controllable": 5,
        "not_controllable": 3,
        "next_review": "ambiguous_matches",
    }
    items = {item["key"]: item for item in data["items"]}
    assert items["github-pr-comment-ingest"]["ownership_status"] == "matched"
    assert items["github-pr-comment-ingest"]["authority_status"] == "neura_controlled"
    assert items["github-pr-comment-ingest"]["control_status"] == "controllable"
    assert items["github-pr-comment-ingest"]["control_key"] == "github-pr-comment-ingest"
    assert items["github-pr-comment-ingest"]["automation_match_count"] == 1
    assert "neura_automation_ids" not in items["github-pr-comment-ingest"]
    assert items["circleback-incremental-import"]["ownership_status"] == "ambiguous"
    assert items["circleback-incremental-import"]["authority_status"] == "needs_review"
    assert items["circleback-incremental-import"]["control_status"] == "ambiguous"
    assert items["circleback-incremental-import"]["control_key"] is None
    assert items["circleback-incremental-import"]["automation_match_count"] == 2
    assert "neura_automation_ids" not in items["circleback-incremental-import"]
    assert items["notion-meeting-autofill"]["ownership_status"] == "visible_only"
    assert items["notion-meeting-autofill"]["authority_status"] == "adoption_candidate"
    assert items["notion-meeting-autofill"]["control_status"] == "visible_only"
    assert items["github-source-refresh"]["ownership_status"] == "visible_only"
    assert items["github-source-refresh"]["authority_status"] == "adoption_candidate"
    assert items["github-source-refresh"]["control_status"] == "visible_only"
    neura_owned_items = {
        item["name"]: item for item in data["items"] if item["ownership_status"] == "neura_only"
    }
    github_sync = neura_owned_items["Github Source Sync"]
    assert github_sync["authority_status"] == "neura_controlled"
    assert github_sync["control_status"] == "controllable"
    assert github_sync["key"].startswith("neura-owned-")
    assert github_sync["control_key"] == github_sync["key"]
    assert github_sync["automation_match_count"] == 1
    linear_sync = neura_owned_items["Auto Linear"]
    assert linear_sync["authority_status"] == "neura_controlled"
    assert linear_sync["control_status"] == "controllable"
    assert linear_sync["key"].startswith("neura-owned-")
    assert "auto-linear" not in linear_sync["key"]
    assert linear_sync["control_key"] == linear_sync["key"]
    assert linear_sync["automation_match_count"] == 1
    assert "auto-linear" not in response.text
    assert any(
        "Notion" in item["name"]
        for item in data["items"]
        if item["ownership_status"] == "neura_only"
    )
    forbidden = (
        "Hermes",
        "Gbrain",
        "MCP",
        "hermes",
        "gbrain",
        "mcp",
        "TOKEN",
        "must-not-surface",
        "https://secret.example",
        "/home/abhirup",
        "prompt",
        "url",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_schedule_adoption_creates_paused_row_with_provenance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleAdoptionAutomationRepo:
        def __init__(self) -> None:
            self.rows: list[dict[str, object]] = []
            self.list_calls: list[dict[str, object]] = []
            self.create_calls: list[dict[str, object]] = []

        async def list(self, **kwargs: object) -> list[dict[str, object]]:
            self.list_calls.append(dict(kwargs))
            return [dict(row) for row in self.rows]

        async def create(self, **kwargs: object) -> dict[str, object]:
            self.create_calls.append(dict(kwargs))
            row: dict[str, object] = {"id": "auto-adopted-notion", **kwargs}
            self.rows.append(row)
            return dict(row)

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_ADOPTION_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_AUTOMATION_CONTROL_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    automation_repo = FakeScheduleAdoptionAutomationRepo()
    run_calls: list[dict[str, object]] = []
    queued_run_ids: list[str] = []

    class FakeAutomationRunRepo:
        async def create(
            self,
            *,
            automation_id: str,
            scheduled_for: datetime,
            inputs_resolved: dict,
        ) -> dict[str, str]:
            run_calls.append(
                {
                    "automation_id": automation_id,
                    "scheduled_for": scheduled_for,
                    "inputs_resolved": inputs_resolved,
                }
            )
            return {"id": "unexpected-run"}

    class FakeQueueManager:
        async def enqueue_automation_run(self, run_id: str) -> None:
            queued_run_ids.append(run_id)

    control_repo = FakeControlEventRepo()
    ctx = SimpleNamespace(
        automation_repo=automation_repo,
        automation_run_repo=FakeAutomationRunRepo(),
        queue_manager=FakeQueueManager(),
        slack_control_event_repo=control_repo,
    )

    response = _client(ctx).post(
        "/api/knowledge/schedules/notion-meeting-autofill/adopt",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "adopted",
        "action": "adopt",
        "control_key": "notion-meeting-autofill",
        "adopted": True,
    }
    assert automation_repo.list_calls == [{"scope": "org", "owner_user_id": None, "paused": None}]
    assert len(automation_repo.create_calls) == 1
    created = automation_repo.create_calls[0]
    assert created["kind"] == "managed_schedule_adoption"
    assert created["kind_version"] == 1
    assert created["scope"] == "org"
    assert created["owner_user_id"] == "admin-1"
    assert created["name"] == "Notion meeting autofill"
    assert created["schedule_cron"] == "0 8 * * *"
    assert created["schedule_tz"] == "UTC"
    assert created["paused"] is True
    assert created["fan_out"] is None
    assert created["inputs"] == {
        "managed_schedule_key": "notion-meeting-autofill",
        "schedule_key": "notion-meeting-autofill",
        "source_keys": ["notion"],
        "source_labels": ["Notion"],
        "adoption": {
            "status": "adopted",
            "execution_handoff": "pending",
            "provenance": "managed_schedule_inventory",
            "adopted_at": created["inputs"]["adoption"]["adopted_at"],
            "adopted_by_user_id": "admin-1",
            "original_name": "Notion meeting autofill",
            "original_schedule": "0 8 * * *",
        },
    }
    assert control_repo.events == [
        {
            "actor_user_id": "admin-1",
            "intent": "schedule_adoption",
            "action": "adopt",
            "target_kind": "schedule",
            "target_ref": "notion-meeting-autofill",
            "status": "responded",
            "surface": "web",
        }
    ]

    schedules_response = _client(ctx).get(
        "/api/knowledge/schedules",
        headers=AUTH_HEADER,
    )

    assert schedules_response.status_code == 200
    item = schedules_response.json()["items"][0]
    assert item["key"] == "notion-meeting-autofill"
    assert item["ownership_status"] == "matched"
    assert item["authority_status"] == "neura_controlled"
    assert item["control_status"] == "not_enabled"
    assert item["control_key"] is None
    assert item["automation_match_count"] == 1

    direct_control = _client(ctx).post(
        "/api/knowledge/schedules/notion-meeting-autofill/control",
        headers=_signed_auth_headers("admin-1", role="admin"),
        json={"action": "run"},
    )

    assert direct_control.status_code == 200
    assert direct_control.json() == {
        "status": "not_found",
        "action": "run",
        "control_key": "notion-meeting-autofill",
        "enqueued": None,
    }
    assert run_calls == []
    assert queued_run_ids == []
    assert control_repo.events[-1] == {
        "actor_user_id": "admin-1",
        "intent": "schedule_action",
        "action": "run",
        "target_kind": "schedule",
        "target_ref": "notion-meeting-autofill",
        "status": "responded",
        "surface": "web",
    }
    forbidden = (
        "auto-adopted-notion",
        "managed_schedule_adoption",
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
    )
    for term in forbidden:
        assert term not in response.text
        assert term not in schedules_response.text
        assert term not in direct_control.text


def test_knowledge_schedule_handoff_default_off_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleHandoffAutomationRepo:
        def __init__(self) -> None:
            self.list_calls: list[dict[str, object]] = []

        async def list(self, **kwargs: object) -> list[dict[str, object]]:
            self.list_calls.append(dict(kwargs))
            return []

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.delenv("NEURA_SCHEDULE_HANDOFF_ENABLED", raising=False)
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    automation_repo = FakeScheduleHandoffAutomationRepo()

    response = _client(SimpleNamespace(automation_repo=automation_repo)).post(
        "/api/knowledge/schedules/notion-meeting-autofill/handoff",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "Schedule handoff controls are disabled"}
    assert automation_repo.list_calls == []


def test_knowledge_schedule_handoff_requires_admin_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleHandoffAutomationRepo:
        def __init__(self) -> None:
            self.list_calls: list[dict[str, object]] = []
            self.update_calls: list[tuple[str, dict[str, object]]] = []

        async def list(self, **kwargs: object) -> list[dict[str, object]]:
            self.list_calls.append(dict(kwargs))
            return []

        async def update(self, automation_id: str, **fields: object) -> dict[str, object] | None:
            self.update_calls.append((automation_id, dict(fields)))
            return None

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_HANDOFF_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    automation_repo = FakeScheduleHandoffAutomationRepo()
    control_repo = FakeControlEventRepo()

    response = _client(
        SimpleNamespace(
            automation_repo=automation_repo,
            slack_control_event_repo=control_repo,
        )
    ).post(
        "/api/knowledge/schedules/notion-meeting-autofill/handoff",
        headers=_signed_auth_headers("member-1", role="member"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "not_authorized",
        "action": "handoff",
        "control_key": "notion-meeting-autofill",
        "configured": False,
    }
    assert automation_repo.list_calls == []
    assert automation_repo.update_calls == []
    assert control_repo.events == [
        {
            "actor_user_id": "member-1",
            "intent": "schedule_handoff",
            "action": "handoff",
            "target_kind": "schedule",
            "target_ref": "notion-meeting-autofill",
            "status": "denied",
            "surface": "web",
        }
    ]


def test_knowledge_schedule_handoff_configures_target_and_enables_control(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleHandoffAutomationRepo:
        def __init__(self, rows: list[dict[str, object]]) -> None:
            self.rows = rows
            self.list_calls: list[dict[str, object]] = []
            self.get_calls: list[str] = []
            self.update_calls: list[tuple[str, dict[str, object]]] = []

        async def list(self, **kwargs: object) -> list[dict[str, object]]:
            self.list_calls.append(dict(kwargs))
            return [dict(row) for row in self.rows]

        async def get(self, automation_id: str) -> dict[str, object] | None:
            self.get_calls.append(automation_id)
            for row in self.rows:
                if row.get("id") == automation_id:
                    return dict(row)
            return None

        async def update(self, automation_id: str, **fields: object) -> dict[str, object] | None:
            self.update_calls.append((automation_id, dict(fields)))
            for index, row in enumerate(self.rows):
                if row.get("id") == automation_id:
                    self.rows[index] = {**row, **fields}
                    return dict(self.rows[index])
            return None

    class FakeAutomationRunRepo:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        async def create(
            self,
            *,
            automation_id: str,
            scheduled_for: datetime,
            inputs_resolved: dict,
        ) -> dict[str, str]:
            self.calls.append(
                {
                    "automation_id": automation_id,
                    "scheduled_for": scheduled_for,
                    "inputs_resolved": inputs_resolved,
                }
            )
            return {"id": "run-notion-target"}

    class FakeQueueManager:
        def __init__(self) -> None:
            self.run_ids: list[str] = []

        async def enqueue_automation_run(self, run_id: str) -> None:
            self.run_ids.append(run_id)

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_HANDOFF_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_AUTOMATION_CONTROL_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    automation_repo = FakeScheduleHandoffAutomationRepo(
        [
            {
                "id": "adopted-marker",
                "scope": "org",
                "owner_user_id": "admin-1",
                "kind": "managed_schedule_adoption",
                "name": "Notion meeting autofill",
                "schedule_cron": "0 8 * * *",
                "paused": True,
                "inputs": {
                    "managed_schedule_key": "notion-meeting-autofill",
                    "source_keys": ["notion"],
                    "adoption": {"status": "adopted", "execution_handoff": "pending"},
                },
            },
            {
                "id": "auto-neura-notion-target",
                "scope": "org",
                "owner_user_id": "other-user",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "Notion meeting autofill",
                "schedule_cron": "0 8 * * *",
                "paused": False,
                "inputs": {
                    "managed_schedule_key": "notion-meeting-autofill",
                    "source_key": "notion",
                    "action": "refresh",
                },
            },
        ]
    )
    run_repo = FakeAutomationRunRepo()
    queue_manager = FakeQueueManager()
    control_repo = FakeControlEventRepo()
    ctx = SimpleNamespace(
        automation_repo=automation_repo,
        automation_run_repo=run_repo,
        queue_manager=queue_manager,
        slack_control_event_repo=control_repo,
    )

    response = _client(ctx).post(
        "/api/knowledge/schedules/notion-meeting-autofill/handoff",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "configured",
        "action": "handoff",
        "control_key": "notion-meeting-autofill",
        "configured": True,
    }
    assert automation_repo.list_calls[0] == {
        "scope": "org",
        "owner_user_id": None,
        "paused": None,
    }
    assert len(automation_repo.update_calls) == 1
    updated_id, updated_fields = automation_repo.update_calls[0]
    assert updated_id == "adopted-marker"
    adoption = updated_fields["inputs"]["adoption"]
    assert adoption["status"] == "adopted"
    assert adoption["execution_handoff"] == "ready"
    assert adoption["handoff_target_automation_id"] == "auto-neura-notion-target"
    assert adoption["handoff_configured_by_user_id"] == "admin-1"
    assert adoption["handoff_policy"] == "single_target_same_schedule_key"

    schedules_response = _client(ctx).get(
        "/api/knowledge/schedules",
        headers=AUTH_HEADER,
    )

    assert schedules_response.status_code == 200
    item = schedules_response.json()["items"][0]
    assert item["key"] == "notion-meeting-autofill"
    assert item["ownership_status"] == "matched"
    assert item["authority_status"] == "neura_controlled"
    assert item["control_status"] == "controllable"
    assert item["control_key"] == "notion-meeting-autofill"
    assert item["automation_match_count"] == 1

    direct_control = _client(ctx).post(
        "/api/knowledge/schedules/notion-meeting-autofill/control",
        headers=_signed_auth_headers("admin-1", role="admin"),
        json={"action": "run"},
    )

    assert direct_control.status_code == 200
    assert direct_control.json() == {
        "status": "queued",
        "action": "run",
        "control_key": "notion-meeting-autofill",
        "enqueued": True,
    }
    assert automation_repo.get_calls == ["auto-neura-notion-target"]
    assert run_repo.calls[0]["automation_id"] == "auto-neura-notion-target"
    assert queue_manager.run_ids == ["run-notion-target"]
    assert control_repo.events == [
        {
            "actor_user_id": "admin-1",
            "intent": "schedule_handoff",
            "action": "handoff",
            "target_kind": "schedule",
            "target_ref": "notion-meeting-autofill",
            "status": "responded",
            "surface": "web",
        },
        {
            "actor_user_id": "admin-1",
            "intent": "schedule_action",
            "action": "run",
            "target_kind": "schedule",
            "target_ref": "notion-meeting-autofill",
            "status": "responded",
            "surface": "web",
        },
    ]
    forbidden = (
        "auto-neura-notion-target",
        "adopted-marker",
        "managed_schedule_adoption",
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
    )
    for term in forbidden:
        assert term not in response.text
        assert term not in schedules_response.text
        assert term not in direct_control.text


def test_knowledge_schedule_handoff_rejects_missing_valid_target_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleHandoffAutomationRepo:
        def __init__(self, rows: list[dict[str, object]]) -> None:
            self.rows = rows
            self.update_calls: list[tuple[str, dict[str, object]]] = []

        async def list(self, **_kwargs: object) -> list[dict[str, object]]:
            return [dict(row) for row in self.rows]

        async def update(self, automation_id: str, **fields: object) -> dict[str, object] | None:
            self.update_calls.append((automation_id, dict(fields)))
            return None

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_HANDOFF_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    automation_repo = FakeScheduleHandoffAutomationRepo(
        [
            {
                "id": "adopted-marker",
                "scope": "org",
                "kind": "managed_schedule_adoption",
                "name": "Notion meeting autofill",
                "schedule_cron": "0 8 * * *",
                "paused": True,
                "inputs": {
                    "managed_schedule_key": "notion-meeting-autofill",
                    "source_keys": ["notion"],
                    "adoption": {"status": "adopted", "execution_handoff": "pending"},
                },
            },
            {
                "id": "helper-row",
                "scope": "org",
                "kind": "notion_daily_digest",
                "kind_version": 1,
                "name": "Helper row",
                "schedule_cron": "0 8 * * *",
                "paused": False,
                "inputs": {
                    "schedule_key": "notion-meeting-autofill",
                    "source_key": "notion",
                },
            },
        ]
    )

    response = _client(SimpleNamespace(automation_repo=automation_repo)).post(
        "/api/knowledge/schedules/notion-meeting-autofill/handoff",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "target_not_found",
        "action": "handoff",
        "control_key": "notion-meeting-autofill",
        "configured": False,
    }
    assert automation_repo.update_calls == []


def test_knowledge_schedule_handoff_rejects_invalid_source_refresh_target_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleHandoffAutomationRepo:
        def __init__(self, rows: list[dict[str, object]]) -> None:
            self.rows = rows
            self.update_calls: list[tuple[str, dict[str, object]]] = []

        async def list(self, **_kwargs: object) -> list[dict[str, object]]:
            return [dict(row) for row in self.rows]

        async def update(self, automation_id: str, **fields: object) -> dict[str, object] | None:
            self.update_calls.append((automation_id, dict(fields)))
            return None

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_HANDOFF_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    automation_repo = FakeScheduleHandoffAutomationRepo(
        [
            {
                "id": "adopted-marker",
                "scope": "org",
                "kind": "managed_schedule_adoption",
                "name": "Notion meeting autofill",
                "schedule_cron": "0 8 * * *",
                "paused": True,
                "inputs": {
                    "managed_schedule_key": "notion-meeting-autofill",
                    "source_keys": ["notion"],
                    "adoption": {"status": "adopted", "execution_handoff": "pending"},
                },
            },
            {
                "id": "poisoned-target",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "Notion meeting autofill",
                "schedule_cron": "0 8 * * *",
                "paused": False,
                "inputs": {
                    "managed_schedule_key": "notion-meeting-autofill",
                    "source_key": "notion",
                    "refresh_source": True,
                    "prompt": "Hermes Gbrain TOKEN must-not-surface",
                    "workdir": "/home/abhirup/private",
                },
            },
        ]
    )

    response = _client(SimpleNamespace(automation_repo=automation_repo)).post(
        "/api/knowledge/schedules/notion-meeting-autofill/handoff",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "target_not_found",
        "action": "handoff",
        "control_key": "notion-meeting-autofill",
        "configured": False,
    }
    assert automation_repo.update_calls == []
    forbidden = (
        "poisoned-target",
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "prompt",
        "workdir",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_schedule_handoff_rejects_duplicate_targets_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleHandoffAutomationRepo:
        def __init__(self, rows: list[dict[str, object]]) -> None:
            self.rows = rows
            self.update_calls: list[tuple[str, dict[str, object]]] = []

        async def list(self, **_kwargs: object) -> list[dict[str, object]]:
            return [dict(row) for row in self.rows]

        async def update(self, automation_id: str, **fields: object) -> dict[str, object] | None:
            self.update_calls.append((automation_id, dict(fields)))
            return None

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_HANDOFF_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    valid_target = {
        "scope": "org",
        "owner_user_id": "other-user",
        "kind": "notion_daily_digest",
        "kind_version": 1,
        "name": "Notion meeting autofill",
        "schedule_cron": "0 8 * * *",
        "paused": False,
        "inputs": {
            "managed_schedule_key": "notion-meeting-autofill",
            "source_key": "notion",
        },
    }
    automation_repo = FakeScheduleHandoffAutomationRepo(
        [
            {
                "id": "adopted-marker",
                "scope": "org",
                "kind": "managed_schedule_adoption",
                "name": "Notion meeting autofill",
                "schedule_cron": "0 8 * * *",
                "paused": True,
                "inputs": {
                    "managed_schedule_key": "notion-meeting-autofill",
                    "source_keys": ["notion"],
                    "adoption": {"status": "adopted", "execution_handoff": "pending"},
                },
            },
            {"id": "target-one", **valid_target},
            {"id": "target-two", **valid_target},
        ]
    )

    response = _client(SimpleNamespace(automation_repo=automation_repo)).post(
        "/api/knowledge/schedules/notion-meeting-autofill/handoff",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "ambiguous",
        "action": "handoff",
        "control_key": "notion-meeting-autofill",
        "configured": False,
    }
    assert automation_repo.update_calls == []


def test_knowledge_schedule_reconciliation_blocks_stale_handoff_target(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleHandoffAutomationRepo:
        def __init__(self, rows: list[dict[str, object]]) -> None:
            self.rows = rows
            self.get_calls: list[str] = []

        async def list(self, **_kwargs: object) -> list[dict[str, object]]:
            return [dict(row) for row in self.rows]

        async def get(self, automation_id: str) -> dict[str, object] | None:
            self.get_calls.append(automation_id)
            return None

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_AUTOMATION_CONTROL_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    automation_repo = FakeScheduleHandoffAutomationRepo(
        [
            {
                "id": "adopted-marker",
                "scope": "org",
                "kind": "managed_schedule_adoption",
                "name": "Notion meeting autofill",
                "schedule_cron": "0 8 * * *",
                "paused": True,
                "inputs": {
                    "managed_schedule_key": "notion-meeting-autofill",
                    "source_keys": ["notion"],
                    "adoption": {
                        "status": "adopted",
                        "execution_handoff": "ready",
                        "handoff_target_automation_id": "stale-target",
                    },
                },
            },
            {
                "id": "stale-target",
                "scope": "org",
                "owner_user_id": "other-user",
                "kind": "notion_daily_digest",
                "kind_version": 1,
                "name": "Notion meeting autofill",
                "schedule_cron": "30 8 * * *",
                "paused": False,
                "inputs": {
                    "managed_schedule_key": "notion-meeting-autofill",
                    "source_key": "notion",
                },
            },
        ]
    )
    ctx = SimpleNamespace(automation_repo=automation_repo)

    schedules_response = _client(ctx).get(
        "/api/knowledge/schedules",
        headers=AUTH_HEADER,
    )

    assert schedules_response.status_code == 200
    item = schedules_response.json()["items"][0]
    assert item["key"] == "notion-meeting-autofill"
    assert item["control_status"] == "ambiguous"
    assert item["control_key"] is None
    assert item["automation_match_count"] == 2

    direct_control = _client(ctx).post(
        "/api/knowledge/schedules/notion-meeting-autofill/control",
        headers=_signed_auth_headers("admin-1", role="admin"),
        json={"action": "run"},
    )

    assert direct_control.status_code == 200
    assert direct_control.json() == {
        "status": "not_found",
        "action": "run",
        "control_key": "notion-meeting-autofill",
        "enqueued": None,
    }
    assert automation_repo.get_calls == []


def test_knowledge_schedule_adoption_rejects_unsupported_schedule_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleAdoptionAutomationRepo:
        def __init__(self) -> None:
            self.create_calls: list[dict[str, object]] = []

        async def list(self, **_kwargs: object) -> list[dict[str, object]]:
            return []

        async def create(self, **kwargs: object) -> dict[str, object]:
            self.create_calls.append(dict(kwargs))
            return {"id": "unexpected", **kwargs}

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "every 15m",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_ADOPTION_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    automation_repo = FakeScheduleAdoptionAutomationRepo()

    response = _client(SimpleNamespace(automation_repo=automation_repo)).post(
        "/api/knowledge/schedules/notion-meeting-autofill/adopt",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "unsupported_schedule",
        "action": "adopt",
        "control_key": "notion-meeting-autofill",
        "adopted": False,
    }
    assert automation_repo.create_calls == []


def test_knowledge_schedule_adoption_requires_admin_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleAdoptionAutomationRepo:
        def __init__(self) -> None:
            self.list_calls: list[dict[str, object]] = []
            self.create_calls: list[dict[str, object]] = []

        async def list(self, **kwargs: object) -> list[dict[str, object]]:
            self.list_calls.append(dict(kwargs))
            return []

        async def create(self, **kwargs: object) -> dict[str, object]:
            self.create_calls.append(dict(kwargs))
            return {"id": "unexpected", **kwargs}

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_ADOPTION_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    automation_repo = FakeScheduleAdoptionAutomationRepo()
    control_repo = FakeControlEventRepo()

    response = _client(
        SimpleNamespace(
            automation_repo=automation_repo,
            slack_control_event_repo=control_repo,
        )
    ).post(
        "/api/knowledge/schedules/notion-meeting-autofill/adopt",
        headers=_signed_auth_headers("member-1", role="member"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "not_authorized",
        "action": "adopt",
        "control_key": "notion-meeting-autofill",
        "adopted": False,
    }
    assert automation_repo.list_calls == []
    assert automation_repo.create_calls == []
    assert control_repo.events == [
        {
            "actor_user_id": "member-1",
            "intent": "schedule_adoption",
            "action": "adopt",
            "target_kind": "schedule",
            "target_ref": "notion-meeting-autofill",
            "status": "denied",
            "surface": "web",
        }
    ]


def test_knowledge_schedule_adoption_rejects_ambiguous_inventory_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleAdoptionAutomationRepo:
        def __init__(self) -> None:
            self.create_calls: list[dict[str, object]] = []

        async def list(self, **_kwargs: object) -> list[dict[str, object]]:
            return []

        async def create(self, **kwargs: object) -> dict[str, object]:
            self.create_calls.append(dict(kwargs))
            return {"id": "unexpected", **kwargs}

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    },
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "30 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    },
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_ADOPTION_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    automation_repo = FakeScheduleAdoptionAutomationRepo()

    response = _client(SimpleNamespace(automation_repo=automation_repo)).post(
        "/api/knowledge/schedules/notion-meeting-autofill/adopt",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "ambiguous",
        "action": "adopt",
        "control_key": "notion-meeting-autofill",
        "adopted": False,
    }
    assert automation_repo.create_calls == []


def test_knowledge_schedule_adoption_returns_already_adopted_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleAdoptionAutomationRepo:
        def __init__(self) -> None:
            self.create_calls: list[dict[str, object]] = []

        async def list(self, **_kwargs: object) -> list[dict[str, object]]:
            return [
                {
                    "id": "auto-adopted-notion",
                    "scope": "org",
                    "kind": "managed_schedule_adoption",
                    "name": "Notion meeting autofill",
                    "schedule_cron": "0 8 * * *",
                    "paused": True,
                    "inputs": {
                        "managed_schedule_key": "notion-meeting-autofill",
                        "adoption": {"status": "adopted", "execution_handoff": "pending"},
                    },
                }
            ]

        async def create(self, **kwargs: object) -> dict[str, object]:
            self.create_calls.append(dict(kwargs))
            return {"id": "unexpected", **kwargs}

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_ADOPTION_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    automation_repo = FakeScheduleAdoptionAutomationRepo()

    response = _client(SimpleNamespace(automation_repo=automation_repo)).post(
        "/api/knowledge/schedules/notion-meeting-autofill/adopt",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "already_adopted",
        "action": "adopt",
        "control_key": "notion-meeting-autofill",
        "adopted": False,
    }
    assert automation_repo.create_calls == []


def test_knowledge_schedules_reports_registry_not_configured(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()

    response = _client(SimpleNamespace()).get("/api/knowledge/schedules", headers=AUTH_HEADER)

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "not_configured"
    assert data["unavailable"] == ["automation_registry"]
    assert data["summary"] == {
        "total": 1,
        "neura_controlled": 0,
        "adoption_candidates": 0,
        "needs_review": 0,
        "observed_only": 1,
        "controllable": 0,
        "not_controllable": 1,
        "next_review": "configure_schedule_controls",
    }
    assert data["items"][0]["ownership_status"] == "visible_only"
    assert data["items"][0]["authority_status"] == "observed_only"
    assert data["items"][0]["control_status"] == "not_configured"


def test_knowledge_schedules_reports_unavailable_rows_as_observed_only(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FailingScheduleAutomationRepo:
        async def list(
            self,
            *,
            scope: str | None = None,
            owner_user_id: str | None = None,
            paused: bool | None = None,
        ) -> list[dict]:
            raise RuntimeError("must-not-surface")

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()

    response = _client(SimpleNamespace(automation_repo=FailingScheduleAutomationRepo())).get(
        "/api/knowledge/schedules",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "unavailable"
    assert data["unavailable"] == ["automation_registry"]
    assert data["summary"] == {
        "total": 1,
        "neura_controlled": 0,
        "adoption_candidates": 0,
        "needs_review": 0,
        "observed_only": 1,
        "controllable": 0,
        "not_controllable": 1,
        "next_review": "metadata_unavailable",
    }
    assert data["items"][0]["ownership_status"] == "visible_only"
    assert data["items"][0]["authority_status"] == "observed_only"
    assert data["items"][0]["control_status"] == "unavailable"
    assert "must-not-surface" not in response.text


def test_knowledge_schedules_requires_control_flag_for_controllable_status(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleAutomationRepo:
        async def list(
            self,
            *,
            scope: str | None = None,
            owner_user_id: str | None = None,
            paused: bool | None = None,
        ) -> list[dict]:
            return [
                {
                    "id": "auto-github-source",
                    "scope": "org",
                    "kind": "github_pr_comment_ingest",
                    "name": "GitHub PR comment ingest",
                    "schedule_cron": "*/15 * * * *",
                    "paused": False,
                    "inputs": {"managed_schedule_key": "github-pr-comment-ingest"},
                }
            ]

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_AUTOMATION_CONTROL_ENABLED", "false")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()

    response = _client(SimpleNamespace(automation_repo=FakeScheduleAutomationRepo())).get(
        "/api/knowledge/schedules",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 200
    data = response.json()
    assert data["summary"] == {
        "total": 1,
        "neura_controlled": 1,
        "adoption_candidates": 0,
        "needs_review": 0,
        "observed_only": 0,
        "controllable": 0,
        "not_controllable": 1,
        "next_review": "controls_disabled",
    }
    item = data["items"][0]
    assert item["ownership_status"] == "matched"
    assert item["control_status"] == "not_enabled"
    assert item["control_key"] is None
    assert item["automation_match_count"] == 1
    assert "auto-github-source" not in response.text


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
        entity_read_repo=object(),
        conversation_repo=object(),
        llm_usage_repo=object(),
        meeting_preferences_repo=object(),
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
    assert data["flags"]["automation_control"] is False
    assert data["flags"]["source_refresh"] is False
    assert data["flags"]["schedule_reconciliation"] is False
    assert data["flags"]["memory_credentials"] is False
    assert {capability["key"] for capability in data["capabilities"]} >= {
        "slack_conversations",
        "source_bindings",
        "knowledge_graph",
        "knowledge_store",
        "conversation_memory",
        "reasoning_activity",
        "brief_activity",
        "memory_answers",
        "automations",
    }
    capabilities = {capability["key"]: capability for capability in data["capabilities"]}
    assert capabilities["memory_answers"]["status"] == "disabled"
    assert capabilities["knowledge_store"]["status"] == "ready"
    assert capabilities["brief_activity"]["scope"] == "workspace"
    assert {scope["scope"] for scope in data["scopes"]} == {
        "organization",
        "user",
        "workspace",
    }
    assert {command["name"] for command in data["commands"]} >= {
        "status",
        "sources",
        "knowledge",
        "activity",
        "data",
        "conversations",
        "reasoning",
        "briefs",
        "memory",
        "review",
        "automations",
        "schedules",
        "refresh source:<key>",
        "run schedule:<key>",
        "pause schedule:<key>",
        "resume schedule:<key>",
        "adopt schedule:<key>",
    }
    assert data["managed_automations_updated_at"] == "2026-06-15T06:02:07Z"
    assert data["managed_automations"] == [
        {
            "key": "daily-source-refresh",
            "name": "Daily Source Refresh",
            "category": "source_ingestion",
            "source_keys": ["knowledge"],
            "source_labels": ["Knowledge"],
            "schedule": "0 7 * * *",
            "enabled": True,
            "state": "scheduled",
            "last_status": "ok",
            "last_run_at": "2026-06-14T07:01:04Z",
            "next_run_at": "2026-06-15T07:00:00Z",
            "output_artifact_count": 0,
            "last_output_at": None,
        },
        {
            "key": "nightly-knowledge-refresh",
            "name": "Nightly knowledge refresh",
            "category": "knowledge_refresh",
            "source_keys": ["knowledge"],
            "source_labels": ["Knowledge"],
            "schedule": "0 2 * * *",
            "enabled": True,
            "state": "scheduled",
            "last_status": "ok",
            "last_run_at": "2026-06-15T02:03:49Z",
            "next_run_at": "2026-06-16T02:00:00Z",
            "output_artifact_count": 0,
            "last_output_at": None,
        },
    ]
    source_coverage = {source["key"]: source for source in data["source_coverage"]}
    assert set(source_coverage) == {
        "briefs",
        "calendar",
        "circleback",
        "github",
        "knowledge",
        "linear",
        "notion",
        "operations",
        "slack",
    }
    assert source_coverage["slack"] == {
        "key": "slack",
        "label": "Slack conversations",
        "scope": "organization",
        "ingest_status": "ready",
        "knowledge_status": "ready",
        "managed_automation_count": 0,
        "managed_automation_names": [],
        "signals": ["messages", "threads", "canvas meeting notes"],
        "detail": "Channel activity can become scoped Neura memory.",
    }
    assert source_coverage["notion"]["label"] == "Notion pages"
    assert source_coverage["notion"]["knowledge_status"] == "ready"
    assert source_coverage["linear"]["label"] == "Linear issues"
    assert source_coverage["github"]["label"] == "GitHub pull requests"
    assert source_coverage["knowledge"]["label"] == "Knowledge refreshes"
    assert source_coverage["knowledge"]["managed_automation_count"] == 2
    assert source_coverage["knowledge"]["managed_automation_names"] == [
        "Daily Source Refresh",
        "Nightly knowledge refresh",
    ]
    assert source_coverage["briefs"]["scope"] == "workspace"
    assert source_coverage["operations"]["signals"] == ["monitors", "alerts", "reports"]
    data_surfaces = {surface["key"]: surface for surface in data["data_surfaces"]}
    assert set(data_surfaces) == {
        "source_events",
        "knowledge_entities",
        "user_memory",
        "conversation_activity",
        "reasoning_activity",
        "brief_activity",
        "review_queue",
        "automation_activity",
        "control_activity",
        "reasoning_context",
    }
    assert data_surfaces["source_events"] == {
        "key": "source_events",
        "label": "Source events",
        "scope": "organization",
        "records": ["webhook deliveries", "polling snapshots", "manual resync requests"],
        "receives": ["source webhooks", "scheduled source pulls", "operator-triggered refreshes"],
        "controls": ["deduplication", "processing state", "materialization boundary"],
        "detail": "Raw source changes enter Neura here before becoming knowledge.",
    }
    assert data_surfaces["knowledge_entities"] == {
        "key": "knowledge_entities",
        "label": "Knowledge entities",
        "scope": "organization",
        "records": ["entity counts", "type buckets", "source buckets"],
        "receives": ["materialized source events", "meeting notes", "review evidence"],
        "controls": ["source scope", "aggregate inventory", "content hidden by default"],
        "detail": (
            "Shared knowledge is visible as aggregate metadata unless an explicit "
            "entity read is requested."
        ),
    }
    assert data_surfaces["user_memory"]["scope"] == "user"
    assert data_surfaces["conversation_activity"] == {
        "key": "conversation_activity",
        "label": "Conversation activity",
        "scope": "user",
        "records": ["chat metadata", "Slack thread metadata", "message counts"],
        "receives": ["chat turns", "Slack mentions", "Slack thread replies"],
        "controls": ["owner user", "identity link", "metadata-only output"],
        "detail": "Conversation activity is visible without exposing transcripts.",
    }
    assert data_surfaces["reasoning_activity"] == {
        "key": "reasoning_activity",
        "label": "Reasoning activity",
        "scope": "user",
        "records": ["usage metadata", "token counts", "reasoning timestamps"],
        "receives": ["chat completions", "Slack replies", "scheduled reasoning"],
        "controls": ["owner user", "metadata-only output", "internal details hidden"],
        "detail": (
            "Inference work is visible without exposing prompts or sensitive runtime details."
        ),
    }
    assert data_surfaces["brief_activity"] == {
        "key": "brief_activity",
        "label": "Brief activity",
        "scope": "workspace",
        "records": ["delivery metadata", "brief run state", "brief timestamps"],
        "receives": ["meeting brief deliveries", "daily brief runs", "scheduled briefs"],
        "controls": ["owner user", "item-level scope", "brief contents hidden"],
        "detail": (
            "Briefs are visible as scoped metadata without exposing generated brief bodies."
        ),
    }
    assert data_surfaces["review_queue"] == {
        "key": "review_queue",
        "label": "Review queue",
        "scope": "user",
        "records": ["captured commitments", "brief actions", "review decisions"],
        "receives": ["Slack mentions", "brief actions", "automation review gates"],
        "controls": ["owner user", "item state", "source link"],
        "detail": "Human-reviewable work stays user-scoped before it affects Neura memory.",
    }
    assert data_surfaces["control_activity"] == {
        "key": "control_activity",
        "label": "Control activity",
        "scope": "user",
        "records": ["control class", "control status", "safe target fingerprint"],
        "receives": ["explicit control actions", "memory questions", "source refresh requests"],
        "controls": ["owner user", "metadata-only output", "raw command/request hidden"],
        "detail": "Neura control activity is visible without command text or target ids.",
    }
    assert data_surfaces["reasoning_context"]["scope"] == "workspace"
    assert "Hermes" not in response.text
    assert "Gbrain" not in response.text
    assert "hermes" not in response.text
    assert "gbrain" not in response.text
    assert "TOKEN" not in response.text
    assert "cron" not in response.text.lower()


def test_knowledge_status_counts_managed_output_artifacts_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = tmp_path / "jobs.json"
    output_root = tmp_path / "outputs"
    safe_output_dir = output_root / "job-safe"
    safe_output_dir.mkdir(parents=True)
    secret_output_dir = tmp_path / "secret-output"
    secret_output_dir.mkdir()
    secret_output_file = secret_output_dir / "2026-06-15_09-00-00.md"
    secret_output_file.write_text("symlinked output must not surface")
    linked_job_dir = output_root / "job-link"
    linked_job_dir.symlink_to(secret_output_dir, target_is_directory=True)
    first_output = safe_output_dir / "2026-06-15_07-00-00.md"
    second_output = safe_output_dir / "2026-06-15_08-00-00.md"
    linked_output = safe_output_dir / "2026-06-15_09-00-00.md"
    unsafe_output = safe_output_dir / "token.txt"
    first_output.write_text("raw output must not surface")
    second_output.write_text("newer raw output must not surface")
    linked_output.symlink_to(secret_output_file)
    unsafe_output.write_text("ignored raw output must not surface")
    first_mtime = datetime(2026, 6, 15, 7, 0, tzinfo=UTC).timestamp()
    second_mtime = datetime(2026, 6, 15, 8, 0, tzinfo=UTC).timestamp()
    os.utime(first_output, (first_mtime, first_mtime))
    os.utime(second_output, (second_mtime, second_mtime))
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "id": "job-safe",
                        "name": "github-pr-comment-ingest",
                        "display_name": "GitHub PR comment ingest",
                        "schedule_display": "every 15m",
                        "enabled": True,
                        "state": "scheduled",
                        "last_status": "ok",
                        "last_run_at": "2026-06-15T08:45:00Z",
                    },
                    {
                        "id": "job-link",
                        "name": "slack-approval-poll",
                        "schedule_display": "every 15m",
                        "enabled": True,
                        "state": "scheduled",
                    },
                    {
                        "id": "../unsafe",
                        "name": "notion-product-meetings-autofill",
                        "schedule_display": "every 15m",
                        "enabled": True,
                        "state": "scheduled",
                    },
                ]
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATION_OUTPUTS_PATH", str(output_root))
    get_settings.cache_clear()

    response = _client().get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    disabled_data = response.json()
    disabled_automations = {item["key"]: item for item in disabled_data["managed_automations"]}
    assert disabled_automations["github-pr-comment-ingest"]["output_artifact_count"] == 0
    assert disabled_automations["github-pr-comment-ingest"]["last_output_at"] is None

    monkeypatch.setenv("NEURA_MANAGED_AUTOMATION_OUTPUTS_ENABLED", "true")
    get_settings.cache_clear()

    response = _client().get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    data = response.json()
    automations = {item["key"]: item for item in data["managed_automations"]}
    github = automations["github-pr-comment-ingest"]
    assert github["output_artifact_count"] == 2
    assert github["last_output_at"] == "2026-06-15T08:00:00+00:00"
    assert automations["slack-approval-poll"]["output_artifact_count"] == 0
    assert automations["notion-meeting-autofill"]["output_artifact_count"] == 0
    forbidden = (
        str(output_root),
        str(secret_output_dir),
        "2026-06-15_08-00-00.md",
        "2026-06-15_09-00-00.md",
        "raw output must not surface",
        "newer raw output must not surface",
        "symlinked output must not surface",
        "ignored raw output must not surface",
        "token.txt",
        "../unsafe",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_status_bounds_managed_output_artifact_scan(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = tmp_path / "jobs.json"
    output_root = tmp_path / "outputs"
    safe_output_dir = output_root / "job-cap"
    safe_output_dir.mkdir(parents=True)
    for index in range(3):
        output_file = safe_output_dir / f"2026-06-15_08-0{index}-00.md"
        output_file.write_text(f"capped output body {index} must not surface")
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "id": "job-cap",
                        "name": "github-pr-comment-ingest",
                        "display_name": "GitHub PR comment ingest",
                        "schedule_display": "every 15m",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr(intelligence_status_module, "_MAX_OUTPUT_FILES_TOTAL", 2)
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATION_OUTPUTS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATION_OUTPUTS_PATH", str(output_root))
    get_settings.cache_clear()

    response = _client().get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    automations = {item["key"]: item for item in response.json()["managed_automations"]}
    assert automations["github-pr-comment-ingest"]["output_artifact_count"] == 2
    assert "capped output body" not in response.text


def test_knowledge_status_rejects_token_shaped_manifest_names(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "updated_at": "xoxb-1234567890-hidden",
                "jobs": [
                    {
                        "id": "job-token",
                        "name": "ghp_123456789abcdefghi",
                        "display_name": "sk-proj-hidden-openai",
                        "schedule_display": "every 15m",
                        "enabled": True,
                        "state": "scheduled",
                        "last_status": "ok",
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
            "key": "managed-schedule",
            "name": "Managed schedule",
            "category": "automation",
            "source_keys": [],
            "source_labels": [],
            "schedule": "every 15m",
            "enabled": True,
            "state": "scheduled",
            "last_status": "ok",
            "last_run_at": None,
            "next_run_at": None,
            "output_artifact_count": 0,
            "last_output_at": None,
        }
    ]
    forbidden = (
        "ghp_123456789abcdefghi",
        "Ghp 123456789abcdefghi",
        "sk-proj",
        "Sk Proj",
        "xoxb",
        "openai",
        "Openai",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_sources_returns_metadata_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeSourceHealthRepo:
        async def source_activity_summary(
            self,
            *,
            tenant_id: str,
            recent_after: datetime,
        ) -> list[dict]:
            assert tenant_id == "platform"
            assert recent_after.tzinfo is None
            return [
                {
                    "source": "github",
                    "total_events": 4,
                    "processed_events": 3,
                    "open_events": 1,
                    "failed_events": 0,
                    "last_activity_at": datetime(2026, 6, 15, 8, 1, tzinfo=UTC),
                    "last_processed_at": datetime(2026, 6, 15, 8, 0, tzinfo=UTC),
                    "event_payload": {"body": "Hermes TOKEN ghp_123456789abcdefghi"},
                    "source_ref": "https://secret.example/source",
                    "error_message": "must-not-surface",
                },
                {
                    "source": "notion",
                    "total_events": 2,
                    "processed_events": 1,
                    "open_events": 0,
                    "failed_events": 1,
                    "last_activity_at": "2026-06-15T07:00:00Z",
                    "last_processed_at": "2026-06-15T06:59:00Z",
                },
                {
                    "source": "figma",
                    "total_events": 3,
                    "processed_events": 2,
                    "open_events": 1,
                    "failed_events": 0,
                    "last_activity_at": "2026-06-15T06:30:00Z",
                    "last_processed_at": "2026-06-15T06:29:00Z",
                    "event_payload": {"body": "must-not-surface"},
                },
                {
                    "source": "circleback",
                    "total_events": 5,
                    "processed_events": 5,
                    "open_events": 0,
                    "failed_events": 0,
                    "last_activity_at": "2026-06-15T05:30:00Z",
                    "last_processed_at": "2026-06-15T05:29:00Z",
                    "event_payload": {"body": "Hermes transcript TOKEN"},
                    "source_ref": "https://secret.example/circleback",
                },
                {
                    "source": "knowledge",
                    "total_events": 1,
                    "processed_events": 1,
                    "open_events": 0,
                    "failed_events": 0,
                    "last_activity_at": "2026-06-15T04:00:00Z",
                    "last_processed_at": "2026-06-15T04:01:00Z",
                    "error_message": "Gbrain /home/abhirup/private should not surface",
                },
                {
                    "source": "calendar",
                    "total_events": 2,
                    "processed_events": 1,
                    "open_events": 1,
                    "failed_events": 0,
                    "last_activity_at": "2026-06-15T03:30:00Z",
                    "last_processed_at": "2026-06-15T03:29:00Z",
                },
                {
                    "source": "outlook_calendar",
                    "total_events": 4,
                    "processed_events": 4,
                    "open_events": 0,
                    "failed_events": 0,
                    "last_activity_at": "2026-06-15T05:45:00Z",
                    "last_processed_at": "2026-06-15T05:40:00Z",
                },
                {
                    "source": "hermes",
                    "total_events": 99,
                    "processed_events": 99,
                    "last_activity_at": "2026-06-15T09:00:00Z",
                },
            ]

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("GITHUB_APP_ID", "123")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", "test-private-key")
    monkeypatch.setenv("NOTION_TOKEN", "notion-token")
    get_settings.cache_clear()
    ctx = SimpleNamespace(ingest_event_repo=FakeSourceHealthRepo())

    response = _client(ctx).get("/api/knowledge/sources", headers=AUTH_HEADER)

    assert response.status_code == 200
    data = response.json()
    assert data["activity_window_days"] == 30
    sources = {source["key"]: source for source in data["sources"]}
    assert set(sources) == {
        "briefs",
        "calendar",
        "circleback",
        "figma",
        "github",
        "knowledge",
        "linear",
        "notion",
        "operations",
        "slack",
    }
    assert "outlook_calendar" not in sources
    assert sources["github"]["freshness_status"] == "active"
    assert sources["github"]["total_events"] == 4
    assert sources["github"]["processed_events"] == 3
    assert sources["github"]["open_events"] == 1
    assert sources["github"]["failed_events"] == 0
    assert sources["github"]["last_event_at"] == "2026-06-15T08:01:00+00:00"
    assert sources["github"]["last_processed_at"] == "2026-06-15T08:00:00+00:00"
    assert sources["notion"]["freshness_status"] == "active"
    assert sources["notion"]["failed_events"] == 1
    assert sources["figma"] == {
        "key": "figma",
        "label": "Figma files",
        "scope": "organization",
        "ingest_status": "ready",
        "knowledge_status": "available",
        "freshness_status": "active",
        "total_events": 3,
        "processed_events": 2,
        "open_events": 1,
        "failed_events": 0,
        "last_event_at": "2026-06-15T06:30:00Z",
        "last_processed_at": "2026-06-15T06:29:00Z",
        "managed_automation_count": 0,
        "managed_automation_names": [],
        "signals": ["observed activity", "source metadata", "recent events"],
        "detail": "Recent source activity is visible in Neura.",
    }
    assert sources["circleback"] == {
        "key": "circleback",
        "label": "Circleback",
        "scope": "organization",
        "ingest_status": "ready",
        "knowledge_status": "available",
        "freshness_status": "active",
        "total_events": 5,
        "processed_events": 5,
        "open_events": 0,
        "failed_events": 0,
        "last_event_at": "2026-06-15T05:30:00Z",
        "last_processed_at": "2026-06-15T05:29:00Z",
        "managed_automation_count": 0,
        "managed_automation_names": [],
        "signals": ["meeting imports", "participants", "source links"],
        "detail": "Meeting records can enter Neura as scoped source metadata.",
    }
    assert sources["knowledge"] == {
        "key": "knowledge",
        "label": "Knowledge refreshes",
        "scope": "organization",
        "ingest_status": "ready",
        "knowledge_status": "available",
        "freshness_status": "active",
        "total_events": 1,
        "processed_events": 1,
        "open_events": 0,
        "failed_events": 0,
        "last_event_at": "2026-06-15T04:00:00Z",
        "last_processed_at": "2026-06-15T04:01:00Z",
        "managed_automation_count": 0,
        "managed_automation_names": [],
        "signals": ["daily sync", "reasoning cycle", "materialization"],
        "detail": "Scheduled knowledge refreshes keep Neura's shared memory current.",
    }
    assert sources["linear"]["freshness_status"] == "no_activity"
    assert sources["slack"]["freshness_status"] == "no_activity"
    assert sources["calendar"] == {
        "key": "calendar",
        "label": "Calendar events",
        "scope": "organization",
        "ingest_status": "ready",
        "knowledge_status": "available",
        "freshness_status": "active",
        "total_events": 6,
        "processed_events": 5,
        "open_events": 1,
        "failed_events": 0,
        "last_event_at": "2026-06-15T05:45:00Z",
        "last_processed_at": "2026-06-15T05:40:00Z",
        "managed_automation_count": 0,
        "managed_automation_names": [],
        "signals": ["events", "attendees", "meeting context"],
        "detail": "Calendar context can seed meeting and briefing workflows.",
    }
    forbidden = (
        "Hermes",
        "Gbrain",
        "hermes",
        "gbrain",
        "TOKEN",
        "ghp_123456789abcdefghi",
        "https://secret.example",
        "event_payload",
        '"source_ref"',
        "error_message",
        "must-not-surface",
        "transcript",
        "private",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_sources_reports_source_refresh_readiness_without_internal_leaks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAutomationRepo:
        async def list(self, *, scope: str, paused: bool) -> list[dict]:
            assert {"scope": scope, "paused": paused} == {"scope": "org", "paused": False}
            return [
                {
                    "id": "auto-github-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "GitHub source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "github",
                        "refresh_source": True,
                        "ingest_mode": "manual_request",
                        "project_id": "project-1",
                        "repo_full_name": "abhirupghosh/neura",
                        "max_repos": 1,
                    },
                },
                {
                    "id": "auto-calendar-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "Calendar source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "calendar",
                        "refresh_source": True,
                        "ingest_mode": "manual_request",
                        "calendar_user_id": "calendar-user@abhirupghosh.com",
                        "calendar_window_days": 14,
                        "max_events": 100,
                    },
                },
                {
                    "id": "auto-linear-refresh-1",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "Linear source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "linear",
                        "refresh_source": True,
                        "ingest_mode": "manual_request",
                        "project_id": "project-1",
                    },
                },
                {
                    "id": "auto-linear-refresh-2",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "Linear backup source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "linear",
                        "refresh_source": True,
                        "ingest_mode": "manual_request",
                        "project_id": "project-1",
                    },
                },
                {
                    "id": "auto-notion-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 2,
                    "name": "Notion source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "notion",
                        "refresh_source": True,
                        "prompt": "Hermes Gbrain TOKEN must-not-surface",
                        "workdir": "/home/abhirup/private",
                    },
                },
                {
                    "id": "auto-legacy-github-refresh",
                    "scope": "org",
                    "kind": "github_source_refresh",
                    "name": "Legacy GitHub source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "github",
                        "prompt": "legacy TOKEN must-not-surface",
                    },
                },
            ]

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("GITHUB_APP_ID", "123")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", "test-private-key")
    monkeypatch.setenv("NOTION_TOKEN", "notion-token")
    get_settings.cache_clear()

    response = _client(SimpleNamespace(automation_repo=FakeAutomationRepo())).get(
        "/api/knowledge/sources",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 200
    readiness = {item["key"]: item for item in response.json()["source_refresh"]}
    assert readiness["github"] == {
        "key": "github",
        "status": "configured",
        "configured_count": 1,
        "metadata_only_count": 0,
        "manual_request_count": 1,
        "needs_review_count": 0,
        "detail": "One registered manual source refresh row is ready.",
    }
    assert readiness["calendar"] == {
        "key": "calendar",
        "status": "configured",
        "configured_count": 1,
        "metadata_only_count": 0,
        "manual_request_count": 1,
        "needs_review_count": 0,
        "detail": "One registered manual source refresh row is ready.",
    }
    assert readiness["linear"]["status"] == "ambiguous"
    assert readiness["linear"]["configured_count"] == 2
    assert readiness["notion"]["status"] == "needs_review"
    assert readiness["notion"]["needs_review_count"] == 1
    assert readiness["slack"]["status"] == "missing"
    forbidden = (
        "auto-github-refresh",
        "auto-calendar-refresh",
        "auto-linear-refresh",
        "auto-notion-refresh",
        "auto-legacy-github-refresh",
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "prompt",
        "workdir",
        "repo_full_name",
        "abhirupghosh/neura",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_sources_calendar_manual_refresh_requires_user_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAutomationRepo:
        async def list(self, *, scope: str, paused: bool) -> list[dict]:
            assert {"scope": scope, "paused": paused} == {"scope": "org", "paused": False}
            return [
                {
                    "id": "auto-calendar-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "Calendar source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "calendar",
                        "refresh_source": True,
                        "ingest_mode": "manual_request",
                    },
                }
            ]

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace(automation_repo=FakeAutomationRepo())).get(
        "/api/knowledge/sources",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 200
    readiness = {item["key"]: item for item in response.json()["source_refresh"]}
    assert readiness["calendar"] == {
        "key": "calendar",
        "status": "needs_review",
        "configured_count": 0,
        "metadata_only_count": 0,
        "manual_request_count": 0,
        "needs_review_count": 1,
        "detail": "One or more source refresh rows need bounded configuration review.",
    }
    assert "auto-calendar-refresh" not in response.text
    assert "calendar_user_id" not in response.text


def test_knowledge_sources_rejects_manual_request_without_worker_backing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAutomationRepo:
        async def list(self, *, scope: str, paused: bool) -> list[dict]:
            assert {"scope": scope, "paused": paused} == {"scope": "org", "paused": False}
            return [
                {
                    "id": "auto-briefs-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "Briefs source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "briefs",
                        "refresh_source": True,
                        "ingest_mode": "manual_request",
                    },
                }
            ]

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace(automation_repo=FakeAutomationRepo())).get(
        "/api/knowledge/sources",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 200
    readiness = {item["key"]: item for item in response.json()["source_refresh"]}
    assert readiness["briefs"] == {
        "key": "briefs",
        "status": "needs_review",
        "configured_count": 0,
        "metadata_only_count": 0,
        "manual_request_count": 0,
        "needs_review_count": 1,
        "detail": "One or more source refresh rows need bounded configuration review.",
    }
    assert "auto-briefs-refresh" not in response.text
    assert "ingest_mode" not in response.text


def test_knowledge_sources_excludes_activity_outside_recent_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeSourceHealthRepo:
        async def source_activity_summary(
            self,
            *,
            tenant_id: str,
            recent_after: datetime,
        ) -> list[dict]:
            assert tenant_id == "platform"
            stale_activity = recent_after - timedelta(days=1)
            return (
                [
                    {
                        "source": "github",
                        "total_events": 1,
                        "processed_events": 1,
                        "open_events": 0,
                        "failed_events": 0,
                        "last_activity_at": stale_activity,
                        "last_processed_at": stale_activity,
                    }
                ]
                if stale_activity >= recent_after
                else []
            )

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace(ingest_event_repo=FakeSourceHealthRepo())).get(
        "/api/knowledge/sources",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 200
    sources = {source["key"]: source for source in response.json()["sources"]}
    assert sources["github"]["freshness_status"] == "no_activity"
    assert sources["github"]["total_events"] == 0


def test_knowledge_sources_reports_unavailable_source_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace()).get("/api/knowledge/sources", headers=AUTH_HEADER)

    assert response.status_code == 200
    data = response.json()
    assert data["unavailable"] == ["source_events"]
    assert {source["freshness_status"] for source in data["sources"]} == {"unavailable"}


async def test_source_health_includes_extended_observed_cron_sources() -> None:
    class FakeSourceHealthRepo:
        async def source_activity_summary(
            self,
            *,
            tenant_id: str,
            recent_after: datetime,
        ) -> list[dict]:
            assert tenant_id == "platform"
            assert recent_after.tzinfo is None
            return [
                {
                    "source": source,
                    "total_events": index + 1,
                    "processed_events": index + 1,
                    "open_events": 0,
                    "failed_events": 0,
                    "last_activity_at": "2026-06-15T05:30:00Z",
                    "last_processed_at": "2026-06-15T05:29:00Z",
                    "event_payload": {"body": "Hermes TOKEN /home/abhirup/private"},
                }
                for index, source in enumerate(
                    [
                        "github_pr_comment",
                        "linear_issue",
                        "notion_page",
                        "slack_message",
                        "circleback",
                        "circleback_meeting",
                        "calendar",
                        "outlook_calendar",
                        "knowledge",
                        "knowledge_refresh",
                        "briefs",
                        "daily_digest",
                        "operations",
                        "ops",
                        "hermes",
                    ]
                )
            ]

    snapshot = await build_source_health_snapshot(
        context=SimpleNamespace(ingest_event_repo=FakeSourceHealthRepo())
    )

    items = {item.key: item for item in snapshot.items}
    assert set(items) == {
        "briefs",
        "calendar",
        "circleback",
        "github",
        "knowledge",
        "linear",
        "notion",
        "operations",
        "slack",
    }
    merged_items = source_health_by_key(snapshot)
    assert merged_items["calendar"].total_events == 15
    assert merged_items["briefs"].total_events == 23
    assert merged_items["circleback"].total_events == 11
    assert merged_items["github"].total_events == 1
    assert merged_items["knowledge"].total_events == 19
    assert merged_items["linear"].total_events == 2
    assert merged_items["notion"].total_events == 3
    assert merged_items["operations"].total_events == 27
    assert merged_items["slack"].total_events == 4
    assert items["calendar"].label == "Calendar events"
    assert items["briefs"].label == "Briefs"
    assert items["operations"].label == "Operations"
    assert "hermes" not in items


def test_knowledge_store_returns_aggregate_metadata_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeEntityReadRepo:
        async def knowledge_store_summary(
            self,
            *,
            tenant_id: str,
            limit: int,
        ) -> list[dict]:
            assert tenant_id == "platform"
            assert limit == 100
            return [
                {
                    "entity_type": "artifact",
                    "source": "github",
                    "total_entities": 2,
                    "dirty_entities": 1,
                    "latest_entity_at": datetime(2026, 6, 15, 9, 0, tzinfo=UTC),
                    "display_name": "Hermes/Gbrain TOKEN PR",
                    "properties": {"source_ref": "/home/abhirup/private"},
                    "source_id": "github-secret-id",
                },
                {
                    "entity_type": "person",
                    "source": "Hermes TOKEN /home/abhirup",
                    "total_entities": 1,
                    "dirty_entities": 0,
                    "latest_entity_at": "2026-06-15T08:00:00Z",
                    "slug": "secret-person",
                },
                {
                    "entity_type": "secret_brain_type",
                    "source": "gbrain",
                    "total_entities": 3,
                    "dirty_entities": 1,
                    "latest_entity_at": "2026-06-15T07:00:00Z",
                },
            ]

        async def knowledge_store_totals(self, *, tenant_id: str) -> dict:
            assert tenant_id == "platform"
            return {
                "total_entities": 6,
                "dirty_entities": 2,
                "latest_entity_at": datetime(2026, 6, 15, 9, 0, tzinfo=UTC),
                "total_relationships": 4,
                "total_facts": 5,
                "value": "prompt secret",
            }

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace(entity_read_repo=FakeEntityReadRepo())).get(
        "/api/knowledge/store",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 200
    data = response.json()
    assert data["total_entities"] == 6
    assert data["total_relationships"] == 4
    assert data["total_facts"] == 5
    assert data["dirty_entities"] == 2
    assert data["latest_entity_at"] == "2026-06-15T09:00:00+00:00"
    assert data["entity_types"] == [
        {
            "key": "other",
            "label": "Other entities",
            "kind": "entity_type",
            "scope": "organization",
            "total_entities": 3,
            "dirty_entities": 1,
            "latest_entity_at": "2026-06-15T07:00:00Z",
        },
        {
            "key": "artifact",
            "label": "Artifacts",
            "kind": "entity_type",
            "scope": "organization",
            "total_entities": 2,
            "dirty_entities": 1,
            "latest_entity_at": "2026-06-15T09:00:00+00:00",
        },
        {
            "key": "person",
            "label": "People",
            "kind": "entity_type",
            "scope": "organization",
            "total_entities": 1,
            "dirty_entities": 0,
            "latest_entity_at": "2026-06-15T08:00:00Z",
        },
    ]
    assert data["sources"] == [
        {
            "key": "other",
            "label": "Other sources",
            "kind": "source",
            "scope": "organization",
            "total_entities": 4,
            "dirty_entities": 1,
            "latest_entity_at": "2026-06-15T08:00:00Z",
        },
        {
            "key": "github",
            "label": "GitHub",
            "kind": "source",
            "scope": "organization",
            "total_entities": 2,
            "dirty_entities": 1,
            "latest_entity_at": "2026-06-15T09:00:00+00:00",
        },
    ]
    assert data["unavailable"] == []
    forbidden = (
        "Hermes",
        "Gbrain",
        "gbrain",
        "TOKEN",
        "/home/abhirup",
        "github-secret-id",
        "secret-person",
        "secret_brain_type",
        "source_ref",
        "properties",
        "prompt",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_store_reports_unavailable_repository(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace()).get("/api/knowledge/store", headers=AUTH_HEADER)

    assert response.status_code == 200
    data = response.json()
    assert data["total_entities"] == 0
    assert data["total_relationships"] == 0
    assert data["total_facts"] == 0
    assert data["entity_types"] == []
    assert data["sources"] == []
    assert data["unavailable"] == ["knowledge_entities"]


def test_knowledge_conversations_returns_metadata_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeConversationActivityRepo:
        async def list_legacy_for_user(self, user_id: str) -> list[dict]:
            assert user_id == "user-1"
            return [
                {
                    "id": 123,
                    "legacy_session_id": "session-secret",
                    "title": "Hermes TOKEN /home/abhirup/private plan",
                    "message_count": 5,
                    "created_at": datetime(2026, 6, 15, 9, 0, tzinfo=UTC),
                    "updated_at": datetime(2026, 6, 15, 9, 45, tzinfo=UTC),
                }
            ]

    monkeypatch.setattr(
        "neura.intelligence.conversation_activity._list_slack_threads",
        lambda: [
            SimpleNamespace(
                neura_user_email="other@abhirupghosh.com",
                user_text="must-not-surface-other",
                message_count=8,
                created_at="2026-06-15T11:00:00Z",
                last_activity="2026-06-15T11:00:00Z",
            ),
            SimpleNamespace(
                neura_user_email="PERSON@abhirupghosh.com",
                channel_name="secret-channel",
                user_text="Gbrain TOKEN must-not-surface",
                thread_ts="1718474400.000000",
                message_count=4,
                created_at="2026-06-15T10:00:00Z",
                last_activity="2026-06-15T10:15:00Z",
            ),
        ],
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace(conversation_repo=FakeConversationActivityRepo())).get(
        "/api/knowledge/conversations?limit=8",
        headers=_signed_auth_headers(),
    )

    assert response.status_code == 200
    data = response.json()
    assert data["unavailable"] == []
    assert data["items"] == [
        {
            "key": "slack-thread-0",
            "kind": "slack_thread",
            "label": "Slack thread",
            "scope": "user",
            "status": "active",
            "message_count": 4,
            "last_activity_at": "2026-06-15T10:15:00Z",
            "detail": "Slack thread metadata is visible for your Neura user.",
        },
        {
            "key": "chat-0",
            "kind": "chat",
            "label": "Chat conversation",
            "scope": "user",
            "status": "active",
            "message_count": 5,
            "last_activity_at": "2026-06-15T09:45:00+00:00",
            "detail": "Chat metadata is visible for your Neura user.",
        },
    ]
    forbidden = (
        "auto-github-refresh",
        "auto-linear-refresh",
        "run-auto-github-refresh",
        "run-auto-linear-refresh",
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "session-secret",
        "secret-channel",
        "1718474400.000000",
        "must-not-surface",
        "must-not-surface-other",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_reasoning_returns_owner_metadata_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeReasoningRepo:
        async def list_recent_for_user(self, user_id: str, *, limit: int) -> list[dict]:
            assert user_id == "user-1"
            assert limit == 8
            return [
                {
                    "id": "usage-secret-id",
                    "source": "slack",
                    "provider": "openrouter",
                    "model": "Hermes/Gbrain model TOKEN",
                    "provider_request_id": "trace-secret",
                    "prompt_tokens": 900,
                    "completion_tokens": 300,
                    "reasoning_tokens": 120,
                    "total_tokens": 1200,
                    "cost_credits": 0.0123,
                    "metadata": {"prompt": "/home/abhirup/private"},
                    "created_at": datetime(2026, 6, 15, 10, 20, tzinfo=UTC),
                },
                {
                    "id": "usage-poisoned-source",
                    "source": "Hermes TOKEN /home/abhirup",
                    "reasoning_tokens": 3,
                    "total_tokens": 7,
                    "created_at": "2026-06-15T09:00:00Z",
                },
            ]

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace(llm_usage_repo=FakeReasoningRepo())).get(
        "/api/knowledge/reasoning?limit=8",
        headers=_signed_auth_headers(),
    )

    assert response.status_code == 200
    data = response.json()
    assert data["unavailable"] == []
    assert data["items"] == [
        {
            "key": "reasoning:5c85f8705847",
            "label": "Slack reasoning",
            "scope": "user",
            "status": "recorded",
            "total_tokens": 1200,
            "reasoning_tokens": 120,
            "occurred_at": "2026-06-15T10:20:00+00:00",
            "detail": "Reasoning metadata is visible for your Neura user.",
        },
        {
            "key": "reasoning:212c6210befe",
            "label": "Neura reasoning",
            "scope": "user",
            "status": "recorded",
            "total_tokens": 7,
            "reasoning_tokens": 3,
            "occurred_at": "2026-06-15T09:00:00Z",
            "detail": "Reasoning metadata is visible for your Neura user.",
        },
    ]
    forbidden = (
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "usage-secret-id",
        "usage-poisoned-source",
        "openrouter",
        "trace-secret",
        "0.0123",
        "provider_request_id",
        "prompt_tokens",
        "completion_tokens",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_briefs_returns_owner_metadata_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeBriefDeliveryRepo:
        async def list_recent_brief_deliveries_for_user(
            self,
            *,
            tenant_id: str,
            user_id: str,
            limit: int,
        ) -> list[dict]:
            assert tenant_id == "platform"
            assert user_id == "user-1"
            assert limit == 8
            return [
                {
                    "meeting_id": "meeting-secret-id",
                    "starts_at": "2026-06-15T11:00:00Z",
                    "delivered_at": datetime(2026, 6, 15, 10, 45, tzinfo=UTC),
                    "title": "Hermes/Gbrain TOKEN planning",
                    "source_ref": "/home/abhirup/private",
                }
            ]

    class FakeBriefRunRepo:
        async def list_recent_activity(
            self,
            *,
            owner_user_id: str | None = None,
            limit: int = 10,
        ) -> list[dict]:
            assert owner_user_id == "user-1"
            assert limit == 24
            return [
                {
                    "id": "run-secret-id",
                    "automation_id": "automation-secret-id",
                    "automation_name": "Hermes provider brief TOKEN",
                    "kind": "todo_daily_brief",
                    "scope": "user",
                    "status": "succeeded",
                    "scheduled_for": "2026-06-15T07:30:00Z",
                    "finished_at": "2026-06-15T07:31:00Z",
                    "error": {"trace": "trace-secret"},
                    "inputs_resolved": {"prompt": "/home/abhirup/private"},
                },
                {
                    "id": "ignored-non-brief",
                    "kind": "source_refresh",
                    "scope": "org",
                    "status": "succeeded",
                    "finished_at": "2026-06-15T07:00:00Z",
                },
            ]

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(
        SimpleNamespace(
            meeting_preferences_repo=FakeBriefDeliveryRepo(),
            automation_run_repo=FakeBriefRunRepo(),
        )
    ).get(
        "/api/knowledge/briefs?limit=8",
        headers=_signed_auth_headers(),
    )

    assert response.status_code == 200
    data = response.json()
    assert data["unavailable"] == []
    assert data["items"] == [
        {
            "key": "brief:25b2d5edc862",
            "kind": "meeting_delivery",
            "label": "Meeting brief",
            "scope": "user",
            "status": "delivered",
            "occurred_at": "2026-06-15T10:45:00+00:00",
            "detail": "A meeting brief was delivered to your Neura workspace.",
        },
        {
            "key": "brief:68c184db82c6",
            "kind": "automation_run",
            "label": "Daily to-do brief",
            "scope": "user",
            "status": "succeeded",
            "occurred_at": "2026-06-15T07:31:00Z",
            "detail": "Brief automation metadata is visible without the brief body.",
        },
    ]
    forbidden = (
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "meeting-secret-id",
        "run-secret-id",
        "automation-secret-id",
        "ignored-non-brief",
        "trace-secret",
        "source_refresh",
        "prompt",
        "inputs_resolved",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_briefs_reports_partial_unavailable_and_org_run_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeBriefRunRepo:
        async def list_recent_activity(
            self,
            *,
            owner_user_id: str | None = None,
            limit: int = 10,
        ) -> list[dict]:
            assert owner_user_id == "user-1"
            assert limit == 12
            return [
                {
                    "id": "digest-run-secret-id",
                    "automation_name": "Hermes Gbrain TOKEN digest",
                    "kind": "notion_daily_digest",
                    "scope": "organization",
                    "status": "succeeded",
                    "finished_at": "2026-06-15T06:15:00Z",
                    "inputs_resolved": {"prompt": "/home/abhirup/private"},
                }
            ]

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace(automation_run_repo=FakeBriefRunRepo())).get(
        "/api/knowledge/briefs?limit=4",
        headers=_signed_auth_headers(),
    )

    assert response.status_code == 200
    data = response.json()
    assert data["unavailable"] == ["brief_deliveries"]
    assert len(data["items"]) == 1
    item = data["items"][0]
    assert item["key"].startswith("brief:")
    assert item["kind"] == "automation_run"
    assert item["label"] == "Knowledge digest"
    assert item["scope"] == "organization"
    assert item["status"] == "succeeded"
    assert item["occurred_at"] == "2026-06-15T06:15:00Z"
    forbidden = (
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "digest-run-secret-id",
        "prompt",
        "inputs_resolved",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_source_refresh_controls_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client().post(
        "/api/knowledge/sources/github/refresh",
        headers=_signed_auth_headers(role="admin"),
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Source refresh controls are disabled"


def test_knowledge_all_source_refresh_controls_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client().post(
        "/api/knowledge/sources/refresh",
        headers=_signed_auth_headers(role="admin"),
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Source refresh controls are disabled"


def test_knowledge_source_refresh_requires_per_user_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", "true")
    get_settings.cache_clear()

    response = _client().post("/api/knowledge/sources/github/refresh", headers=AUTH_HEADER)

    assert response.status_code == 401
    assert response.json()["detail"] == "Not authenticated"


def test_knowledge_all_source_refresh_requires_per_user_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", "true")
    get_settings.cache_clear()

    response = _client().post("/api/knowledge/sources/refresh", headers=AUTH_HEADER)

    assert response.status_code == 401
    assert response.json()["detail"] == "Not authenticated"


def test_knowledge_source_refresh_rejects_unknown_source_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", "true")
    get_settings.cache_clear()

    response = _client().post(
        "/api/knowledge/sources/figma/refresh",
        headers=_signed_auth_headers(role="admin"),
    )

    assert response.status_code == 422


def test_knowledge_all_source_refresh_reports_not_authorized_without_repo_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FailingAutomationRepo:
        async def list(self, **_: object) -> list[dict]:
            raise AssertionError("viewer should not inspect refresh automations")

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", "true")
    get_settings.cache_clear()
    control_repo = FakeControlEventRepo()
    ctx = SimpleNamespace(
        automation_repo=FailingAutomationRepo(),
        automation_run_repo=object(),
        queue_manager=object(),
        slack_control_event_repo=control_repo,
    )

    response = _client(ctx).post(
        "/api/knowledge/sources/refresh",
        headers=_signed_auth_headers("user-7"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "results": [
            {
                "status": "not_authorized",
                "source_key": "github",
                "enqueued": None,
            },
            {
                "status": "not_authorized",
                "source_key": "linear",
                "enqueued": None,
            },
            {
                "status": "not_authorized",
                "source_key": "notion",
                "enqueued": None,
            },
            {
                "status": "not_authorized",
                "source_key": "slack",
                "enqueued": None,
            },
            {
                "status": "not_authorized",
                "source_key": "calendar",
                "enqueued": None,
            },
            {
                "status": "not_authorized",
                "source_key": "circleback",
                "enqueued": None,
            },
            {
                "status": "not_authorized",
                "source_key": "briefs",
                "enqueued": None,
            },
            {
                "status": "not_authorized",
                "source_key": "knowledge",
                "enqueued": None,
            },
            {
                "status": "not_authorized",
                "source_key": "operations",
                "enqueued": None,
            },
        ]
    }
    assert control_repo.events == [
        {
            "actor_user_id": "user-7",
            "intent": "source_refresh_all",
            "action": "refresh",
            "target_kind": "source_set",
            "target_ref": "all",
            "status": "denied",
            "surface": "web",
        }
    ]


def test_knowledge_source_refresh_reports_not_authorized_without_repo_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FailingAutomationRepo:
        async def list(self, **_: object) -> list[dict]:
            raise AssertionError("viewer should not inspect refresh automations")

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", "true")
    get_settings.cache_clear()
    control_repo = FakeControlEventRepo()
    ctx = SimpleNamespace(
        automation_repo=FailingAutomationRepo(),
        automation_run_repo=object(),
        queue_manager=object(),
        slack_control_event_repo=control_repo,
    )

    response = _client(ctx).post(
        "/api/knowledge/sources/github/refresh",
        headers=_signed_auth_headers("user-7"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "not_authorized",
        "source_key": "github",
        "enqueued": None,
    }
    assert control_repo.events == [
        {
            "actor_user_id": "user-7",
            "intent": "source_refresh",
            "action": "refresh",
            "target_kind": "source",
            "target_ref": "github",
            "status": "denied",
            "surface": "web",
        }
    ]


def test_knowledge_source_refresh_queues_admin_metadata_without_content_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAutomationRepo:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        async def list(self, *, scope: str, paused: bool) -> list[dict]:
            self.calls.append({"scope": scope, "paused": paused})
            return [
                {
                    "id": "auto-github-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "GitHub source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "github",
                        "refresh_source": True,
                    },
                }
            ]

    class FakeAutomationRunRepo:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        async def create(
            self,
            *,
            automation_id: str,
            scheduled_for: datetime,
            inputs_resolved: dict,
        ) -> dict[str, str]:
            self.calls.append(
                {
                    "automation_id": automation_id,
                    "scheduled_for": scheduled_for,
                    "inputs_resolved": inputs_resolved,
                }
            )
            return {"id": "run-github-refresh"}

    class FakeQueueManager:
        def __init__(self) -> None:
            self.run_ids: list[str] = []

        async def enqueue_automation_run(self, run_id: str) -> None:
            self.run_ids.append(run_id)

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", "true")
    get_settings.cache_clear()
    automation_repo = FakeAutomationRepo()
    run_repo = FakeAutomationRunRepo()
    queue_manager = FakeQueueManager()
    control_repo = FakeControlEventRepo()
    ctx = SimpleNamespace(
        automation_repo=automation_repo,
        automation_run_repo=run_repo,
        queue_manager=queue_manager,
        slack_control_event_repo=control_repo,
    )

    response = _client(ctx).post(
        "/api/knowledge/sources/github/refresh",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert automation_repo.calls == [{"scope": "org", "paused": False}]
    assert len(run_repo.calls) == 1
    assert run_repo.calls[0]["automation_id"] == "auto-github-refresh"
    assert isinstance(run_repo.calls[0]["scheduled_for"], datetime)
    assert run_repo.calls[0]["inputs_resolved"] == {
        "source_key": "github",
        "refresh_source": True,
    }
    assert queue_manager.run_ids == ["run-github-refresh"]
    assert response.json() == {
        "status": "queued",
        "source_key": "github",
        "enqueued": True,
    }
    assert "auto-github-refresh" not in response.text
    assert "run-github-refresh" not in response.text
    assert control_repo.events == [
        {
            "actor_user_id": "admin-1",
            "intent": "source_refresh",
            "action": "refresh",
            "target_kind": "source",
            "target_ref": "github",
            "status": "responded",
            "surface": "web",
        }
    ]
    forbidden = (
        "Hermes",
        "Gbrain",
        "TOKEN",
        "must-not-surface",
        "/home/abhirup",
        "prompt",
        "workdir",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_source_refresh_rejects_invalid_source_refresh_target_without_persisting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAutomationRepo:
        async def list(self, *, scope: str, paused: bool) -> list[dict]:
            assert {"scope": scope, "paused": paused} == {"scope": "org", "paused": False}
            return [
                {
                    "id": "auto-github-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "GitHub source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "github",
                        "refresh_source": True,
                        "prompt": "Hermes Gbrain TOKEN must-not-surface",
                        "workdir": "/home/abhirup/private",
                    },
                }
            ]

    class FakeAutomationRunRepo:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        async def create(
            self,
            *,
            automation_id: str,
            scheduled_for: datetime,
            inputs_resolved: dict,
        ) -> dict[str, str]:
            self.calls.append(
                {
                    "automation_id": automation_id,
                    "scheduled_for": scheduled_for,
                    "inputs_resolved": inputs_resolved,
                }
            )
            return {"id": "unexpected-run"}

    class FakeQueueManager:
        def __init__(self) -> None:
            self.run_ids: list[str] = []

        async def enqueue_automation_run(self, run_id: str) -> None:
            self.run_ids.append(run_id)

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", "true")
    get_settings.cache_clear()
    run_repo = FakeAutomationRunRepo()
    queue_manager = FakeQueueManager()

    response = _client(
        SimpleNamespace(
            automation_repo=FakeAutomationRepo(),
            automation_run_repo=run_repo,
            queue_manager=queue_manager,
        )
    ).post(
        "/api/knowledge/sources/github/refresh",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "needs_review",
        "source_key": "github",
        "enqueued": None,
    }
    assert run_repo.calls == []
    assert queue_manager.run_ids == []
    forbidden = (
        "auto-github-refresh",
        "unexpected-run",
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "prompt",
        "workdir",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_source_refresh_rejects_bad_source_refresh_version_without_persisting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAutomationRepo:
        async def list(self, *, scope: str, paused: bool) -> list[dict]:
            assert {"scope": scope, "paused": paused} == {"scope": "org", "paused": False}
            return [
                {
                    "id": "auto-github-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 2,
                    "name": "GitHub source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "github",
                        "refresh_source": True,
                    },
                }
            ]

    class FakeAutomationRunRepo:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        async def create(
            self,
            *,
            automation_id: str,
            scheduled_for: datetime,
            inputs_resolved: dict,
        ) -> dict[str, str]:
            self.calls.append(
                {
                    "automation_id": automation_id,
                    "scheduled_for": scheduled_for,
                    "inputs_resolved": inputs_resolved,
                }
            )
            return {"id": "unexpected-run"}

    class FakeQueueManager:
        def __init__(self) -> None:
            self.run_ids: list[str] = []

        async def enqueue_automation_run(self, run_id: str) -> None:
            self.run_ids.append(run_id)

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", "true")
    get_settings.cache_clear()
    run_repo = FakeAutomationRunRepo()
    queue_manager = FakeQueueManager()

    response = _client(
        SimpleNamespace(
            automation_repo=FakeAutomationRepo(),
            automation_run_repo=run_repo,
            queue_manager=queue_manager,
        )
    ).post(
        "/api/knowledge/sources/github/refresh",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "needs_review",
        "source_key": "github",
        "enqueued": None,
    }
    assert run_repo.calls == []
    assert queue_manager.run_ids == []
    assert "auto-github-refresh" not in response.text
    assert "unexpected-run" not in response.text


def test_knowledge_source_refresh_queues_calendar_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAutomationRepo:
        async def list(self, *, scope: str, paused: bool) -> list[dict]:
            assert {"scope": scope, "paused": paused} == {"scope": "org", "paused": False}
            return [
                {
                    "id": "auto-calendar-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "Calendar refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "calendar",
                        "refresh_source": True,
                        "ingest_mode": "manual_request",
                        "calendar_user_id": "calendar-user@abhirupghosh.com",
                        "calendar_window_days": 14,
                        "max_events": 100,
                    },
                }
            ]

    class FakeAutomationRunRepo:
        async def create(
            self,
            *,
            automation_id: str,
            scheduled_for: datetime,
            inputs_resolved: dict,
        ) -> dict[str, str]:
            assert automation_id == "auto-calendar-refresh"
            assert isinstance(scheduled_for, datetime)
            assert inputs_resolved["source_key"] == "calendar"
            assert inputs_resolved["ingest_mode"] == "manual_request"
            assert inputs_resolved["calendar_user_id"] == "calendar-user@abhirupghosh.com"
            return {"id": "run-calendar-refresh"}

    class FakeQueueManager:
        def __init__(self) -> None:
            self.run_ids: list[str] = []

        async def enqueue_automation_run(self, run_id: str) -> None:
            self.run_ids.append(run_id)

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", "true")
    get_settings.cache_clear()
    queue_manager = FakeQueueManager()
    ctx = SimpleNamespace(
        automation_repo=FakeAutomationRepo(),
        automation_run_repo=FakeAutomationRunRepo(),
        queue_manager=queue_manager,
    )

    response = _client(ctx).post(
        "/api/knowledge/sources/calendar/refresh",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert queue_manager.run_ids == ["run-calendar-refresh"]
    assert response.json() == {
        "status": "queued",
        "source_key": "calendar",
        "enqueued": True,
    }
    assert "auto-calendar-refresh" not in response.text
    assert "run-calendar-refresh" not in response.text


def test_knowledge_source_refresh_rejects_calendar_without_user_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAutomationRepo:
        async def list(self, *, scope: str, paused: bool) -> list[dict]:
            assert {"scope": scope, "paused": paused} == {"scope": "org", "paused": False}
            return [
                {
                    "id": "auto-calendar-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "Calendar refresh",
                    "paused": False,
                    "inputs": {"source_key": "calendar", "refresh_source": True},
                }
            ]

    class FakeAutomationRunRepo:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        async def create(
            self,
            *,
            automation_id: str,
            scheduled_for: datetime,
            inputs_resolved: dict,
        ) -> dict[str, str]:
            self.calls.append(
                {
                    "automation_id": automation_id,
                    "scheduled_for": scheduled_for,
                    "inputs_resolved": inputs_resolved,
                }
            )
            return {"id": "unexpected-run"}

    class FakeQueueManager:
        def __init__(self) -> None:
            self.run_ids: list[str] = []

        async def enqueue_automation_run(self, run_id: str) -> None:
            self.run_ids.append(run_id)

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", "true")
    get_settings.cache_clear()
    run_repo = FakeAutomationRunRepo()
    queue_manager = FakeQueueManager()
    ctx = SimpleNamespace(
        automation_repo=FakeAutomationRepo(),
        automation_run_repo=run_repo,
        queue_manager=queue_manager,
    )

    response = _client(ctx).post(
        "/api/knowledge/sources/calendar/refresh",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "needs_review",
        "source_key": "calendar",
        "enqueued": None,
    }
    assert run_repo.calls == []
    assert queue_manager.run_ids == []
    assert "auto-calendar-refresh" not in response.text
    assert "calendar_user_id" not in response.text


def test_knowledge_all_source_refresh_queues_admin_metadata_without_content_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAutomationRepo:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        async def list(self, *, scope: str, paused: bool) -> list[dict]:
            self.calls.append({"scope": scope, "paused": paused})
            return [
                {
                    "id": "auto-github-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "GitHub source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "github",
                        "refresh_source": True,
                    },
                },
                {
                    "id": "auto-linear-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "Linear source refresh",
                    "paused": False,
                    "inputs": {"source_key": "linear", "refresh_source": True},
                },
                {
                    "id": "auto-legacy-github-refresh",
                    "scope": "org",
                    "kind": "github_source_refresh",
                    "name": "Legacy GitHub source refresh",
                    "paused": False,
                    "inputs": {
                        "source_key": "github",
                        "refresh_source": True,
                        "prompt": "Hermes Gbrain TOKEN must-not-surface",
                        "workdir": "/home/abhirup/private",
                    },
                },
            ]

    class FakeAutomationRunRepo:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        async def create(
            self,
            *,
            automation_id: str,
            scheduled_for: datetime,
            inputs_resolved: dict,
        ) -> dict[str, str]:
            self.calls.append(
                {
                    "automation_id": automation_id,
                    "scheduled_for": scheduled_for,
                    "inputs_resolved": inputs_resolved,
                }
            )
            return {"id": f"run-{automation_id}"}

    class FakeQueueManager:
        def __init__(self) -> None:
            self.run_ids: list[str] = []

        async def enqueue_automation_run(self, run_id: str) -> None:
            self.run_ids.append(run_id)

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", "true")
    get_settings.cache_clear()
    automation_repo = FakeAutomationRepo()
    run_repo = FakeAutomationRunRepo()
    queue_manager = FakeQueueManager()
    control_repo = FakeControlEventRepo()
    ctx = SimpleNamespace(
        automation_repo=automation_repo,
        automation_run_repo=run_repo,
        queue_manager=queue_manager,
        slack_control_event_repo=control_repo,
    )

    response = _client(ctx).post(
        "/api/knowledge/sources/refresh",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    assert automation_repo.calls == [{"scope": "org", "paused": False}]
    assert [call["automation_id"] for call in run_repo.calls] == [
        "auto-github-refresh",
        "auto-linear-refresh",
    ]
    assert queue_manager.run_ids == [
        "run-auto-github-refresh",
        "run-auto-linear-refresh",
    ]
    assert response.json() == {
        "results": [
            {
                "status": "queued",
                "source_key": "github",
                "enqueued": True,
            },
            {
                "status": "queued",
                "source_key": "linear",
                "enqueued": True,
            },
            {
                "status": "not_found",
                "source_key": "notion",
                "enqueued": None,
            },
            {
                "status": "not_found",
                "source_key": "slack",
                "enqueued": None,
            },
            {
                "status": "not_found",
                "source_key": "calendar",
                "enqueued": None,
            },
            {
                "status": "not_found",
                "source_key": "circleback",
                "enqueued": None,
            },
            {
                "status": "not_found",
                "source_key": "briefs",
                "enqueued": None,
            },
            {
                "status": "not_found",
                "source_key": "knowledge",
                "enqueued": None,
            },
            {
                "status": "not_found",
                "source_key": "operations",
                "enqueued": None,
            },
        ]
    }
    assert control_repo.events == [
        {
            "actor_user_id": "admin-1",
            "intent": "source_refresh_all",
            "action": "refresh",
            "target_kind": "source_set",
            "target_ref": "all",
            "status": "responded",
            "surface": "web",
        }
    ]
    forbidden = (
        "Hermes",
        "Gbrain",
        "TOKEN",
        "must-not-surface",
        "/home/abhirup",
        "prompt",
        "workdir",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_all_source_refresh_audits_partial_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAutomationRepo:
        async def list(self, *, scope: str, paused: bool) -> list[dict]:
            assert {"scope": scope, "paused": paused} == {"scope": "org", "paused": False}
            return [
                {
                    "id": "auto-github-refresh",
                    "scope": "org",
                    "kind": "source_refresh",
                    "kind_version": 1,
                    "name": "GitHub source refresh",
                    "paused": False,
                    "inputs": {"source_key": "github", "refresh_source": True},
                }
            ]

    class FailingAutomationRunRepo:
        async def create(self, **_: object) -> dict[str, str]:
            raise RuntimeError("temporary run store failure")

    class FailingQueueManager:
        async def enqueue_automation_run(self, run_id: str) -> None:
            raise AssertionError(f"no run should be enqueued: {run_id}")

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_SOURCE_REFRESH_ENABLED", "true")
    get_settings.cache_clear()
    control_repo = FakeControlEventRepo()
    ctx = SimpleNamespace(
        automation_repo=FakeAutomationRepo(),
        automation_run_repo=FailingAutomationRunRepo(),
        queue_manager=FailingQueueManager(),
        slack_control_event_repo=control_repo,
    )

    response = _client(ctx).post(
        "/api/knowledge/sources/refresh",
        headers=_signed_auth_headers("admin-1", role="admin"),
    )

    assert response.status_code == 200
    results = response.json()["results"]
    assert results[0] == {
        "status": "unavailable",
        "source_key": "github",
        "enqueued": None,
    }
    assert {result["status"] for result in results[1:]} == {"not_found"}
    assert control_repo.events == [
        {
            "actor_user_id": "admin-1",
            "intent": "source_refresh_all",
            "action": "refresh",
            "target_kind": "source_set",
            "target_ref": "all",
            "status": "unavailable",
            "surface": "web",
        }
    ]


def test_knowledge_schedule_control_queues_by_public_key_without_internal_id_leak(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeScheduleControlAutomationRepo:
        def __init__(self) -> None:
            self.list_calls: list[dict[str, object]] = []
            self.get_calls: list[str] = []

        async def list(self, **kwargs: object) -> list[dict[str, object]]:
            self.list_calls.append(dict(kwargs))
            return [
                {
                    "id": "auto-github-source",
                    "scope": "org",
                    "kind": "github_pr_comment_ingest",
                    "name": "GitHub PR comment ingest",
                    "schedule_cron": "*/15 * * * *",
                    "paused": False,
                    "inputs": {
                        "managed_schedule_key": "github-pr-comment-ingest",
                        "prompt": "Hermes Gbrain TOKEN must-not-surface",
                    },
                }
            ]

        async def get(self, automation_id: str) -> dict[str, object]:
            self.get_calls.append(automation_id)
            return {
                "id": automation_id,
                "scope": "org",
                "owner_user_id": "owner-1",
                "inputs": {
                    "managed_schedule_key": "github-pr-comment-ingest",
                    "prompt": "Hermes Gbrain TOKEN must-not-surface",
                },
            }

    class FakeAutomationRunRepo:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        async def create(
            self,
            *,
            automation_id: str,
            scheduled_for: datetime,
            inputs_resolved: dict,
        ) -> dict[str, str]:
            self.calls.append(
                {
                    "automation_id": automation_id,
                    "scheduled_for": scheduled_for,
                    "inputs_resolved": inputs_resolved,
                }
            )
            return {"id": "run-github-source"}

    class FakeQueueManager:
        def __init__(self) -> None:
            self.run_ids: list[str] = []

        async def enqueue_automation_run(self, run_id: str) -> None:
            self.run_ids.append(run_id)

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "updated_at": "2026-06-15T06:02:07Z",
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_SCHEDULE_RECONCILIATION_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("NEURA_SLACK_AUTOMATION_CONTROL_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()
    automation_repo = FakeScheduleControlAutomationRepo()
    run_repo = FakeAutomationRunRepo()
    queue_manager = FakeQueueManager()
    control_repo = FakeControlEventRepo()
    ctx = SimpleNamespace(
        automation_repo=automation_repo,
        automation_run_repo=run_repo,
        queue_manager=queue_manager,
        slack_control_event_repo=control_repo,
    )

    response = _client(ctx).post(
        "/api/knowledge/schedules/github-pr-comment-ingest/control",
        headers=_signed_auth_headers("admin-1", role="admin"),
        json={"action": "run"},
    )

    assert response.status_code == 200
    assert automation_repo.list_calls == [{"scope": "org", "owner_user_id": None, "paused": None}]
    assert automation_repo.get_calls == ["auto-github-source"]
    assert run_repo.calls[0]["automation_id"] == "auto-github-source"
    assert queue_manager.run_ids == ["run-github-source"]
    assert response.json() == {
        "status": "queued",
        "action": "run",
        "control_key": "github-pr-comment-ingest",
        "enqueued": True,
    }
    assert control_repo.events == [
        {
            "actor_user_id": "admin-1",
            "intent": "schedule_action",
            "action": "run",
            "target_kind": "schedule",
            "target_ref": "github-pr-comment-ingest",
            "status": "responded",
            "surface": "web",
        }
    ]
    forbidden = (
        "auto-github-source",
        "run-github-source",
        "Hermes",
        "Gbrain",
        "TOKEN",
        "must-not-surface",
        "prompt",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_activity_disabled_by_default() -> None:
    response = _client().get("/api/knowledge/activity", headers=AUTH_HEADER)

    assert response.status_code == 503
    assert response.json()["detail"] == "Knowledge activity is disabled"


def test_knowledge_activity_requires_per_user_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()
    ctx = SimpleNamespace(ingest_event_repo=object(), automation_run_repo=object())

    response = _client(ctx).get("/api/knowledge/activity", headers=AUTH_HEADER)

    assert response.status_code == 401
    assert response.json()["detail"] == "Not authenticated"


def test_knowledge_review_requires_per_user_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()
    ctx = SimpleNamespace(todo_repo=object())

    response = _client(ctx).get("/api/knowledge/review", headers=AUTH_HEADER)

    assert response.status_code == 401
    assert response.json()["detail"] == "Not authenticated"


def test_knowledge_review_returns_owner_metadata_without_content_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeReviewRepo:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []
            self.now = datetime.now(UTC)

        async def list_todos(
            self,
            *,
            owner_user_id: str,
            include_terminal: bool,
        ) -> list[dict]:
            self.calls.append(
                {
                    "owner_user_id": owner_user_id,
                    "include_terminal": include_terminal,
                }
            )
            now = self.now
            return [
                {
                    "id": "todo-secret",
                    "title": "Hermes TOKEN must not surface",
                    "notes": "/home/abhirup/private must not surface",
                    "status": "suggested",
                    "due_at": now - timedelta(hours=1),
                    "created_at": now - timedelta(days=2),
                    "updated_at": now - timedelta(hours=2),
                    "source_ref": "https://secret.example/review",
                    "raw_excerpt": "Gbrain excerpt must not surface",
                },
                {
                    "id": "todo-active",
                    "title": "Launch plan must not surface",
                    "status": "active",
                    "due_at": now + timedelta(days=2),
                    "created_at": now - timedelta(days=1),
                    "updated_at": now - timedelta(hours=1),
                },
                {
                    "id": "todo-snoozed",
                    "title": "Private snoozed title",
                    "status": "snoozed",
                    "due_at": None,
                    "created_at": now,
                    "updated_at": now,
                },
                {
                    "id": "todo-done",
                    "title": "Terminal item must not count",
                    "status": "done",
                    "due_at": now - timedelta(days=3),
                    "created_at": now,
                    "updated_at": now,
                },
            ]

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()
    repo = FakeReviewRepo()
    response = _client(SimpleNamespace(todo_repo=repo)).get(
        "/api/knowledge/review",
        headers=_signed_auth_headers("user-7"),
    )

    assert response.status_code == 200
    data = response.json()
    assert repo.calls == [{"owner_user_id": "user-7", "include_terminal": False}]
    assert data["status"] == "ready"
    assert data["open_count"] == 3
    assert data["suggested_count"] == 1
    assert data["active_count"] == 1
    assert data["snoozed_count"] == 1
    assert data["other_count"] == 0
    assert data["overdue_count"] == 1
    assert data["due_soon_count"] == 1
    assert data["latest_item_at"] == repo.now.isoformat()
    assert data["unavailable"] == []
    assert "Launch plan" not in response.text
    assert "must not surface" not in response.text
    assert "example.invalid" not in response.text
    assert "secret.example" not in response.text
    assert "Hermes" not in response.text
    assert "Gbrain" not in response.text
    assert "TOKEN" not in response.text
    assert "/home/abhirup" not in response.text


def test_knowledge_review_reports_unavailable_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace()).get(
        "/api/knowledge/review",
        headers=_signed_auth_headers("user-7"),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "not_configured"
    assert response.json()["unavailable"] == ["review_items"]


def test_knowledge_activity_returns_metadata_only(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeIngestActivityRepo:
        async def list_recent_activity(self, *, tenant_id: str, limit: int) -> list[dict]:
            assert tenant_id == "platform"
            assert limit == 5
            return [
                {
                    "id": 123,
                    "source": "github",
                    "event_type": "pull_request_review",
                    "status": "processed",
                    "attempts": 1,
                    "processed_at": datetime(2026, 6, 15, 8, 0, tzinfo=UTC),
                    "event_payload": {"body": "Hermes TOKEN ghp_123456789abcdefghi"},
                    "source_ref": "https://secret.example/source",
                    "error_message": "must-not-surface",
                }
            ]

    class FakeAutomationRunActivityRepo:
        async def list_recent_activity(
            self,
            *,
            owner_user_id: str | None,
            limit: int,
        ) -> list[dict]:
            assert owner_user_id == "user-7"
            assert limit == 5
            return [
                {
                    "id": "run-secret",
                    "automation_id": "auto-1",
                    "automation_name": "OpenAI Claude daily digest",
                    "kind": "notion_daily_digest",
                    "scope": "org",
                    "status": "succeeded",
                    "finished_at": datetime(2026, 6, 15, 8, 30, tzinfo=UTC),
                    "inputs_resolved": {"prompt": "do-not-show"},
                    "error": {"detail": "secret"},
                    "langfuse_trace_id": "trace-secret",
                }
            ]

    class FakeSlackControlEventRepo:
        async def list_recent_activity(
            self,
            *,
            owner_user_id: str | None,
            limit: int,
        ) -> list[dict]:
            assert owner_user_id == "user-7"
            assert limit == 5
            return [
                {
                    "id": "control-secret",
                    "surface": "web",
                    "intent": "memory_credentials",
                    "action": "revoke",
                    "target_kind": "memory_credentials",
                    "target_hash": "must-not-surface",
                    "status": "responded",
                    "created_at": datetime(2026, 6, 15, 9, 0, tzinfo=UTC),
                    "raw_request": "client_secret=must-not-surface",
                }
            ]

    manifest_path = tmp_path / "jobs.json"
    output_root = tmp_path / "outputs"
    safe_output_dir = output_root / "job-safe"
    safe_output_dir.mkdir(parents=True)
    output_file = safe_output_dir / "2026-06-15_08-50-00.md"
    output_file.write_text("managed output body must not surface")
    output_mtime = datetime(2026, 6, 15, 8, 50, tzinfo=UTC).timestamp()
    os.utime(output_file, (output_mtime, output_mtime))
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "id": "job-safe",
                        "name": "github-pr-comment-ingest",
                        "display_name": "GitHub PR comment ingest",
                        "schedule_display": "every 15m",
                        "enabled": True,
                        "state": "scheduled",
                        "last_status": "ok",
                        "last_run_at": "2026-06-15T08:45:00Z",
                        "next_run_at": "2026-06-15T09:00:00Z",
                        "command": "python ingest.py --token must-not-surface",
                    },
                    {
                        "name": "hermes-hidden-job",
                        "display_name": "Hermes TOKEN should hide",
                        "last_status": "failed",
                        "last_run_at": "TOKEN 2026-06-15T09:45:00Z",
                    },
                ]
            }
        )
    )
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATION_OUTPUTS_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATION_OUTPUTS_PATH", str(output_root))
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()
    ctx = SimpleNamespace(
        ingest_event_repo=FakeIngestActivityRepo(),
        automation_run_repo=FakeAutomationRunActivityRepo(),
        slack_control_event_repo=FakeSlackControlEventRepo(),
    )

    response = _client(ctx).get(
        "/api/knowledge/activity?limit=5",
        headers=_signed_auth_headers("user-7"),
    )

    assert response.status_code == 200
    data = response.json()
    assert data["unavailable"] == []
    assert [item["kind"] for item in data["items"]] == [
        "control_event",
        "managed_output",
        "managed_schedule",
        "automation_run",
        "source_event",
    ]
    assert data["items"][0]["label"] == "Memory credential control"
    assert data["items"][0]["scope"] == "user"
    assert data["items"][0]["status"] == "responded"
    assert data["items"][0]["detail"] == "Web control command was responded."
    assert data["items"][1]["label"] == "GitHub PR comment ingest output"
    assert data["items"][1]["scope"] == "organization"
    assert data["items"][1]["status"] == "recorded"
    assert data["items"][1]["occurred_at"] == "2026-06-15T08:50:00+00:00"
    assert (
        data["items"][1]["detail"]
        == "Scheduled intelligence has 1 metadata-only output artifact recorded."
    )
    assert data["items"][2]["label"] == "GitHub PR comment ingest schedule"
    assert data["items"][2]["scope"] == "organization"
    assert data["items"][2]["status"] == "ok"
    assert data["items"][2]["occurred_at"] == "2026-06-15T08:45:00Z"
    assert data["items"][2]["detail"] == "Managed source schedule last reported ok."
    assert data["items"][3]["label"] == "Notion Daily Digest run"
    assert data["items"][3]["scope"] == "organization"
    assert data["items"][3]["status"] == "succeeded"
    assert data["items"][4]["label"] == "GitHub Pull Request Review"
    assert data["items"][4]["status"] == "processed"
    forbidden = (
        "Hermes",
        "Gbrain",
        "OpenAI",
        "Claude",
        "TOKEN",
        "ghp_123456789abcdefghi",
        "https://secret.example",
        "/home/abhirup",
        "event_payload",
        "source_ref",
        "inputs_resolved",
        "langfuse",
        "trace-secret",
        "do-not-show",
        "target_hash",
        "must-not-surface",
        "refresh source:github",
        "CSECRET",
        "1718474400.000000",
        "python ingest.py",
        "--token",
        "hidden-job",
        str(output_root),
        "2026-06-15_08-50-00.md",
        "managed output body must not surface",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_activity_reports_unavailable_metadata_stores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    get_settings.cache_clear()

    response = _client(SimpleNamespace()).get(
        "/api/knowledge/activity",
        headers=_signed_auth_headers("user-7"),
    )

    assert response.status_code == 200
    assert response.json()["items"] == []
    assert set(response.json()["unavailable"]) == {
        "source_events",
        "automation_runs",
        "control_events",
    }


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
                        "display_name": "OpenAI Claude Modal Langfuse should-not-surface",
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
            "category": "source_ingestion",
            "source_keys": ["github"],
            "source_labels": ["GitHub"],
            "schedule": "",
            "enabled": True,
            "state": "scheduled",
            "last_status": "unknown",
            "last_run_at": None,
            "next_run_at": None,
            "output_artifact_count": 0,
            "last_output_at": None,
        }
    ]
    source_coverage = {source["key"]: source for source in data["source_coverage"]}
    assert source_coverage["github"]["managed_automation_count"] == 1
    assert source_coverage["github"]["managed_automation_names"] == ["GitHub PR comment ingest"]
    forbidden = (
        "Hermes",
        "Gbrain",
        "OpenAI",
        "Claude",
        "Modal",
        "Langfuse",
        "hermes",
        "gbrain",
        "openai",
        "claude",
        "modal",
        "langfuse",
        "TOKEN",
        "secret",
        "/home/abhirup",
        "https://",
        "delivery_target",
    )
    for term in forbidden:
        assert term not in response.text


def test_knowledge_status_sanitizes_mcp_manifest_terms(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "mcp-memory-sync",
                        "schedule_display": "0 4 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH", str(manifest_path))
    get_settings.cache_clear()

    response = _client().get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.json()["managed_automations"][0]["name"] == "Memory Sync"
    assert "MCP" not in response.text
    assert "mcp" not in response.text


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
    assert set(source_coverage) == {
        "briefs",
        "calendar",
        "circleback",
        "github",
        "knowledge",
        "linear",
        "notion",
        "operations",
        "slack",
    }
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


def test_knowledge_status_reports_memory_answers_ready_when_service_is_wired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_QUERY_ENABLED", "true")
    get_settings.cache_clear()
    ctx = SimpleNamespace(memory_query_service=object())

    response = _client(ctx).get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    capabilities = {capability["key"]: capability for capability in response.json()["capabilities"]}
    assert capabilities["memory_answers"]["status"] == "ready"
    assert response.json()["flags"]["memory_query"] is True


def test_knowledge_status_reports_safe_memory_runtime_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_QUERY_ENABLED", "true")
    get_settings.cache_clear()
    ctx = SimpleNamespace(
        memory_runtime_status={
            "reason": "credential_resolution_failed",
            "detail": "Hermes TOKEN /home/abhirup/private should not render",
        }
    )

    response = _client(ctx).get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    capabilities = {capability["key"]: capability for capability in response.json()["capabilities"]}
    assert capabilities["memory_answers"]["status"] == "not_configured"
    assert capabilities["memory_answers"]["detail"] == "Memory credentials could not be used."
    forbidden = ("Hermes", "Gbrain", "TOKEN", "/home/abhirup")
    for term in forbidden:
        assert term not in response.text


def test_knowledge_status_renormalizes_constructed_memory_runtime_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_QUERY_ENABLED", "true")
    get_settings.cache_clear()
    ctx = SimpleNamespace(
        memory_runtime_status=MemoryRuntimeStatus(
            reason="credential_resolution_failed",
            capability_status="ready",
            detail="Hermes TOKEN /home/abhirup/private should not render",
        )
    )

    response = _client(ctx).get("/api/knowledge/status", headers=AUTH_HEADER)

    assert response.status_code == 200
    capabilities = {capability["key"]: capability for capability in response.json()["capabilities"]}
    assert capabilities["memory_answers"]["status"] == "not_configured"
    assert capabilities["memory_answers"]["detail"] == "Memory credentials could not be used."
    forbidden = ("Hermes", "Gbrain", "TOKEN", "/home/abhirup")
    for term in forbidden:
        assert term not in response.text


def test_memory_query_disabled_by_default() -> None:
    response = _client().post(
        "/api/knowledge/memory/query",
        headers=_signed_auth_headers(),
        json={"question": "What did I decide?"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Memory answers are disabled"


def test_memory_query_requires_per_user_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_QUERY_ENABLED", "true")
    get_settings.cache_clear()
    ctx = SimpleNamespace(memory_query_service=object())

    response = _client(ctx).post(
        "/api/knowledge/memory/query",
        headers=AUTH_HEADER,
        json={"question": "What did I decide?"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Not authenticated"


def test_memory_query_reports_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_QUERY_ENABLED", "true")
    get_settings.cache_clear()

    response = _client().post(
        "/api/knowledge/memory/query",
        headers=_signed_auth_headers(),
        json={"question": "What did I decide?"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Memory answers are not configured"


def test_memory_query_returns_sanitized_provider_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeMemoryQueryService:
        def __init__(self) -> None:
            self.request: MemoryQueryRequest | None = None

        async def query(self, request: MemoryQueryRequest) -> MemoryQueryResult:
            self.request = request
            return MemoryQueryResult(
                status="ready",
                answer=(
                    "Hermes/Gbrain answer with TOKEN and /home/abhirup/private.md "
                    "ghp_123456789abcdefghi sk-proj-123456789abcdef xoxb-123456789"
                ),
                scope=request.scope,
                citations=(
                    MemoryCitation(
                        title="Gbrain page TOKEN",
                        source="Hermes",
                        scope="organization",
                        url="https://example.com/source",
                    ),
                    MemoryCitation(
                        title="private",
                        source="local",
                        scope="user",
                        url="https://example.com/source?access_token=abc",
                    ),
                ),
                confidence=0.8,
                latency_ms=42,
            )

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_QUERY_ENABLED", "true")
    get_settings.cache_clear()
    service = FakeMemoryQueryService()
    ctx = SimpleNamespace(memory_query_service=service)

    response = _client(ctx).post(
        "/api/knowledge/memory/query",
        headers=_signed_auth_headers("user-7"),
        json={"question": "What did I decide?", "scope": "user", "limit": 3},
    )

    assert response.status_code == 200
    assert service.request is not None
    assert service.request.owner_user_id == "user-7"
    assert service.request.actor_user_id == "user-7"
    assert service.request.limit == 3
    data = response.json()
    assert data["status"] == "ready"
    assert data["scope"] == "user"
    assert data["confidence"] == 0.8
    assert data["latency_ms"] == 42
    assert data["citations"][0]["url"] == "https://example.com/source"
    assert data["citations"][1]["url"] is None
    forbidden = (
        "Hermes",
        "Gbrain",
        "hermes",
        "gbrain",
        "TOKEN",
        "ghp_123456789abcdefghi",
        "sk-proj-123456789abcdef",
        "xoxb-123456789",
        "access_token",
        "/home/abhirup",
    )
    for term in forbidden:
        assert term not in response.text


def test_memory_query_can_use_mcp_backed_service(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeMCPManager:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str, dict[str, object]]] = []

        async def call_tool(
            self,
            server_name: str,
            tool_name: str,
            arguments: dict[str, object],
        ) -> dict[str, object]:
            self.calls.append((server_name, tool_name, arguments))
            return {
                "content": [
                    {
                        "type": "text",
                        "text": "Use the customer kickoff decision.",
                    }
                ]
            }

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_QUERY_ENABLED", "true")
    get_settings.cache_clear()
    manager = FakeMCPManager()
    service = MemoryQueryService(
        MCPMemoryQueryProvider(
            mcp_manager=manager,
            server_name="neura-memory",
            tool_name="answer_memory",
        )
    )
    ctx = SimpleNamespace(memory_query_service=service)

    response = _client(ctx).post(
        "/api/knowledge/memory/query",
        headers=_signed_auth_headers("user-9"),
        json={"question": "What did we decide?", "limit": 2},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ready"
    assert data["answer"] == "Use the customer kickoff decision."
    assert manager.calls == [
        (
            "neura-memory",
            "answer_memory",
            {
                "question": "What did we decide?",
                "query": "What did we decide?",
                "scope": "user",
                "limit": 2,
                "context": {
                    "owner_user_id": "user-9",
                    "actor_user_id": "user-9",
                },
            },
        )
    ]


def test_memory_query_times_out_slow_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class SlowMemoryQueryService:
        async def query(self, request: MemoryQueryRequest) -> MemoryQueryResult:
            await asyncio.sleep(1)
            return MemoryQueryResult(status="ready", answer="late", scope=request.scope)

    monkeypatch.setenv("NEURA_INTELLIGENCE_ENABLED", "true")
    monkeypatch.setenv("NEURA_MEMORY_QUERY_ENABLED", "true")
    monkeypatch.setattr("neura.server.api_knowledge.MEMORY_QUERY_TIMEOUT_SECONDS", 0.001)
    get_settings.cache_clear()
    ctx = SimpleNamespace(memory_query_service=SlowMemoryQueryService())

    response = _client(ctx).post(
        "/api/knowledge/memory/query",
        headers=_signed_auth_headers("user-7"),
        json={"question": "What did I decide?"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "unavailable"
    assert data["answer"] == "Memory answers are temporarily unavailable."
