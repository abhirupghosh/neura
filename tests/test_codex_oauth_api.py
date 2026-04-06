"""Tests for Codex OAuth API endpoints (api_codex_oauth.py)."""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.server.api_codex_oauth import (
    CodexOAuthStatusResponse,
    CodexTokenSubmitRequest,
    _decode_jwt_claims,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_jwt(payload: dict) -> str:
    """Build a fake JWT (header.payload.signature) without real signing."""
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).rstrip(b"=")
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=")
    sig = base64.urlsafe_b64encode(b"fake-signature").rstrip(b"=")
    return f"{header.decode()}.{body.decode()}.{sig.decode()}"


def _make_app(
    *,
    token_repo: AsyncMock | None = None,
    user_id: str = "user-1",
) -> FastAPI:
    """Build a minimal FastAPI app with the codex_oauth_router mounted.

    Overrides auth and rate limit dependencies.
    """
    app = FastAPI()

    # Override auth dependencies to bypass real authentication
    from neura.server.api_codex_oauth import codex_oauth_router as router

    app.include_router(router)

    # Build fake app state context
    ctx = SimpleNamespace()
    ctx.user_chatgpt_tokens_repo = token_repo
    app.state.ctx = ctx

    # Inject authenticated user via middleware
    @app.middleware("http")
    async def inject_user(request, call_next):
        request.state.user = SimpleNamespace(id=user_id)
        return await call_next(request)

    return app


@pytest.fixture
def token_repo() -> AsyncMock:
    """Mock UserChatGPTTokensRepository."""
    repo = AsyncMock()
    repo.get_by_user = AsyncMock(return_value=None)
    repo.upsert = AsyncMock()
    repo.delete = AsyncMock()
    return repo


@pytest.fixture
def app(token_repo: AsyncMock) -> FastAPI:
    """Build test app with overridden dependencies."""
    return _make_app(token_repo=token_repo)


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    """TestClient with auth dependencies overridden."""
    # Override the auth and rate limit dependencies on the router
    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    return TestClient(app)


# ---------------------------------------------------------------------------
# Test: _decode_jwt_claims
# ---------------------------------------------------------------------------


class TestDecodeJwtClaims:
    def test_decodes_valid_jwt(self) -> None:
        """Decodes the payload section of a valid 3-part JWT."""
        token = _make_jwt({"sub": "chatgpt-user-42", "exp": 1700000000})
        claims = _decode_jwt_claims(token)
        assert claims["sub"] == "chatgpt-user-42"
        assert claims["exp"] == 1700000000

    def test_returns_empty_for_invalid_format(self) -> None:
        """Returns empty dict for non-JWT strings."""
        assert _decode_jwt_claims("not-a-jwt") == {}
        assert _decode_jwt_claims("only.two") == {}
        assert _decode_jwt_claims("") == {}

    def test_returns_empty_for_corrupt_payload(self) -> None:
        """Returns empty dict when base64 decoding fails."""
        assert _decode_jwt_claims("a.!!!invalid!!!.c") == {}

    def test_handles_padding(self) -> None:
        """Correctly handles base64 payloads that need padding."""
        payload = {"sub": "u", "iss": "chatgpt"}
        token = _make_jwt(payload)
        claims = _decode_jwt_claims(token)
        assert claims["sub"] == "u"
        assert claims["iss"] == "chatgpt"


# ---------------------------------------------------------------------------
# Test: GET /api/codex/oauth/status
# ---------------------------------------------------------------------------


