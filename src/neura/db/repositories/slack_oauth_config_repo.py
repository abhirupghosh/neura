"""Repository for the slack_oauth_config table."""

from __future__ import annotations

from neura.db.repositories.base import BaseRepository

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
    ) -> dict:
        """Insert or update the OAuth config singleton (atomic)."""
        existing = await self.get()
        row_id = existing["id"] if existing else _SINGLETON_ID

        await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(id, client_id, client_secret, signing_secret, redirect_uri, bot_scopes, user_scopes)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)"
            " ON DUPLICATE KEY UPDATE"
            " client_id=VALUES(client_id),"
            " client_secret=VALUES(client_secret),"
            " signing_secret=VALUES(signing_secret),"
            " redirect_uri=VALUES(redirect_uri),"
            " bot_scopes=VALUES(bot_scopes),"
            " user_scopes=VALUES(user_scopes)",
            (
                row_id,
                client_id,
                client_secret,
                signing_secret,
                redirect_uri,
                bot_scopes,
                user_scopes,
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
        }
