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
from neura.server.api_identities import identities_router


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
