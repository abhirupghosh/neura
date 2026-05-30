"""Tests for the per-user Codex credential API (Project 015 P2 / NEURA-639).

TestClient-driven, with ``api_auth_dependency`` / ``rate_limit_dependency``
overridden and ``request.state.user`` injected via middleware (mirrors
``tests/test_api_github_app.py``). The credential repo is a small fake;
``auth_store`` is patched to avoid real crypto/DB so these tests stay unit
fast and focused on the route contract (consent gate, identity gate, error
mapping, secrets-free responses).
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.errors import CodexAuthError
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.api_codex_credentials import codex_credentials_router


@dataclass
class MockUser:
    id: str = "user-1"
    role: str = "member"
    is_active: bool = True


def _client(*, with_user: bool = True, repo: Any = None) -> TestClient:
    app = FastAPI()
    app.include_router(codex_credentials_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.state.ctx = SimpleNamespace(user_codex_auth_repo=repo or object())

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            if with_user:
                request.state.user = MockUser()
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    return TestClient(app)


_VALID_BODY = {
    "auth_json": {
        "auth_mode": "chatgpt",
        "tokens": {
            "access_token": "a",
            "refresh_token": "r",
            "account_id": "acct-1",
        },
    },
    "consent": True,
}


def test_connect_requires_consent() -> None:
    client = _client()
    body = dict(_VALID_BODY, consent=False)
    resp = client.post("/api/codex/credentials", json=body)
    assert resp.status_code == 400
    assert "consent" in resp.json()["detail"].lower()


def test_connect_requires_user_identity() -> None:
    # Shared-token call (no request.state.user) must be rejected.
    client = _client(with_user=False)
    resp = client.post("/api/codex/credentials", json=_VALID_BODY)
    assert resp.status_code == 401


def test_connect_happy_path_returns_secretless_status() -> None:
    client = _client()
    status = {"connected": True, "account_id": "acct-1", "last_refresh": None, "updated_at": None}
    with patch(
        "neura.server.api_codex_credentials.auth_store.store_auth",
        new=AsyncMock(return_value=status),
    ) as mock_store:
        resp = client.post("/api/codex/credentials", json=_VALID_BODY)
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["connected"] is True
    assert payload["account_id"] == "acct-1"
    # Response model never exposes token material.
    assert "auth_json" not in payload
    # store_auth received the resolved user id.
    assert mock_store.await_args.args[1] == "user-1"


def test_connect_maps_validation_error_to_400() -> None:
    client = _client()
    with patch(
        "neura.server.api_codex_credentials.auth_store.store_auth",
        new=AsyncMock(side_effect=CodexAuthError("auth.json is not a ChatGPT-account login")),
    ):
        resp = client.post("/api/codex/credentials", json=_VALID_BODY)
    assert resp.status_code == 400
    assert "ChatGPT-account" in resp.json()["detail"]


def test_status_endpoint() -> None:
    client = _client()
    status = {"connected": False, "account_id": None, "last_refresh": None, "updated_at": None}
    with patch(
        "neura.server.api_codex_credentials.auth_store.get_status",
        new=AsyncMock(return_value=status),
    ):
        resp = client.get("/api/codex/credentials")
    assert resp.status_code == 200
    assert resp.json()["connected"] is False


def test_disconnect_endpoint() -> None:
    client = _client()
    status = {"connected": False, "revoked": True, "account_id": "acct-1"}
    with patch(
        "neura.server.api_codex_credentials.auth_store.revoke_auth",
        new=AsyncMock(return_value=status),
    ):
        resp = client.delete("/api/codex/credentials")
    assert resp.status_code == 200
    assert resp.json()["revoked"] is True


def test_repo_unavailable_returns_503() -> None:
    app = FastAPI()
    app.include_router(codex_credentials_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.state.ctx = SimpleNamespace(user_codex_auth_repo=None)

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = MockUser()
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    client = TestClient(app)
    resp = client.get("/api/codex/credentials")
    assert resp.status_code == 503


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
