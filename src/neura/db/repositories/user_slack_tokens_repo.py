"""Repository for the user_slack_tokens table."""

from __future__ import annotations

import uuid

from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql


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
        """Insert or update tokens for a user.

        Raises ValueError if the slack_user_id is already connected to a
        different Neura user (prevents silent credential overwrite when
        two unique indexes conflict on different columns).
        """
        # Guard: prevent slack_user_id from being silently stolen by a
        # different user via ON DUPLICATE KEY UPDATE on the wrong index.
        if slack_user_id:
            existing = await self.get_by_slack_user_id(slack_user_id)
            if existing and existing["user_id"] != user_id:
                raise ValueError(
                    f"Slack account {slack_user_id} is already connected to another user"
                )

        row_id = str(uuid.uuid4())
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=[
                "id",
                "user_id",
                "slack_user_id",
                "slack_team_id",
                "slack_team_name",
                "bot_access_token",
                "user_access_token",
                "bot_scopes",
                "user_scopes",
            ],
            conflict_columns=["user_id"],
            update_columns=[
                "slack_user_id",
                "slack_team_id",
                "slack_team_name",
                "bot_access_token",
                "user_access_token",
                "bot_scopes",
                "user_scopes",
            ],
            dialect=self._dialect,
        )
        await self._execute(
            sql,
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
        # Return the actual DB row (handles both insert and ON DUPLICATE KEY UPDATE)
        return await self.get_by_user(user_id) or {
            "user_id": user_id,
            "slack_user_id": slack_user_id,
            "slack_team_id": slack_team_id,
            "slack_team_name": slack_team_name,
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
