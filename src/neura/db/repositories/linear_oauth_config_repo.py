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
        return rows[0] if rows else None

    async def upsert(
        self,
        *,
        client_id: str,
        client_secret: str,
        webhook_secret: str = "",
        redirect_uri: str = "",
    ) -> dict:
        """Insert or update the OAuth config singleton (atomic)."""
        # If a row already exists with a legacy UUID id, update it directly.
        existing = await self.get()
        row_id = existing["id"] if existing else _SINGLETON_ID

        await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(id, client_id, client_secret, webhook_secret, redirect_uri)"
            " VALUES (%s, %s, %s, %s, %s)"
            " ON DUPLICATE KEY UPDATE"
            " client_id=VALUES(client_id),"
            " client_secret=VALUES(client_secret),"
            " webhook_secret=VALUES(webhook_secret),"
            " redirect_uri=VALUES(redirect_uri)",
            (row_id, client_id, client_secret, webhook_secret, redirect_uri),
        )
        return {
            "id": row_id,
            "client_id": client_id,
            "client_secret": client_secret,
            "webhook_secret": webhook_secret,
            "redirect_uri": redirect_uri,
        }
