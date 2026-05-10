"""Tests for per-user API token auth and login endpoint (NEURA-389, NEURA-390)."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.db.models.user import User
from neura.server.api_auth import api_auth_dependency, verify_api_token


def _make_user(**overrides) -> User:
    defaults = {
        "id": "user-123",
        "email": "agent@neura.local",
        "name": "Agent 1",
        "password_hash": User.hash_password("secret"),
        "api_token": "user-token-abc",
        "role": "agent",
        "agent_slot": "agent-1",
        "is_active": True,
        "created_at": datetime(2026, 1, 1),
        "updated_at": datetime(2026, 1, 1),
    }
    defaults.update(overrides)
    return User(**defaults)


class TestVerifyApiTokenWithPerUser:
    """verify_api_token only checks the shared token -- no change in behavior."""

    def test_returns_false_when_shared_auth_unconfigured(self) -> None:
        with patch("neura.server.api_auth._get_api_auth_token", return_value=""):
            assert verify_api_token("any-token") is False

    def test_returns_true_for_matching_shared_token(self) -> None:
        with patch("neura.server.api_auth._get_api_auth_token", return_value="shared-secret"):
            assert verify_api_token("shared-secret") is True

    def test_returns_false_for_non_matching_token(self) -> None:
        with patch("neura.server.api_auth._get_api_auth_token", return_value="shared-secret"):
            assert verify_api_token("wrong") is False


class TestApiAuthDependencyPerUser:
    """Test that api_auth_dependency falls back to per-user tokens."""

    @pytest.mark.asyncio
    async def test_shared_token_still_works(self) -> None:
        credentials = MagicMock()
        credentials.credentials = "shared-token"
        request = MagicMock()
        request.headers.get.return_value = None  # no X-User-Id header

        with patch("neura.server.api_auth._get_api_auth_token", return_value="shared-token"):
            result = await api_auth_dependency(request=request, credentials=credentials)
        assert result == "shared-token"

    @pytest.mark.asyncio
    async def test_auth_unconfigured_without_user_token_raises_401(self) -> None:
        from fastapi import HTTPException

        request = MagicMock()
        request.headers.get.return_value = None  # no X-User-Id header
        with (
            patch("neura.server.api_auth._get_api_auth_token", return_value=""),
            pytest.raises(HTTPException) as exc_info,
        ):
            await api_auth_dependency(request, None)
        assert exc_info.value.status_code == 401

    @pytest.mark.asyncio
    async def test_per_user_token_via_db(self) -> None:
        credentials = MagicMock()
        credentials.credentials = "user-token-abc"
        user = _make_user()

        mock_repo = AsyncMock()
        mock_repo.get_by_api_token = AsyncMock(return_value=user)

        request = MagicMock()
        request.state = MagicMock()

        # db_pool is available
        mock_ctx = MagicMock()
        mock_ctx.db_pool = MagicMock()
        request.app.state.ctx = mock_ctx

        with (
            patch("neura.server.api_auth._get_api_auth_token", return_value="shared-token"),
            patch("neura.db.repositories.user_repo.UserRepository", return_value=mock_repo),
        ):
            result = await api_auth_dependency(request=request, credentials=credentials)

        assert result == "user-123"
        assert request.state.user == user

    @pytest.mark.asyncio
    async def test_invalid_token_raises_401(self) -> None:
        from fastapi import HTTPException

        credentials = MagicMock()
        credentials.credentials = "bad-token"

        mock_repo = AsyncMock()
        mock_repo.get_by_api_token = AsyncMock(return_value=None)

        request = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.db_pool = MagicMock()
        request.app.state.ctx = mock_ctx

        with (
            patch("neura.server.api_auth._get_api_auth_token", return_value="shared-token"),
            patch("neura.db.repositories.user_repo.UserRepository", return_value=mock_repo),
            pytest.raises(HTTPException) as exc_info,
        ):
            await api_auth_dependency(request, credentials)

        assert exc_info.value.status_code == 401

    @pytest.mark.asyncio
    async def test_no_db_pool_falls_through_to_401(self) -> None:
        from fastapi import HTTPException

        credentials = MagicMock()
        credentials.credentials = "some-token"
        request = MagicMock()
        request.app.state.ctx = None

        with (
            patch("neura.server.api_auth._get_api_auth_token", return_value="shared-token"),
            pytest.raises(HTTPException) as exc_info,
        ):
            await api_auth_dependency(request, credentials)

        assert exc_info.value.status_code == 401


class TestLoginEndpoint:
    """Tests for POST /api/auth/login."""

    @pytest.mark.asyncio
    async def test_login_success(self) -> None:
        from neura.server.auth_routes import LoginRequest, login

        user = _make_user()
        mock_repo = AsyncMock()
        mock_repo.get_by_email = AsyncMock(return_value=user)

        request = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.db_pool = MagicMock()
        request.app.state.ctx = mock_ctx

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=mock_repo):
            req = LoginRequest(email="agent@neura.local", password="secret")
            result = await login(req, request)

        assert result.id == "user-123"
        assert result.email == "agent@neura.local"
        assert result.role == "agent"

    @pytest.mark.asyncio
    async def test_login_wrong_password(self) -> None:
        from fastapi import HTTPException

        from neura.server.auth_routes import LoginRequest, login

        user = _make_user()
        mock_repo = AsyncMock()
        mock_repo.get_by_email = AsyncMock(return_value=user)

        request = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.db_pool = MagicMock()
        request.app.state.ctx = mock_ctx

        with (
            patch("neura.db.repositories.user_repo.UserRepository", return_value=mock_repo),
            pytest.raises(HTTPException) as exc_info,
        ):
            await login(LoginRequest(email="agent@neura.local", password="wrong"), request)

        assert exc_info.value.status_code == 401

    @pytest.mark.asyncio
    async def test_login_unknown_email(self) -> None:
        from fastapi import HTTPException

        from neura.server.auth_routes import LoginRequest, login

        mock_repo = AsyncMock()
        mock_repo.get_by_email = AsyncMock(return_value=None)

        request = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.db_pool = MagicMock()
        request.app.state.ctx = mock_ctx

        with (
            patch("neura.db.repositories.user_repo.UserRepository", return_value=mock_repo),
            pytest.raises(HTTPException) as exc_info,
        ):
            await login(LoginRequest(email="nobody@example.com", password="any"), request)

        assert exc_info.value.status_code == 401

    @pytest.mark.asyncio
    async def test_login_no_db(self) -> None:
        from fastapi import HTTPException

        from neura.server.auth_routes import LoginRequest, login

        request = MagicMock()
        request.app.state.ctx = None

        with pytest.raises(HTTPException) as exc_info:
            await login(LoginRequest(email="a@b.com", password="x"), request)

        assert exc_info.value.status_code == 503
