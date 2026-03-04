"""Repository for the linear_oauth_config table."""

from __future__ import annotations

import uuid

from neura.db.repositories.base import BaseRepository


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
        """Insert or update the OAuth config singleton."""
        existing = await self.get()
        if existing:
            await self._execute(
                f"UPDATE {self.TABLE} SET client_id=%s, client_secret=%s, "
                "webhook_secret=%s, redirect_uri=%s WHERE id=%s",
                (client_id, client_secret, webhook_secret, redirect_uri, existing["id"]),
            )
            return {
                **existing,
                "client_id": client_id,
                "client_secret": client_secret,
                "webhook_secret": webhook_secret,
                "redirect_uri": redirect_uri,
            }

        row_id = str(uuid.uuid4())
        await self._execute(
            f"INSERT INTO {self.TABLE} (id, client_id, client_secret, webhook_secret, redirect_uri)"
            " VALUES (%s, %s, %s, %s, %s)",
            (row_id, client_id, client_secret, webhook_secret, redirect_uri),
        )
        return {
            "id": row_id,
            "client_id": client_id,
            "client_secret": client_secret,
            "webhook_secret": webhook_secret,
            "redirect_uri": redirect_uri,
        }
