"""Repository for the github_app_config table."""

from __future__ import annotations

from typing import Any

from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql

_SINGLETON_ID = "github-app-config"


class GitHubAppConfigRepo(BaseRepository):
    """CRUD operations for the github_app_config singleton."""

    TABLE = "github_app_config"

    async def get(self) -> dict[str, Any] | None:
        """Fetch the single GitHub App config row, or None."""
        rows = await self._execute(f"SELECT * FROM {self.TABLE} LIMIT 1")
        return rows[0] if rows else None

    async def upsert(
        self,
        *,
        app_id: str,
        app_name: str,
        app_slug: str,
        client_id: str,
        client_secret_enc: str,
        private_key_enc: str,
        webhook_secret_enc: str,
    ) -> None:
        """Insert or update the GitHub App config singleton (atomic).

        Encrypted columns (``client_secret``, ``private_key``,
        ``webhook_secret``) are expected to be Fernet-encrypted by the caller
        via ``neura/github/crypto.py``.
        """
        existing = await self.get()
        row_id = existing["id"] if existing else _SINGLETON_ID

        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=[
                "id",
                "app_id",
                "app_name",
                "app_slug",
                "client_id",
                "client_secret",
                "private_key",
                "webhook_secret",
            ],
            conflict_columns=["id"],
            update_columns=[
                "app_id",
                "app_name",
                "app_slug",
                "client_id",
                "client_secret",
                "private_key",
                "webhook_secret",
            ],
            dialect=self._dialect,
        )
        await self._execute(
            sql,
            (
                row_id,
                app_id,
                app_name,
                app_slug,
                client_id,
                client_secret_enc,
                private_key_enc,
                webhook_secret_enc,
            ),
        )
