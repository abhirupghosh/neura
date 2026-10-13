"""Isolated REST app; disposable identities, no external auth or native operations."""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from neura.server import api_employee_sessions as api
from neura.server.api_auth import api_auth_dependency, employee_sessions_rate_limit_dependency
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
    app.dependency_overrides[employee_sessions_rate_limit_dependency] = lambda: None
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
    # No Neura-Session-Wire header: a pre-version-two client, served wire 1, and no
    # Neura-Session-Features header: never offered child-shaped rows.
    service.list_sessions.assert_awaited_once_with(
        ACTOR, provider="devin", owner_user_id=ACTOR, limit=2, wire=1, child_capable=False
    )
    assert http.get(BASE + "/" + ROW_ID).json()["id"] == ROW_ID
    service.get_session.assert_awaited_once_with(ACTOR, ROW_ID, wire=1, child_capable=False)
    assert "snapshot" in http.post(BASE + "/" + ROW_ID + "/pull").json()
    service.pull.assert_awaited_once_with(ACTOR, ROW_ID, wire=1, child_capable=False)
    assert http.post(BASE + "/" + ROW_ID + "/prepare").json()["mode"] == "same_hosted"
    service.prepare.assert_awaited_once_with(ACTOR, ROW_ID, wire=1, child_capable=False)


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


def test_upload_openapi_resolves_every_local_reference(service, monkeypatch):
    document = client(service, monkeypatch).app.openapi()
    schema = document["paths"][BASE + "/snapshots"]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]

    def resolve(value):
        if isinstance(value, dict):
            if "$ref" in value:
                reference = value["$ref"]
                assert reference.startswith("#/")
                target = document
                for token in reference[2:].split("/"):
                    target = target[token.replace("~1", "/").replace("~0", "~")]
                resolve(target)
            for item in value.values():
                resolve(item)
        elif isinstance(value, list):
            for item in value:
                resolve(item)

    resolve(schema)
    assert {"provider", "external_session_id", "artifacts"} <= set(schema["required"])


def body_request(app, body):
    sent = False

    async def receive():
        nonlocal sent
        assert not sent
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": BASE + "/snapshots",
            "app": app,
            "headers": [(b"content-type", b"application/json")],
        },
        receive,
    )


async def test_streamed_body_json_decoded_off_loop_with_duplicate_rejection(monkeypatch):
    loop_thread = threading.get_ident()
    loads = json.loads
    calls = 0

    def checked(*args, **kwargs):
        nonlocal calls
        assert threading.get_ident() != loop_thread
        calls += 1
        return loads(*args, **kwargs)

    monkeypatch.setattr(api.json, "loads", checked)
    app = FastAPI()
    assert await api._snapshot_body(body_request(app, b'{"artifacts": []}')) == {"artifacts": []}
    for body in (
        b'{"provider": "claude", "provider": "codex"}',
        b'{"git": {"dirty": true, "dirty": false}}',
    ):
        with pytest.raises(api.HTTPException) as error:
            await api._snapshot_body(body_request(app, body))
        assert error.value.status_code == 422
        assert error.value.detail == "Invalid session snapshot JSON."
    assert calls == 3


async def test_body_decode_limits_and_cancelled_worker_backpressure(monkeypatch):
    started = threading.Event()
    release = threading.Event()
    calls = 0
    lock = threading.Lock()
    loads = json.loads

    def blocked(*args, **kwargs):
        nonlocal calls
        with lock:
            calls += 1
            if calls == 2:
                started.set()
        assert release.wait(2)
        return loads(*args, **kwargs)

    monkeypatch.setattr(api.json, "loads", blocked)
    app = FastAPI()
    tasks = [asyncio.create_task(api._snapshot_body(body_request(app, b"{}"))) for _ in range(2)]
    try:
        assert await asyncio.to_thread(started.wait, 1)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        queued = asyncio.create_task(api._snapshot_body(body_request(app, b"{}")))
        tasks.append(queued)
        await asyncio.sleep(0.05)
        assert calls == 2 and not queued.done()
        monkeypatch.setattr(api, "MAX_REQUEST_BYTES", 1)
        with pytest.raises(api.HTTPException) as error:
            await api._snapshot_body(body_request(app, b"{}"))
        assert error.value.status_code == 413
        assert calls == 2
        release.set()
        assert await queued == {}
        assert calls == 3
    finally:
        release.set()
        await asyncio.gather(*tasks, return_exceptions=True)