class TestCodexOAuthStatus:
    def test_returns_not_connected_when_no_tokens(
        self, client: TestClient, token_repo: AsyncMock
    ) -> None:
        """Returns connected=False when user has no stored tokens."""
        token_repo.get_by_user.return_value = None

        response = client.get("/api/codex/oauth/status")
        assert response.status_code == 200
        data = response.json()
        assert data["connected"] is False
        assert data["chatgpt_user_id"] == ""

    def test_returns_connected_with_chatgpt_user_id(
        self, client: TestClient, token_repo: AsyncMock
    ) -> None:
        """Returns connected=True and chatgpt_user_id when tokens exist."""
        token_repo.get_by_user.return_value = {
            "user_id": "user-1",
            "chatgpt_user_id": "chatgpt-abc",
            "id_token": "encrypted-id",
            "access_token": "encrypted-access",
        }

        response = client.get("/api/codex/oauth/status")
        assert response.status_code == 200
        data = response.json()
        assert data["connected"] is True
        assert data["chatgpt_user_id"] == "chatgpt-abc"

    def test_returns_not_connected_when_no_repo(self) -> None:
        """Returns connected=False when token_repo is None (feature disabled)."""
        app = _make_app(token_repo=None)
        from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

        app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
        app.dependency_overrides[rate_limit_dependency] = lambda: None
        client = TestClient(app)

        response = client.get("/api/codex/oauth/status")
        assert response.status_code == 200
        assert response.json()["connected"] is False


# ---------------------------------------------------------------------------
# Test: POST /api/codex/oauth/connect
# ---------------------------------------------------------------------------


class TestCodexOAuthConnect:
    def test_stores_tokens_and_returns_connected(
        self, client: TestClient, token_repo: AsyncMock
    ) -> None:
        """Stores encrypted tokens and returns connected status."""
        id_token = _make_jwt({"sub": "chatgpt-42", "exp": 1700000000})
        access_token = _make_jwt({"sub": "chatgpt-42"})

        with patch("neura.codex.crypto.encrypt_token", side_effect=lambda t: f"enc:{t}"):
            response = client.post(
                "/api/codex/oauth/connect",
                json={"id_token": id_token, "access_token": access_token},
            )

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "connected"
        assert data["chatgpt_user_id"] == "chatgpt-42"

        token_repo.upsert.assert_called_once()
        call_kwargs = token_repo.upsert.call_args[1]
        assert call_kwargs["user_id"] == "user-1"
        assert call_kwargs["chatgpt_user_id"] == "chatgpt-42"
        assert call_kwargs["id_token"].startswith("enc:")
        assert call_kwargs["access_token"].startswith("enc:")

    def test_returns_409_when_chatgpt_user_taken(
        self, client: TestClient, token_repo: AsyncMock
    ) -> None:
        """Returns 409 when the ChatGPT user is already connected to another user."""
        token_repo.upsert.side_effect = ValueError(
            "ChatGPT account chatgpt-42 is already connected to another user"
        )
        id_token = _make_jwt({"sub": "chatgpt-42"})
        access_token = _make_jwt({"sub": "chatgpt-42"})

        with patch("neura.codex.crypto.encrypt_token", side_effect=lambda t: f"enc:{t}"):
            response = client.post(
                "/api/codex/oauth/connect",
                json={"id_token": id_token, "access_token": access_token},
            )

        assert response.status_code == 409

    def test_returns_503_when_repo_unavailable(self) -> None:
        """Returns 503 when token_repo is None."""
        app = _make_app(token_repo=None)
        from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

        app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
        app.dependency_overrides[rate_limit_dependency] = lambda: None
        client = TestClient(app)

        response = client.post(
            "/api/codex/oauth/connect",
            json={"id_token": "a.b.c", "access_token": "d.e.f"},
        )
        assert response.status_code == 503

    def test_handles_jwt_without_exp(
        self, client: TestClient, token_repo: AsyncMock
    ) -> None:
        """Handles tokens that don't have an exp claim."""
        id_token = _make_jwt({"sub": "chatgpt-99"})
        access_token = _make_jwt({"sub": "chatgpt-99"})

        with patch("neura.codex.crypto.encrypt_token", side_effect=lambda t: f"enc:{t}"):
            response = client.post(
                "/api/codex/oauth/connect",
                json={"id_token": id_token, "access_token": access_token},
            )

        assert response.status_code == 200
        call_kwargs = token_repo.upsert.call_args[1]
        assert call_kwargs["token_expires_at"] is None


