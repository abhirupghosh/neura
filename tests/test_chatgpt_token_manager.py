"""Tests for ChatGPTTokenManager (codex/token_manager.py)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from neura.codex.token_manager import ChatGPTTokenManager
from neura.errors import CodexAuthError

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def token_repo() -> AsyncMock:
    """Mock UserChatGPTTokensRepository."""
    repo = AsyncMock()
    repo.get_by_user = AsyncMock(return_value=None)
    repo.upsert = AsyncMock()
    repo.delete = AsyncMock()
    return repo


@pytest.fixture
def manager(token_repo: AsyncMock) -> ChatGPTTokenManager:
    """Token manager with mocked repository."""
    return ChatGPTTokenManager(token_repo=token_repo)


# ---------------------------------------------------------------------------
# Test: get_tokens
# ---------------------------------------------------------------------------


class TestGetTokens:
    async def test_returns_decrypted_tokens(
        self, manager: ChatGPTTokenManager, token_repo: AsyncMock
    ) -> None:
        """get_tokens returns (id_token, access_token) decrypted."""
        token_repo.get_by_user.return_value = {
            "user_id": "user-1",
            "chatgpt_user_id": "cg-1",
            "id_token": "encrypted-id",
            "access_token": "encrypted-access",
        }

        with patch(
            "neura.codex.token_manager.decrypt_token",
            side_effect=lambda c: f"plain:{c}",
        ):
            id_token, access_token = await manager.get_tokens("user-1")

        assert id_token == "plain:encrypted-id"
        assert access_token == "plain:encrypted-access"
        token_repo.get_by_user.assert_called_once_with("user-1")

    async def test_raises_when_no_tokens(
        self, manager: ChatGPTTokenManager, token_repo: AsyncMock
    ) -> None:
        """get_tokens raises CodexAuthError when user has no stored tokens."""
        token_repo.get_by_user.return_value = None

        with pytest.raises(CodexAuthError, match="not connected"):
            await manager.get_tokens("user-1")

    async def test_calls_decrypt_on_each_token(
        self, manager: ChatGPTTokenManager, token_repo: AsyncMock
    ) -> None:
        """get_tokens decrypts both id_token and access_token fields."""
        token_repo.get_by_user.return_value = {
            "user_id": "user-1",
            "id_token": "enc-id",
            "access_token": "enc-access",
        }

        decrypt_calls: list[str] = []

        def track_decrypt(ciphertext: str) -> str:
            decrypt_calls.append(ciphertext)
            return f"dec:{ciphertext}"

        with patch("neura.codex.token_manager.decrypt_token", side_effect=track_decrypt):
            await manager.get_tokens("user-1")

        assert "enc-id" in decrypt_calls
        assert "enc-access" in decrypt_calls
        assert len(decrypt_calls) == 2


# ---------------------------------------------------------------------------
# Test: store_tokens
# ---------------------------------------------------------------------------


class TestStoreTokens:
    async def test_encrypts_and_calls_upsert(
        self, manager: ChatGPTTokenManager, token_repo: AsyncMock
    ) -> None:
        """store_tokens encrypts tokens and calls repo.upsert."""
        with patch(
            "neura.codex.token_manager.encrypt_token",
            side_effect=lambda t: f"enc:{t}",
        ):
            await manager.store_tokens(
                "user-1",
                "raw-id-token",
                "raw-access-token",
                chatgpt_user_id="cg-42",
                token_expires_at="2025-01-01T00:00:00",
            )

        token_repo.upsert.assert_called_once_with(
            user_id="user-1",
            chatgpt_user_id="cg-42",
            id_token="enc:raw-id-token",
            access_token="enc:raw-access-token",
            token_expires_at="2025-01-01T00:00:00",
        )

    async def test_store_tokens_without_optional_fields(
        self, manager: ChatGPTTokenManager, token_repo: AsyncMock
    ) -> None:
        """store_tokens works without chatgpt_user_id and token_expires_at."""
        with patch(
            "neura.codex.token_manager.encrypt_token",
            side_effect=lambda t: f"enc:{t}",
        ):
            await manager.store_tokens("user-1", "id-tok", "access-tok")

        call_kwargs = token_repo.upsert.call_args[1]
        assert call_kwargs["chatgpt_user_id"] == ""
        assert call_kwargs["token_expires_at"] is None


# ---------------------------------------------------------------------------
# Test: delete_tokens
# ---------------------------------------------------------------------------


class TestDeleteTokens:
    async def test_calls_repo_delete(
        self, manager: ChatGPTTokenManager, token_repo: AsyncMock
    ) -> None:
        """delete_tokens delegates to repo.delete."""
        await manager.delete_tokens("user-1")
        token_repo.delete.assert_called_once_with("user-1")


# ---------------------------------------------------------------------------
# Test: is_connected
# ---------------------------------------------------------------------------


class TestIsConnected:
    async def test_returns_true_when_tokens_exist(
        self, manager: ChatGPTTokenManager, token_repo: AsyncMock
    ) -> None:
        """is_connected returns True when user has stored tokens."""
        token_repo.get_by_user.return_value = {"user_id": "user-1", "id_token": "enc"}

        result = await manager.is_connected("user-1")
        assert result is True

    async def test_returns_false_when_no_tokens(
        self, manager: ChatGPTTokenManager, token_repo: AsyncMock
    ) -> None:
        """is_connected returns False when user has no stored tokens."""
        token_repo.get_by_user.return_value = None

        result = await manager.is_connected("user-1")
        assert result is False

    async def test_queries_correct_user(
        self, manager: ChatGPTTokenManager, token_repo: AsyncMock
    ) -> None:
        """is_connected passes the correct user_id to the repo."""
        token_repo.get_by_user.return_value = None

        await manager.is_connected("user-42")
        token_repo.get_by_user.assert_called_once_with("user-42")
