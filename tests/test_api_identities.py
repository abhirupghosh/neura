"""Tests for the bearer-authed ``/api/identities/*`` routes.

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
from neura.notion import NotionError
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
    notion_responses: list[dict] | None = None,
    notion_error: Exception | None = None,
) -> TestClient:
    """Build a TestClient with the identities router and overridden deps.

    ``notion_responses`` is a list of pages to return from
    :meth:`NotionClient.list_users` in order; the route iterates until
    ``has_more`` is False. ``notion_error`` short-circuits the first
    call with the supplied exception.
    """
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

    # Stub the Notion client factory used by the route.
    if notion_responses is not None or notion_error is not None:
        import neura.server.api_identities as routes

        class _FakeClient:
            def __init__(self) -> None:
                self._pages = list(notion_responses or [])

            async def list_users(self, **_):
                if notion_error is not None:
                    raise notion_error
                if not self._pages:
                    return {"results": [], "next_cursor": None, "has_more": False}
                return self._pages.pop(0)

        # Patch the route's Notion client factory so tests don't reach the network.
        original_factory = routes._build_notion_client
        routes._build_notion_client = lambda: _FakeClient()  # type: ignore[assignment]
        app.state._restore_factory = original_factory  # for the finalizer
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
    monkeypatch.setenv("NOTION_TOKEN", "test-token")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _restore_notion_factory():
    """Restore the real ``_build_notion_client`` after each test.

    The per-test client may monkey-patch the factory; we don't want
    that to bleed into the next test.
    """
    import neura.server.api_identities as routes

    original = routes._build_notion_client
    yield
    routes._build_notion_client = original  # type: ignore[assignment]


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
# POST /api/identities/notion/begin
# ---------------------------------------------------------------------------


class TestBegin:
    def test_happy_path_single_match(self) -> None:
        repo = AsyncMock()
        notion_page = {
            "results": [
                {
                    "id": "notion-uuid-1",
                    "type": "person",
                    "name": "Abhirup Ghosh",
                    "email": "abhirup@abhirupghosh.com",
                }
            ],
            "next_cursor": None,
            "has_more": False,
        }
        with _client(identity_repo=repo, notion_responses=[notion_page]) as client:
            response = client.post(
                "/api/identities/notion/begin",
                headers={"Authorization": "Bearer x"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["matched"] is True
        assert body["external_id"] == "notion-uuid-1"
        assert body["external_email"] == "abhirup@abhirupghosh.com"
        assert body["external_name"] == "Abhirup Ghosh"

    def test_no_match_returns_matched_false(self) -> None:
        repo = AsyncMock()
        notion_page = {
            "results": [
                {
                    "id": "other",
                    "type": "person",
                    "name": "Other",
                    "email": "other@example.com",
                }
            ],
            "next_cursor": None,
            "has_more": False,
        }
        with _client(identity_repo=repo, notion_responses=[notion_page]) as client:
            response = client.post(
                "/api/identities/notion/begin",
                headers={"Authorization": "Bearer x"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["matched"] is False
        assert body["external_id"] is None
        assert body["message"] and "No Notion person" in body["message"]

    def test_ambiguous_returns_matched_false(self) -> None:
        repo = AsyncMock()
        notion_page = {
            "results": [
                {
                    "id": "a",
                    "type": "person",
                    "name": "A",
                    "email": "abhirup@abhirupghosh.com",
                },
                {
                    "id": "b",
                    "type": "person",
                    "name": "B",
                    "email": "abhirup@abhirupghosh.com",
                },
            ],
            "next_cursor": None,
            "has_more": False,
        }
        with _client(identity_repo=repo, notion_responses=[notion_page]) as client:
            response = client.post(
                "/api/identities/notion/begin",
                headers={"Authorization": "Bearer x"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["matched"] is False
        assert "ambiguous" in (body["message"] or "")

    def test_user_without_email_short_circuits(self) -> None:
        repo = AsyncMock()
        user = _U(email=None)
        # No notion stub needed — the route short-circuits before calling out.
        with _client(identity_repo=repo, user=user) as client:
            response = client.post(
                "/api/identities/notion/begin",
                headers={"Authorization": "Bearer x"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["matched"] is False
        assert "no email on file" in (body["message"] or "")

    def test_paginates_until_match(self) -> None:
        repo = AsyncMock()
        page_1 = {
            "results": [
                {
                    "id": "other",
                    "type": "person",
                    "name": "Other",
                    "email": "other@example.com",
                }
            ],
            "next_cursor": "cursor-2",
            "has_more": True,
        }
        page_2 = {
            "results": [
                {
                    "id": "target",
                    "type": "person",
                    "name": "Target",
                    "email": "abhirup@abhirupghosh.com",
                }
            ],
            "next_cursor": None,
            "has_more": False,
        }
        with _client(identity_repo=repo, notion_responses=[page_1, page_2]) as client:
            response = client.post(
                "/api/identities/notion/begin",
                headers={"Authorization": "Bearer x"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["matched"] is True
        assert body["external_id"] == "target"

    def test_ignores_bots(self) -> None:
        repo = AsyncMock()
        # Bots have no `person.email`; if the route mishandled them it
        # could match-by-name. Pin the behavior here.
        notion_page = {
            "results": [
                {"id": "bot-1", "type": "bot", "name": "Some Bot"},
                {
                    "id": "person-1",
                    "type": "person",
                    "name": "Abhirup Ghosh",
                    "email": "abhirup@abhirupghosh.com",
                },
            ],
            "next_cursor": None,
            "has_more": False,
        }
        with _client(identity_repo=repo, notion_responses=[notion_page]) as client:
            response = client.post(
                "/api/identities/notion/begin",
                headers={"Authorization": "Bearer x"},
            )
        body = response.json()
        assert body["matched"] is True
        assert body["external_id"] == "person-1"

    def test_email_case_insensitive(self) -> None:
        repo = AsyncMock()
        notion_page = {
            "results": [
                {
                    "id": "target",
                    "type": "person",
                    "name": "Target",
                    "email": "Abhirup@neura.ai",
                }
            ],
            "next_cursor": None,
            "has_more": False,
        }
        with _client(identity_repo=repo, notion_responses=[notion_page]) as client:
            response = client.post(
                "/api/identities/notion/begin",
                headers={"Authorization": "Bearer x"},
            )
        body = response.json()
        assert body["matched"] is True
        assert body["external_id"] == "target"

    def test_upstream_error_returns_502(self) -> None:
        repo = AsyncMock()
        with _client(
            identity_repo=repo,
            notion_error=NotionError("boom", status_code=500),
        ) as client:
            response = client.post(
                "/api/identities/notion/begin",
                headers={"Authorization": "Bearer x"},
            )
        assert response.status_code == 502

    def test_missing_notion_token_returns_503(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("NOTION_TOKEN", "")
        get_settings.cache_clear()
        repo = AsyncMock()
        # No notion_responses — the route should bail before calling out.
        with _client(identity_repo=repo) as client:
            response = client.post(
                "/api/identities/notion/begin",
                headers={"Authorization": "Bearer x"},
            )
        assert response.status_code == 503


# ---------------------------------------------------------------------------
# POST /api/identities/notion/verify
# ---------------------------------------------------------------------------


class TestVerify:
    def test_writes_link_row(self) -> None:
        repo = AsyncMock()
        repo.link = AsyncMock(return_value=_link_row())
        with _client(identity_repo=repo) as client:
            response = client.post(
                "/api/identities/notion/verify",
                headers={"Authorization": "Bearer x"},
                json={
                    "external_id": "notion-person-uuid-1",
                    "external_email": "abhirup@abhirupghosh.com",
                },
            )
        assert response.status_code == 201
        body = response.json()
        assert body["provider"] == "notion"
        assert body["external_id"] == "notion-person-uuid-1"
        repo.link.assert_awaited_once()
        kwargs = repo.link.call_args.kwargs
        assert kwargs["user_id"] == "user-1"
        assert kwargs["provider"] == "notion"
        assert kwargs["external_id"] == "notion-person-uuid-1"
        # Audit email defaults to the session email when present.
        assert kwargs["external_email"] == "abhirup@abhirupghosh.com"

    def test_session_email_overrides_payload_email(self) -> None:
        repo = AsyncMock()
        repo.link = AsyncMock(return_value=_link_row())
        with _client(identity_repo=repo) as client:
            response = client.post(
                "/api/identities/notion/verify",
                headers={"Authorization": "Bearer x"},
                json={
                    "external_id": "notion-person-uuid-1",
                    "external_email": "spoofed@example.com",
                },
            )
        assert response.status_code == 201
        kwargs = repo.link.call_args.kwargs
        # The route prefers the trusted session email.
        assert kwargs["external_email"] == "abhirup@abhirupghosh.com"

    def test_falls_back_to_payload_email_when_session_has_none(self) -> None:
        repo = AsyncMock()
        repo.link = AsyncMock(return_value=_link_row(external_email="fallback@example.com"))
        user = _U(email=None)
        with _client(identity_repo=repo, user=user) as client:
            response = client.post(
                "/api/identities/notion/verify",
                headers={"Authorization": "Bearer x"},
                json={
                    "external_id": "notion-person-uuid-1",
                    "external_email": "fallback@example.com",
                },
            )
        assert response.status_code == 201
        kwargs = repo.link.call_args.kwargs
        assert kwargs["external_email"] == "fallback@example.com"

    def test_missing_external_id_returns_422(self) -> None:
        repo = AsyncMock()
        with _client(identity_repo=repo) as client:
            response = client.post(
                "/api/identities/notion/verify",
                headers={"Authorization": "Bearer x"},
                json={},
            )
        assert response.status_code == 422

    def test_500_when_repo_returns_empty(self) -> None:
        repo = AsyncMock()
        repo.link = AsyncMock(return_value={})
        with _client(identity_repo=repo) as client:
            response = client.post(
                "/api/identities/notion/verify",
                headers={"Authorization": "Bearer x"},
                json={"external_id": "x"},
            )
        assert response.status_code == 500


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
