"""Isolated REST app; disposable identities, no external auth or native operations."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from neura.server import api_employee_sessions as api
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.mcp_auth import SCOPE_KEY_AUTH, current_scope, current_scope_var
from neura.sessions.models import SessionRecord, SnapshotMetadata
from neura.sessions.security import SnapshotError
from neura.sessions.service import SessionServiceError

ACTOR = "11111111-1111-4111-8111-111111111111"
ROW_ID = "22222222-2222-4222-8222-222222222222"
BASE = "/api/employee/sessions"


def record():
    now = datetime(2026, 10, 7, tzinfo=UTC)
    return SessionRecord(
        id=ROW_ID,
        owner_user_id=ACTOR,
        snapshot_id="a" * 64,
        created_at=now,
        metadata=SnapshotMetadata(
            provider="devin",
            external_session_id="a" * 32,
            provider_version="synthetic-v1",
            captured_at=now,
            complete=True,
            source_hostname="synthetic-host",
            source_active=False,
        ),
    )


@pytest.fixture
def service():
    mock = AsyncMock()
    mock.upload.return_value = record()
    mock.get_session.return_value = record()
    mock.list_sessions.return_value = {"sessions": [record()], "next_cursor": None}
    mock.pull.return_value = {"record": record(), "snapshot": {"artifacts": []}, "provenance": {}}
    mock.prepare.return_value = {"mode": "same_hosted", "requires_recipient_authorization": True}
    return mock


def client(service, monkeypatch, *, with_user=True, authenticated=ACTOR, unverified=False):
    app = FastAPI()
    app.include_router(api.employee_sessions_router)
    app.state.ctx = SimpleNamespace(employee_sessions_service=service)

    async def auth(request: Request):
        if with_user:
            request.state.user = SimpleNamespace(id=ACTOR, is_active=True, auth_user_id=None)
        request.state.identity_link_unverified = unverified
        return authenticated

    app.dependency_overrides[api_auth_dependency] = auth
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    monkeypatch.setattr(api, "verify_api_token", lambda value: value == "shared-fixture")
    return TestClient(app)


def test_upload_request_exact_snapshot_and_metadata_response(service, monkeypatch):
    http = client(service, monkeypatch)
    payload = record().metadata.model_dump(mode="json") | {"artifacts": []}
    response = http.post(BASE + "/snapshots", json=payload)
    assert response.status_code == 200
    assert response.json()["owner_user_id"] == ACTOR and "artifacts" not in response.text
    service.upload.assert_awaited_once_with(ACTOR, payload)


def test_discovery_get_pull_prepare_shapes_and_service_subject(service, monkeypatch):
    http = client(service, monkeypatch)
    response = http.get(BASE, params={"provider": "devin", "owner_user_id": ACTOR, "limit": 2})
    assert response.status_code == 200 and "artifacts" not in response.text
    service.list_sessions.assert_awaited_once_with(
        ACTOR, provider="devin", owner_user_id=ACTOR, limit=2
    )
    assert http.get(BASE + "/" + ROW_ID).json()["id"] == ROW_ID
    service.get_session.assert_awaited_once_with(ACTOR, ROW_ID)
    assert "snapshot" in http.post(BASE + "/" + ROW_ID + "/pull").json()
    service.pull.assert_awaited_once_with(ACTOR, ROW_ID)
    assert http.post(BASE + "/" + ROW_ID + "/prepare").json()["mode"] == "same_hosted"
    service.prepare.assert_awaited_once_with(ACTOR, ROW_ID)


@pytest.mark.parametrize(
    "options",
    [
        {"with_user": False},
        {"authenticated": "different-subject"},
        {"unverified": True},
    ],
)
def test_missing_mismatched_or_unsigned_adopted_identity_rejected(service, monkeypatch, options):
    response = client(service, monkeypatch, **options).get(BASE)
    assert response.status_code == 403
    service.list_sessions.assert_not_called()


@pytest.mark.parametrize("scheme", ["Bearer", "BEARER", "bEaReR"])
def test_shared_service_token_rejected_even_with_forwarded_company_user(
    service, monkeypatch, scheme
):
    response = client(service, monkeypatch, authenticated="shared-fixture").post(
        BASE + "/" + ROW_ID + "/pull",
        headers={
            "Authorization": f"{scheme} shared-fixture",
            "X-User-Id": ACTOR,
            "X-User-Role": "admin",
        },
    )
    assert response.status_code == 403
    service.pull.assert_not_called()


@pytest.mark.parametrize("query", ["limit=no", "limit=1&limit=2", "owner_user_id=x&unexpected=y"])
def test_unknown_duplicate_or_invalid_filters_denied_before_service(service, monkeypatch, query):
    response = client(service, monkeypatch).get(BASE + "?" + query)
    assert response.status_code == 422
    service.list_sessions.assert_not_called()


@pytest.mark.parametrize(
    "body,headers,status",
    [
        (b"{}", {"Content-Type": "text/plain"}, 415),
        (b"{}", {"Content-Type": "application/json", "Content-Encoding": "gzip"}, 415),
        (b"{}", {"Content-Type": "application/json", "Content-Length": "-1"}, 400),
        (b"{}", {"Content-Type": "application/json", "Content-Length": "invalid"}, 400),
        (
            b'{"secret":"disposable-marker","secret":"other"}',
            {"Content-Type": "application/json"},
            422,
        ),
        (b"[1,2]", {"Content-Type": "application/json"}, 422),
        (b"\xff", {"Content-Type": "application/json"}, 422),
    ],
)
def test_invalid_snapshot_bodies_safe_no_input_echo(service, monkeypatch, body, headers, status):
    response = client(service, monkeypatch).post(BASE + "/snapshots", content=body, headers=headers)
    assert response.status_code == status and "disposable-marker" not in response.text
    service.upload.assert_not_called()


def test_declared_and_chunked_body_limits_before_json_and_base64_decode(service, monkeypatch):
    monkeypatch.setattr(api, "MAX_REQUEST_BYTES", 64)
    http = client(service, monkeypatch)
    for content, headers in [
        (b"{}", {"Content-Type": "application/json", "Content-Length": "65"}),
        (iter([b"x" * 32, b"y" * 32, b"z" * 32]), {"Content-Type": "application/json"}),
    ]:
        response = http.post(BASE + "/snapshots", content=content, headers=headers)
        assert response.status_code == 413
    service.upload.assert_not_called()


@pytest.mark.parametrize(
    "error,status",
    [
        (SessionServiceError("employee_required"), 403),
        (SessionServiceError("not_found"), 404),
        (SnapshotError("integrity_mismatch"), 409),
        (SnapshotError("payload_too_large"), 413),
        (SnapshotError("encryption_unavailable"), 503),
        (SnapshotError("secret_detected"), 422),
        (ValueError("sensitive-disposable-marker"), 503),
    ],
)
def test_constant_safe_errors_never_raw_exception_inputs(service, monkeypatch, error, status):
    service.upload.side_effect = error
    response = client(service, monkeypatch).post(BASE + "/snapshots", json={})
    assert response.status_code == status and "sensitive-disposable-marker" not in response.text


def test_missing_service_fails_closed(monkeypatch):
    assert client(None, monkeypatch).get(BASE).status_code == 503


async def test_rest_scope_bound_to_authenticated_actor_and_restored_after_error():
    original = {SCOPE_KEY_AUTH: {"kind": "shared"}}
    token = current_scope_var.set(original)

    async def operation():
        assert current_scope()[SCOPE_KEY_AUTH] == {"kind": "user", "user_id": ACTOR}
        return UUID(ACTOR)

    try:
        assert await api._invoke(ACTOR, operation) == UUID(ACTOR)
        assert current_scope() is original
    finally:
        current_scope_var.reset(token)
