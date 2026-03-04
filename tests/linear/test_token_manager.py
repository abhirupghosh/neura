"""Tests for Linear token manager."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from neura.linear.errors import LinearAuthError
from neura.linear.token_manager import TokenManager


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_settings(**overrides):
    from neura.config import Settings

    defaults = {"GITHUB_WEBHOOK_SECRET": "test-secret"}
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


@pytest.fixture
def token_repo() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def config_repo() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def manager(token_repo: AsyncMock, config_repo: AsyncMock) -> TokenManager:
    return TokenManager(token_repo=token_repo, config_repo=config_repo)


class TestGetValidToken:
    async def test_no_tokens_raises(
        self, manager: TokenManager, token_repo: AsyncMock
    ) -> None:
        token_repo.get_by_user.return_value = None
        with pytest.raises(LinearAuthError, match="not connected"):
            await manager.get_valid_token("user1")

    async def test_valid_token_returned(
        self, manager: TokenManager, token_repo: AsyncMock
    ) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(LINEAR_TOKEN_ENCRYPTION_KEY=key)

        with patch("neura.linear.crypto.get_settings", return_value=settings):
            from neura.linear.crypto import encrypt_token

            encrypted = encrypt_token("valid-access-token")

        token_repo.get_by_user.return_value = {
            "access_token": encrypted,
            "token_expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }

        with patch("neura.linear.crypto.get_settings", return_value=settings):
            result = await manager.get_valid_token("user1")

        assert result == "valid-access-token"

    async def test_expired_token_triggers_refresh(
        self,
        manager: TokenManager,
        token_repo: AsyncMock,
        config_repo: AsyncMock,
    ) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(LINEAR_TOKEN_ENCRYPTION_KEY=key)

        with patch("neura.linear.crypto.get_settings", return_value=settings):
            from neura.linear.crypto import encrypt_token

            encrypted_access = encrypt_token("old-access")
            encrypted_refresh = encrypt_token("old-refresh")
            encrypted_secret = encrypt_token("client-secret")

        # Token is expired (1 minute ago)
        token_repo.get_by_user.return_value = {
            "access_token": encrypted_access,
            "refresh_token": encrypted_refresh,
            "token_expires_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
            "linear_user_id": "lu1",
            "scopes": "read,write",
        }

        config_repo.get.return_value = {
            "client_id": "test-client",
            "client_secret": encrypted_secret,
            "redirect_uri": "https://app/callback",
        }

        # Mock the OAuth refresh
        mock_oauth = AsyncMock()
        mock_oauth.refresh_token.return_value = {
            "access_token": "new-access-token",
            "refresh_token": "new-refresh-token",
            "expires_in": 3600,
        }

        with (
            patch("neura.linear.crypto.get_settings", return_value=settings),
            patch("neura.linear.oauth.LinearOAuth", return_value=mock_oauth),
        ):
            result = await manager.get_valid_token("user1")

        assert result == "new-access-token"
        token_repo.upsert.assert_called_once()


class TestNeedsRefresh:
    def test_future_does_not_need_refresh(self, manager: TokenManager) -> None:
        future = datetime.now(UTC) + timedelta(hours=1)
        assert manager._needs_refresh(future) is False

    def test_past_needs_refresh(self, manager: TokenManager) -> None:
        past = datetime.now(UTC) - timedelta(minutes=1)
        assert manager._needs_refresh(past) is True

    def test_within_margin_needs_refresh(self, manager: TokenManager) -> None:
        # Within 5 minute margin
        soon = datetime.now(UTC) + timedelta(minutes=3)
        assert manager._needs_refresh(soon) is True

    def test_string_datetime(self, manager: TokenManager) -> None:
        future = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        assert manager._needs_refresh(future) is False

    def test_invalid_string(self, manager: TokenManager) -> None:
        assert manager._needs_refresh("not-a-date") is False
