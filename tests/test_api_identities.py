"""Tests for the bearer-authed ``/api/identities/*`` routes.

The verify click-through routes (``POST /notion/begin``, ``POST /notion/verify``)
were dropped in PR G — Notion identity is auto-linked from the auth
layer on first sign-in. The auto-linker has its own test module:
:mod:`tests.test_notion_identity_auto_linker`. This module covers what
remains: the GET list, the DELETE unlink, and the cross-cutting auth
gate.

Mirrors the harness shape used by :mod:`tests.test_automations_routes`
— a small ``FastAPI`` app per test with the route module wired in,
``api_auth_dependency`` + ``rate_limit_dependency`` overridden, the
``ctx`` attribute populated with mock repos, and a tiny middleware
that pins ``request.state.user``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import get_settings
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.api_identities import identities_public_router, identities_router


@dataclass
class _U:
    id: str = "user-1"
    email: str | None = "abhirup@abhirupghosh.com"
    role: str = "viewer"
    is_active: bool = True


def _client(
    *,
    identity_repo: object,
    user: _U | None = None,
) -> TestClient:
    """Build a TestClient with the identities router and overridden deps."""
    app = FastAPI()
    app.include_router(identities_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None

    effective_user = user if user is not None else _U()

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = effective_user
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    app.state.ctx = SimpleNamespace(user_identity_link_repo=identity_repo)
    return TestClient(app)


def _link_row(**overrides) -> dict:
    base = {
        "id": "link-1",
        "user_id": "user-1",
        "provider": "notion",
        "external_id": "notion-person-uuid-1",
        "external_email": "abhirup@abhirupghosh.com",
        "verified_at": datetime(2026, 5, 27, 17, 0, tzinfo=UTC),
        "created_at": datetime(2026, 5, 27, 17, 0, tzinfo=UTC),
    }
    base.update(overrides)
    return base


@pytest.fixture(autouse=True)
def _settings_reset(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# GET /api/identities
# ---------------------------------------------------------------------------


class TestList:
    def test_returns_user_links(self) -> None:
        repo = AsyncMock()
        repo.list_for_user = AsyncMock(return_value=[_link_row(), _link_row(id="link-2")])
        with _client(identity_repo=repo) as client:
            response = client.get("/api/identities", headers={"Authorization": "Bearer x"})
        assert response.status_code == 200
        body = response.json()
        assert len(body) == 2
        assert body[0]["provider"] == "notion"
        repo.list_for_user.assert_awaited_once_with("user-1")

    def test_empty_list_when_no_links(self) -> None:
        repo = AsyncMock()
        repo.list_for_user = AsyncMock(return_value=[])
        with _client(identity_repo=repo) as client:
            response = client.get("/api/identities", headers={"Authorization": "Bearer x"})
        assert response.status_code == 200
        assert response.json() == []

    def test_503_when_repo_missing(self) -> None:
        with _client(identity_repo=None) as client:
            response = client.get("/api/identities", headers={"Authorization": "Bearer x"})
        assert response.status_code == 503


# ---------------------------------------------------------------------------
# DELETE /api/identities/notion
# ---------------------------------------------------------------------------


class TestUnlink:
    def test_returns_204(self) -> None:
        repo = AsyncMock()
        repo.unlink = AsyncMock(return_value=None)
        with _client(identity_repo=repo) as client:
            response = client.delete(
                "/api/identities/notion",
                headers={"Authorization": "Bearer x"},
            )
        assert response.status_code == 204
        repo.unlink.assert_awaited_once_with("user-1", "notion")

    def test_idempotent_no_existing_link(self) -> None:
        repo = AsyncMock()
        repo.unlink = AsyncMock(return_value=None)
        with _client(identity_repo=repo) as client:
            response_1 = client.delete(
                "/api/identities/notion",
                headers={"Authorization": "Bearer x"},
            )
            response_2 = client.delete(
                "/api/identities/notion",
                headers={"Authorization": "Bearer x"},
            )
        assert response_1.status_code == 204
        assert response_2.status_code == 204
        assert repo.unlink.await_count == 2


# ---------------------------------------------------------------------------
# Cross-cutting
# ---------------------------------------------------------------------------


class TestAuthGate:
    """The router declares ``api_auth_dependency`` + ``rate_limit_dependency``.

    The tests above override both. This class asserts that *without*
    the overrides, the router still requires bearer auth.
    """

    def test_missing_bearer_rejected(self) -> None:
        # Build an app WITHOUT the dep overrides so the real
        # api_auth_dependency runs.
        app = FastAPI()
        app.include_router(identities_router)
        app.state.ctx = SimpleNamespace(user_identity_link_repo=AsyncMock())
        with TestClient(app) as client:
            response = client.get("/api/identities")
        assert response.status_code == 401


def _full_client(*, identity_repo: object, user: _U | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(identities_public_router)
    app.include_router(identities_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    effective_user = user if user is not None else _U()

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = effective_user
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    app.state.ctx = SimpleNamespace(user_identity_link_repo=identity_repo)
    return TestClient(app)


class TestIdentityOAuthComplete:
    def test_callback_does_not_link_and_redirects_to_settings(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = AsyncMock()
        repo.link = AsyncMock()
        monkeypatch.setattr(
            "neura.server.api_identities.consume_state",
            AsyncMock(
                return_value={
                    "user_id": "attacker-1",
                    "email": "attacker@abhirupghosh.com",
                    "provider": "github",
                    "redirect_uri": "https://api.neura.abhirupghosh.com/api/identities/github/callback",
                }
            ),
        )
        monkeypatch.setattr(
            "neura.server.api_identities.exchange_github",
            AsyncMock(return_value=("victim-login", "victim@abhirupghosh.com")),
        )
        monkeypatch.setattr("neura.server.api_identities.new_state", lambda: "pending-tok")
        stored: dict[str, object] = {}

        async def _store(token: str, payload: dict) -> None:
            stored["token"] = token
            stored["payload"] = payload

        monkeypatch.setattr("neura.server.api_identities.store_pending", _store)
        with _full_client(identity_repo=repo) as client:
            response = client.get(
                "/api/identities/github/callback?code=abc&state=st",
                cookies={"neura_id_oauth": "st"},
                follow_redirects=False,
            )
        assert response.status_code == 302
        assert response.headers["location"].endswith("/settings#identity_pending=pending-tok")
        repo.link.assert_not_called()
        assert stored["payload"]["user_id"] == "attacker-1"
        assert stored["payload"]["external_id"] == "victim-login"

    def test_callback_error_query_is_not_reflected_as_xss(self) -> None:
        repo = AsyncMock()
        xss = "</script><script>alert(1)</script>"
        with _full_client(identity_repo=repo) as client:
            response = client.get("/api/identities/github/callback", params={"error": xss})
        assert response.status_code == 400
        body = response.text
        assert body.lower().count("</script>") == 1
        assert "<script>alert(1)" not in body
        assert xss not in body
        assert "Authorization failed" in body

    def test_callback_rejects_cookie_mismatch(self, monkeypatch: pytest.MonkeyPatch) -> None:
        repo = AsyncMock()
        consume = AsyncMock()
        monkeypatch.setattr("neura.server.api_identities.consume_state", consume)
        with _full_client(identity_repo=repo) as client:
            response = client.get(
                "/api/identities/github/callback?code=abc&state=st",
                cookies={"neura_id_oauth": "other"},
            )
        assert response.status_code == 403
        consume.assert_not_called()
        repo.link.assert_not_called()

    def test_complete_links_only_when_session_matches_starter(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = AsyncMock()
        repo.link = AsyncMock(return_value=_link_row(provider="github", external_id="octo"))
        payload = {
            "user_id": "user-1",
            "provider": "github",
            "external_id": "octo",
            "external_email": "abhirup@abhirupghosh.com",
        }
        monkeypatch.setattr(
            "neura.server.api_identities.peek_pending",
            AsyncMock(return_value=payload),
        )
        monkeypatch.setattr(
            "neura.server.api_identities.consume_pending",
            AsyncMock(return_value=payload),
        )
        with _full_client(identity_repo=repo) as client:
            response = client.post(
                "/api/identities/complete",
                json={"token": "pending-tok"},
                headers={"Authorization": "Bearer x"},
            )
        assert response.status_code == 200
        assert response.json()["external_id"] == "octo"
        repo.link.assert_awaited_once()

    def test_complete_rejects_other_users_pending(self, monkeypatch: pytest.MonkeyPatch) -> None:
        repo = AsyncMock()
        repo.link = AsyncMock()
        consume = AsyncMock()
        monkeypatch.setattr(
            "neura.server.api_identities.peek_pending",
            AsyncMock(
                return_value={
                    "user_id": "attacker-1",
                    "provider": "github",
                    "external_id": "victim-login",
                    "external_email": "victim@abhirupghosh.com",
                }
            ),
        )
        monkeypatch.setattr("neura.server.api_identities.consume_pending", consume)
        with _full_client(identity_repo=repo, user=_U(id="user-1")) as client:
            response = client.post(
                "/api/identities/complete",
                json={"token": "stolen-tok"},
                headers={"Authorization": "Bearer x"},
            )
        assert response.status_code == 403
        consume.assert_not_called()
        repo.link.assert_not_called()

    def test_complete_expired_token(self, monkeypatch: pytest.MonkeyPatch) -> None:
        repo = AsyncMock()
        monkeypatch.setattr(
            "neura.server.api_identities.peek_pending",
            AsyncMock(return_value=None),
        )
        with _full_client(identity_repo=repo) as client:
            response = client.post(
                "/api/identities/complete",
                json={"token": "gone"},
                headers={"Authorization": "Bearer x"},
            )
        assert response.status_code == 400

    def test_launch_rejects_pending_alias(self) -> None:
        repo = AsyncMock()
        with _full_client(identity_repo=repo) as client:
            response = client.get("/api/identities/github/launch?state=pending:tok")
        assert response.status_code == 400

    def test_callback_rejects_pending_alias(self, monkeypatch: pytest.MonkeyPatch) -> None:
        repo = AsyncMock()
        consume = AsyncMock()
        monkeypatch.setattr("neura.server.api_identities.consume_state", consume)
        with _full_client(identity_repo=repo) as client:
            response = client.get(
                "/api/identities/github/callback?code=abc&state=pending:tok",
                cookies={"neura_id_oauth": "pending:tok"},
            )
        assert response.status_code == 400
        consume.assert_not_called()
