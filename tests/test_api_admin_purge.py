"""Tests for admin purge API routes."""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.admin.purge import PurgeImpactSummary, PurgeTargetUser
from neura.server.api import api_router
from neura.server.api_auth import get_rate_limiter


@dataclass
class MockUser:
    id: str = "admin-1"
    role: str = "admin"
    is_active: bool = True


class FakePurgeService:
    def __init__(self) -> None:
        self.preview_calls: list[dict] = []
        self.execute_calls: list[dict] = []
        self.target_user = PurgeTargetUser(
            id="user-1",
            email="ephemeral@abhirupghosh.com",
            name="Ephemeral User",
            role="viewer",
        )
        self.impact = PurgeImpactSummary(
            entity_count=2,
            edge_count=3,
            audit_count=5,
            projection_count=7,
            embedding_count=0,
            redaction_count=1,
        )

    async def preview(self, **kwargs):
        from neura.admin.purge import PurgePreviewResult

        self.preview_calls.append(kwargs)
        return PurgePreviewResult(
            target_user=self.target_user,
            mode=kwargs["mode"],
            impact=self.impact,
        )

    async def execute(self, **kwargs):
        from neura.admin.purge import PurgeExecuteResult

        self.execute_calls.append(kwargs)
        return PurgeExecuteResult(
            redaction_id="redaction-1",
            redaction_ref="[REDACTED:redaction-1]",
            target_user=self.target_user,
            mode=kwargs["mode"],
            impact=self.impact,
        )


@pytest.fixture(autouse=True)
def _mock_auth() -> None:
    get_rate_limiter().reset()
    with patch("neura.server.api_auth._get_api_auth_token", return_value="test-api-token"):
        yield


def _client(
    *,
    role: str = "admin",
    is_active: bool = True,
    require_auth: bool = False,
) -> tuple[TestClient, FakePurgeService]:
    service = FakePurgeService()
    app = FastAPI()
    app.state.ctx = SimpleNamespace(admin_purge_service=service)
    app.include_router(api_router)

    if not require_auth:

        class InjectUserMiddleware(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                request.state.user = MockUser(role=role, is_active=is_active)
                request.state.tenant_id = "tenant-from-state"
                return await call_next(request)

        app.add_middleware(InjectUserMiddleware)

    headers = None if require_auth else {"Authorization": "Bearer test-api-token"}
    client = TestClient(app, headers=headers)
    return client, service


def test_preview_endpoint_returns_impact_counts() -> None:
    client, service = _client()

    response = client.post(
        "/api/admin/purge/preview",
        json={
            "user_id": "ephemeral@abhirupghosh.com",
            "mode": "crypto_shred",
            "legal_basis": "internal_test",
            "legal_basis_text": "test purge from E2E",
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["target_user"]["email"] == "ephemeral@abhirupghosh.com"
    assert data["impact"]["entity_count"] == 2
    assert data["impact"]["edge_count"] == 3
    assert data["impact"]["audit_count"] == 5
    assert data["impact"]["projection_count"] == 7
    assert data["impact"]["embedding_count"] == 0
    assert data["safe_to_preview"] is True
    assert service.preview_calls == [
        {
            "tenant_id": "tenant-from-state",
            "user_id": "ephemeral@abhirupghosh.com",
            "mode": "crypto_shred",
        }
    ]
    assert service.execute_calls == []


def test_preview_uses_request_tenant_over_query_override() -> None:
    client, service = _client()

    response = client.post(
        "/api/admin/purge/preview?tenant_id=attacker-tenant",
        json={"user_id": "user-1", "mode": "both"},
    )

    assert response.status_code == 200
    assert service.preview_calls[0]["tenant_id"] == "tenant-from-state"


def test_execute_endpoint_passes_double_confirm_fields_to_service() -> None:
    client, service = _client()

    response = client.post(
        "/api/admin/purge/execute",
        json={
            "user_id": "user-1",
            "mode": "both",
            "confirm_email": "ephemeral@abhirupghosh.com",
            "admin_password": "not-printed",
            "legal_basis": "gdpr_erasure_request",
            "legal_basis_text": "user requested erasure",
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["redaction_id"] == "redaction-1"
    assert data["redaction_ref"] == "[REDACTED:redaction-1]"
    assert service.execute_calls[0]["tenant_id"] == "tenant-from-state"
    assert service.execute_calls[0]["confirm_email"] == "ephemeral@abhirupghosh.com"
    assert service.execute_calls[0]["admin_user_id"] == "admin-1"
    assert service.execute_calls[0]["legal_basis"] == "gdpr_erasure_request"


def test_preview_requires_admin_role() -> None:
    client, _service = _client(role="viewer")

    response = client.post(
        "/api/admin/purge/preview",
        json={"user_id": "user-1", "mode": "both"},
    )

    assert response.status_code == 403


def test_preview_rejects_inactive_admin() -> None:
    client, _service = _client(is_active=False)

    response = client.post(
        "/api/admin/purge/preview",
        json={"user_id": "user-1", "mode": "both"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Admin account is inactive"


def test_preview_requires_api_auth_when_configured() -> None:
    client, _service = _client(require_auth=True)

    with patch("neura.server.api_auth._get_api_auth_token", return_value="test-api-token"):
        response = client.post(
            "/api/admin/purge/preview",
            json={"user_id": "user-1", "mode": "both"},
        )

    assert response.status_code == 401


def test_preview_rejects_forged_proxy_headers_when_api_auth_unconfigured() -> None:
    client, _service = _client(require_auth=True)
    user_id = "admin-1"
    forged_signature = hmac.new(b"no-auth-token", user_id.encode(), "sha256").hexdigest()

    with patch("neura.server.api_auth._get_api_auth_token", return_value=""):
        response = client.post(
            "/api/admin/purge/preview",
            headers={
                "x-user-id": user_id,
                "x-user-id-signature": forged_signature,
                "x-user-role": "admin",
            },
            json={"user_id": "user-1", "mode": "both"},
        )

    assert response.status_code == 401
