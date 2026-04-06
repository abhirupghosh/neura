"""Repository for the linear_oauth_config table."""

from __future__ import annotations

from neura.db.repositories.base import BaseRepository

# Fixed ID for the singleton row. Using a well-known value lets
# INSERT ... ON DUPLICATE KEY UPDATE work atomically.
_SINGLETON_ID = "linear-oauth-config"


class LinearOAuthConfigRepository(BaseRepository):
    """CRUD operations for the linear_oauth_config singleton."""

    TABLE = "linear_oauth_config"

    async def get(self) -> dict | None:
        """Fetch the single OAuth config row, or None."""
        rows = await self._execute(f"SELECT * FROM {self.TABLE} LIMIT 1")
        if rows:
            return rows[0]

        from neura.config import get_settings
        from neura.linear.crypto import encrypt_token

        settings = get_settings()
        if not settings.LINEAR_OAUTH_CLIENT_ID or not settings.LINEAR_OAUTH_CLIENT_SECRET:
            return None

        return {
            "id": _SINGLETON_ID,
            "client_id": settings.LINEAR_OAUTH_CLIENT_ID,
            "client_secret": encrypt_token(settings.LINEAR_OAUTH_CLIENT_SECRET),
            "webhook_secret": (
                encrypt_token(settings.LINEAR_WEBHOOK_SECRET)
                if settings.LINEAR_WEBHOOK_SECRET
                else ""
            ),
            "redirect_uri": settings.LINEAR_OAUTH_REDIRECT_URI,
            "workspace_api_key": "",
        }

    async def upsert(
        self,
        *,
        client_id: str,
        client_secret: str,
        webhook_secret: str = "",
        redirect_uri: str = "",
        workspace_api_key: str = "",
    ) -> dict:
        """Insert or update the OAuth config singleton (atomic)."""
        # If a row already exists with a legacy UUID id, update it directly.
        existing = await self.get()
        row_id = existing["id"] if existing else _SINGLETON_ID

        await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(id, client_id, client_secret, webhook_secret, redirect_uri, workspace_api_key)"
            " VALUES (%s, %s, %s, %s, %s, %s)"
            " ON DUPLICATE KEY UPDATE"
            " client_id=VALUES(client_id),"
            " client_secret=VALUES(client_secret),"
            " webhook_secret=VALUES(webhook_secret),"
            " redirect_uri=VALUES(redirect_uri),"
            " workspace_api_key=VALUES(workspace_api_key)",
            (row_id, client_id, client_secret, webhook_secret, redirect_uri, workspace_api_key),
        )
        return {
            "id": row_id,
            "client_id": client_id,
            "client_secret": client_secret,
            "webhook_secret": webhook_secret,
            "redirect_uri": redirect_uri,
            "workspace_api_key": workspace_api_key,
        }

    async def get_workspace_api_key(self) -> str | None:
        """Return the decrypted workspace API key, or None if not set."""
        config = await self.get()
        if not config:
            return None
        encrypted = config.get("workspace_api_key", "")
        if not encrypted:
            return None
        from neura.linear.crypto import decrypt_token

        try:
            return decrypt_token(encrypted)
        except Exception:
            return None
