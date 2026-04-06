"""Token manager for ChatGPT subscription JWT tokens."""

from __future__ import annotations

from typing import TYPE_CHECKING

import structlog

from neura.codex.crypto import decrypt_token, encrypt_token
from neura.errors import CodexAuthError

if TYPE_CHECKING:
    from neura.db.repositories.user_chatgpt_tokens_repo import UserChatGPTTokensRepository

logger = structlog.get_logger(__name__)


class ChatGPTTokenManager:
    """Manage ChatGPT subscription JWT tokens.

    Unlike Linear/Slack OAuth, ChatGPT tokens are refreshed client-side
    (the browser re-authenticates). The server only stores and retrieves them.
    """

    def __init__(self, *, token_repo: UserChatGPTTokensRepository) -> None:
        self._token_repo = token_repo

    async def get_tokens(self, user_id: str) -> tuple[str, str]:
        """Return (id_token, access_token) decrypted.

        Raises:
            CodexAuthError: If user has no stored ChatGPT tokens.
        """
        token_row = await self._token_repo.get_by_user(user_id)
        if not token_row:
            raise CodexAuthError("User is not connected to ChatGPT")

        id_token = decrypt_token(token_row["id_token"])
        access_token = decrypt_token(token_row["access_token"])
        return id_token, access_token

    async def store_tokens(
        self,
        user_id: str,
        id_token: str,
        access_token: str,
        chatgpt_user_id: str = "",
        token_expires_at: str | None = None,
    ) -> None:
        """Encrypt and persist tokens."""
        await self._token_repo.upsert(
            user_id=user_id,
            chatgpt_user_id=chatgpt_user_id,
            id_token=encrypt_token(id_token),
            access_token=encrypt_token(access_token),
            token_expires_at=token_expires_at,
        )
        logger.info("codex.tokens_stored", user_id=user_id, chatgpt_user_id=chatgpt_user_id)

    async def delete_tokens(self, user_id: str) -> None:
        """Remove stored tokens."""
        await self._token_repo.delete(user_id)
        logger.info("codex.tokens_deleted", user_id=user_id)

    async def is_connected(self, user_id: str) -> bool:
        """Check if user has stored ChatGPT tokens."""
        token_row = await self._token_repo.get_by_user(user_id)
        return token_row is not None