# ---------------------------------------------------------------------------
# Test: POST /api/codex/oauth/refresh
# ---------------------------------------------------------------------------


class TestCodexOAuthRefresh:
    def test_updates_tokens_and_calls_broker(
        self, client: TestClient, token_repo: AsyncMock
    ) -> None:
        """Stores updated tokens and unblocks the refresh broker."""
        id_token = _make_jwt({"sub": "chatgpt-42", "exp": 1800000000})
        access_token = _make_jwt({"sub": "chatgpt-42"})

        mock_broker = AsyncMock()
        mock_broker.supply_tokens = AsyncMock()

        with (
            patch("neura.codex.crypto.encrypt_token", side_effect=lambda t: f"enc:{t}"),
            patch(
                "neura.codex.token_refresh.TokenRefreshBroker",
                return_value=mock_broker,
            ),
            patch("neura.config.get_settings") as mock_settings,
        ):
            mock_settings.return_value.REDIS_URL = "redis://localhost:6379"
            response = client.post(
                "/api/codex/oauth/refresh",
                json={"id_token": id_token, "access_token": access_token},
            )

        assert response.status_code == 200
        assert response.json()["status"] == "refreshed"
        token_repo.upsert.assert_called_once()

    def test_refresh_still_succeeds_if_broker_fails(
        self, client: TestClient, token_repo: AsyncMock
    ) -> None:
        """Refresh endpoint returns 200 even if the broker call fails."""
        id_token = _make_jwt({"sub": "chatgpt-42"})
        access_token = _make_jwt({"sub": "chatgpt-42"})

        with (
            patch("neura.codex.crypto.encrypt_token", side_effect=lambda t: f"enc:{t}"),
            patch(
                "neura.codex.token_refresh.TokenRefreshBroker",
                side_effect=Exception("Redis down"),
            ),
            patch("neura.config.get_settings"),
        ):
            response = client.post(
                "/api/codex/oauth/refresh",
                json={"id_token": id_token, "access_token": access_token},
            )

        assert response.status_code == 200
        assert response.json()["status"] == "refreshed"


# ---------------------------------------------------------------------------
# Test: DELETE /api/codex/oauth/disconnect
# ---------------------------------------------------------------------------


class TestCodexOAuthDisconnect:
    def test_deletes_tokens(
        self, client: TestClient, token_repo: AsyncMock
    ) -> None:
        """Deletes user tokens and returns disconnected status."""
        response = client.delete("/api/codex/oauth/disconnect")

        assert response.status_code == 200
        assert response.json()["status"] == "disconnected"
        token_repo.delete.assert_called_once_with("user-1")

    def test_returns_503_when_repo_unavailable(self) -> None:
        """Returns 503 when token_repo is None."""
        app = _make_app(token_repo=None)
        from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

        app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
        app.dependency_overrides[rate_limit_dependency] = lambda: None
        client = TestClient(app)

        response = client.delete("/api/codex/oauth/disconnect")
        assert response.status_code == 503


# ---------------------------------------------------------------------------
# Test: Pydantic models
# ---------------------------------------------------------------------------


class TestModels:
    def test_status_response_defaults(self) -> None:
        """CodexOAuthStatusResponse has sensible defaults."""
        r = CodexOAuthStatusResponse(connected=False)
        assert r.chatgpt_user_id == ""
        assert r.plan_type == ""

    def test_status_response_with_values(self) -> None:
        """CodexOAuthStatusResponse accepts all fields."""
        r = CodexOAuthStatusResponse(
            connected=True,
            chatgpt_user_id="cg-1",
            plan_type="plus",
        )
        assert r.connected is True
        assert r.chatgpt_user_id == "cg-1"
        assert r.plan_type == "plus"

    def test_token_submit_request(self) -> None:
        """CodexTokenSubmitRequest requires id_token and access_token."""
        req = CodexTokenSubmitRequest(id_token="a", access_token="b")
        assert req.id_token == "a"
        assert req.access_token == "b"
