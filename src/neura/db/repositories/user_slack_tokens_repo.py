"""Repository for the user_slack_tokens table."""

from __future__ import annotations

import uuid

from neura.db.repositories.base import BaseRepository


class UserSlackTokensRepository(BaseRepository):
    """CRUD operations for per-user Slack OAuth tokens."""

    TABLE = "user_slack_tokens"

    async def get_by_user(self, user_id: str) -> dict | None:
        """Fetch token row for a user, or None."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE user_id = %s",
            (user_id,),
        )
        return rows[0] if rows else None

    async def upsert(
        self,
        *,
        user_id: str,
        slack_user_id: str = "",
        slack_team_id: str = "",
        slack_team_name: str = "",
        bot_access_token: str,
        user_access_token: str = "",
        bot_scopes: str = "",
        user_scopes: str = "",
    ) -> dict:
        """Insert or update tokens for a user (atomic via UNIQUE user_id)."""
        row_id = str(uuid.uuid4())
        await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(id, user_id, slack_user_id, slack_team_id, slack_team_name,"
            " bot_access_token, user_access_token, bot_scopes, user_scopes)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " ON DUPLICATE KEY UPDATE"
            " slack_user_id=VALUES(slack_user_id),"
            " slack_team_id=VALUES(slack_team_id),"
            " slack_team_name=VALUES(slack_team_name),"
            " bot_access_token=VALUES(bot_access_token),"
            " user_access_token=VALUES(user_access_token),"
            " bot_scopes=VALUES(bot_scopes),"
            " user_scopes=VALUES(user_scopes)",
            (
                row_id,
                user_id,
                slack_user_id,
                slack_team_id,
                slack_team_name,
                bot_access_token,
                user_access_token,
                bot_scopes,
                user_scopes,
            ),
        )
        return {
            "id": row_id,
            "user_id": user_id,
            "slack_user_id": slack_user_id,
            "slack_team_id": slack_team_id,
            "slack_team_name": slack_team_name,
            "bot_access_token": bot_access_token,
            "user_access_token": user_access_token,
            "bot_scopes": bot_scopes,
            "user_scopes": user_scopes,
        }

    async def get_by_slack_user_id(self, slack_user_id: str) -> dict | None:
        """Fetch token row by Slack user ID, or None."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE slack_user_id = %s",
            (slack_user_id,),
        )
        return rows[0] if rows else None

    async def delete(self, user_id: str) -> None:
        """Delete all tokens for a user."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE user_id = %s",
            (user_id,),
        )
