"""Repository for the slack_oauth_config table."""

from __future__ import annotations

import contextlib

from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql

_SINGLETON_ID = "slack-oauth-config"


class SlackOAuthConfigRepository(BaseRepository):
    """CRUD operations for the slack_oauth_config singleton."""

    TABLE = "slack_oauth_config"

    async def get(self) -> dict | None:
        """Fetch the single OAuth config row, or None."""
        rows = await self._execute(f"SELECT * FROM {self.TABLE} LIMIT 1")
        if rows:
            return rows[0]

        from neura.config import get_settings
        from neura.slack.crypto import encrypt_token

        settings = get_settings()
        if not settings.SLACK_OAUTH_CLIENT_ID or not settings.SLACK_OAUTH_CLIENT_SECRET:
            return None

        from neura.slack.oauth import _DEFAULT_BOT_SCOPES

        return {
            "id": _SINGLETON_ID,
            "client_id": settings.SLACK_OAUTH_CLIENT_ID,
            "client_secret": encrypt_token(settings.SLACK_OAUTH_CLIENT_SECRET),
            "signing_secret": "",
            "redirect_uri": settings.SLACK_OAUTH_REDIRECT_URI,
            "bot_scopes": _DEFAULT_BOT_SCOPES,
            "user_scopes": "",
            "bot_access_token": "",
            "app_token": "",
        }

    async def upsert(
        self,
        *,
        client_id: str,
        client_secret: str,
        signing_secret: str = "",
        redirect_uri: str = "",
        bot_scopes: str = "",
        user_scopes: str = "",
        bot_access_token: str = "",
        app_token: str = "",
    ) -> dict:
        """Insert or update the OAuth config singleton (atomic)."""
        existing = await self.get()
        row_id = existing["id"] if existing else _SINGLETON_ID

        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=[
                "id",
                "client_id",
                "client_secret",
                "signing_secret",
                "redirect_uri",
                "bot_scopes",
                "user_scopes",
                "bot_access_token",
                "app_token",
            ],
            conflict_columns=["id"],
            update_columns=[
                "client_id",
                "client_secret",
                "signing_secret",
                "redirect_uri",
                "bot_scopes",
                "user_scopes",
                "bot_access_token",
                "app_token",
            ],
            dialect=self._dialect,
        )
        await self._execute(
            sql,
            (
                row_id,
                client_id,
                client_secret,
                signing_secret,
                redirect_uri,
                bot_scopes,
                user_scopes,
                bot_access_token,
                app_token,
            ),
        )
        return {
            "id": row_id,
            "client_id": client_id,
            "client_secret": client_secret,
            "signing_secret": signing_secret,
            "redirect_uri": redirect_uri,
            "bot_scopes": bot_scopes,
            "user_scopes": user_scopes,
            "bot_access_token": bot_access_token,
            "app_token": app_token,
        }

    async def get_workspace_tokens(self) -> dict[str, str]:
        """Return decrypted workspace-level tokens (bot, signing_secret, app).

        Returns a dict with keys ``bot_access_token``, ``signing_secret``,
        ``app_token``.  Missing or un-decryptable values are empty strings.
        """
        config = await self.get()
        result = {"bot_access_token": "", "signing_secret": "", "app_token": ""}
        if not config:
            return result

        from neura.slack.crypto import decrypt_token

        for key in result:
            encrypted = config.get(key, "")
            if encrypted:
                with contextlib.suppress(Exception):
                    result[key] = decrypt_token(encrypted)
        return result
