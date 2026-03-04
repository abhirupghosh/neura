"""Token manager for Linear OAuth access tokens."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import structlog

from neura.linear.crypto import decrypt_token, encrypt_token
from neura.linear.errors import LinearAuthError

if TYPE_CHECKING:
    from neura.db.repositories.linear_oauth_config_repo import LinearOAuthConfigRepository
    from neura.db.repositories.user_linear_tokens_repo import UserLinearTokensRepository

logger = structlog.get_logger(__name__)

_REFRESH_MARGIN = timedelta(minutes=5)


class TokenManager:
    """Manage Linear OAuth tokens with automatic refresh.

    Handles encryption/decryption and auto-refreshes expired tokens.
    """

    def __init__(
        self,
        *,
        token_repo: UserLinearTokensRepository,
        config_repo: LinearOAuthConfigRepository,
    ) -> None:
        self._token_repo = token_repo
        self._config_repo = config_repo

    async def get_valid_token(self, user_id: str) -> str:
        """Get a valid access token for the user, auto-refreshing if needed.

        Args:
            user_id: The user's internal ID.

        Returns:
            A decrypted, valid access token string.

        Raises:
            LinearAuthError: If user has no tokens or refresh fails.
        """
        token_row = await self._token_repo.get_by_user(user_id)
        if not token_row:
            raise LinearAuthError("User is not connected to Linear")

        access_token = decrypt_token(token_row["access_token"])

        # Check if token needs refresh
        expires_at = token_row.get("token_expires_at")
        if expires_at and self._needs_refresh(expires_at):
            logger.info("linear.token_refresh", user_id=user_id)
            access_token = await self._refresh(user_id, token_row)

        return access_token

    def _needs_refresh(self, expires_at: datetime | str) -> bool:
        """Check if the token expires within the refresh margin."""
        if isinstance(expires_at, str):
            try:
                expires_at = datetime.fromisoformat(expires_at)
            except ValueError:
                return False

        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)

        return datetime.now(UTC) >= (expires_at - _REFRESH_MARGIN)

    async def _refresh(self, user_id: str, token_row: dict) -> str:
        """Refresh the access token and update the database.

        Returns:
            The new decrypted access token.
        """
        from neura.linear.oauth import LinearOAuth

        config = await self._config_repo.get()
        if not config:
            raise LinearAuthError("Linear OAuth is not configured")

        refresh_token_encrypted = token_row.get("refresh_token", "")
        if not refresh_token_encrypted:
            raise LinearAuthError("No refresh token available")

        refresh_token = decrypt_token(refresh_token_encrypted)

        oauth = LinearOAuth(
            client_id=config["client_id"],
            client_secret=decrypt_token(config["client_secret"]),
            redirect_uri=config.get("redirect_uri", ""),
        )

        try:
            result = await oauth.refresh_token(refresh_token)
        except Exception as exc:
            raise LinearAuthError(f"Token refresh failed: {exc}") from exc

        new_access_token = result["access_token"]
        new_refresh_token = result.get("refresh_token", "")
        expires_in = result.get("expires_in", 0)

        expires_at_str = None
        if expires_in:
            expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)
            expires_at_str = expires_at.isoformat()

        await self._token_repo.upsert(
            user_id=user_id,
            linear_user_id=token_row.get("linear_user_id", ""),
            access_token=encrypt_token(new_access_token),
            refresh_token=(
                encrypt_token(new_refresh_token)
                if new_refresh_token
                else token_row.get("refresh_token", "")
            ),
            token_expires_at=expires_at_str,
            scopes=token_row.get("scopes", ""),
        )

        logger.info("linear.token_refreshed", user_id=user_id)
        return new_access_token