UPLOAD_ID = "33333333-3333-4333-8333-333333333333"
V2_ROUTES = [
    ("/v2/uploads", "begin_upload"),
    (f"/v2/uploads/{UPLOAD_ID}/artifacts/0/presign", "presign_artifact_upload"),
    (f"/v2/uploads/{UPLOAD_ID}/artifacts/0/complete", "complete_artifact"),
    (f"/v2/uploads/{UPLOAD_ID}/finalize", "request_finalize"),
    (f"/v2/{ROW_ID}/pull", "pull_objects"),
    (f"/v2/{ROW_ID}/artifacts/0/download", "presign_artifact_download"),
]


@pytest.mark.parametrize("route,method", V2_ROUTES)
def test_object_transport_routes_reject_shared_token(service, monkeypatch, route, method):
    response = client(service, monkeypatch, authenticated="shared-fixture").post(
        BASE + route,
        json={},
        headers={"Authorization": "Bearer shared-fixture", "X-User-Id": ACTOR},
    )
    assert response.status_code == 403
    getattr(service, method).assert_not_called()


@pytest.mark.parametrize("route,method", V2_ROUTES)
def test_object_transport_routes_reject_unverified_identity(service, monkeypatch, route, method):
    response = client(service, monkeypatch, unverified=True).post(BASE + route, json={})
    assert response.status_code in {401, 403}
    getattr(service, method).assert_not_called()


@pytest.mark.parametrize("route,method", V2_ROUTES)
def test_object_transport_routes_pass_authenticated_actor(service, monkeypatch, route, method):
    getattr(service, method).return_value = {"ok": True}
    if method == "request_finalize":
        service.request_finalize.return_value = {
            "status": "finalized",
            "upload_id": UPLOAD_ID,
            "record": record(),
        }
    response = client(service, monkeypatch).post(BASE + route, json={})
    assert response.status_code == 200
    assert getattr(service, method).call_args.args[0] == ACTOR


def test_finalize_returns_202_while_finalizing_and_status_is_get(service, monkeypatch):
    http = client(service, monkeypatch)
    service.request_finalize.return_value = {"status": "finalizing", "upload_id": UPLOAD_ID}
    response = http.post(BASE + f"/v2/uploads/{UPLOAD_ID}/finalize")
    assert response.status_code == 202
    assert response.json() == {"status": "finalizing", "upload_id": UPLOAD_ID}
    service.finalize_status.return_value = {"status": "failed", "upload_id": UPLOAD_ID}
    polled = http.get(BASE + f"/v2/uploads/{UPLOAD_ID}/finalize")
    assert polled.status_code == 200 and polled.json()["status"] == "failed"
    assert service.finalize_status.call_args.args == (ACTOR, UPLOAD_ID)


def test_finalize_status_rejects_shared_token(service, monkeypatch):
    response = client(service, monkeypatch, authenticated="shared-fixture").get(
        BASE + f"/v2/uploads/{UPLOAD_ID}/finalize",
        headers={"Authorization": "Bearer shared-fixture", "X-User-Id": ACTOR},
    )
    assert response.status_code == 403
    service.finalize_status.assert_not_called()


def test_object_artifact_index_must_be_decimal(service, monkeypatch):
    http = client(service, monkeypatch)
    for bad in ("-1", "x", "99999"):
        response = http.post(BASE + f"/v2/{ROW_ID}/artifacts/{bad}/download")
        assert response.status_code in {404, 422}
    service.presign_artifact_download.assert_not_called()


def test_v1_pull_of_object_snapshot_is_explicit_409(service, monkeypatch):
    service.pull.side_effect = SessionServiceError("transport_upgrade_required")
    response = client(service, monkeypatch).post(BASE + f"/{ROW_ID}/pull")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "transport_upgrade_required"


def test_manifest_body_is_bounded(service, monkeypatch):
    response = client(service, monkeypatch).post(
        BASE + "/v2/uploads",
        content=b"{" + b" " * (api.MAX_MANIFEST_BYTES + 1) + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413
    service.begin_upload.assert_not_called()
