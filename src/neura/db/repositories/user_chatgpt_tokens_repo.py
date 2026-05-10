"""Repository for the user_chatgpt_tokens table."""

from __future__ import annotations

import uuid

from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql


class UserChatGPTTokensRepository(BaseRepository):
    """CRUD operations for per-user ChatGPT subscription tokens."""

    TABLE = "user_chatgpt_tokens"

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
        chatgpt_user_id: str = "",
        id_token: str,
        access_token: str,
        token_expires_at: str | None = None,
    ) -> dict:
        """Insert or update tokens for a user.

        Raises ValueError if the chatgpt_user_id is already connected to a
        different Neura user (prevents silent credential overwrite).
        """
        if chatgpt_user_id:
            existing = await self.get_by_chatgpt_user_id(chatgpt_user_id)
            if existing and existing["user_id"] != user_id:
                raise ValueError(
                    f"ChatGPT account {chatgpt_user_id} is already connected to another user"
                )

        row_id = str(uuid.uuid4())
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=[
                "id",
                "user_id",
                "chatgpt_user_id",
                "id_token",
                "access_token",
                "token_expires_at",
            ],
            conflict_columns=["user_id"],
            update_columns=[
                "chatgpt_user_id",
                "id_token",
                "access_token",
                "token_expires_at",
            ],
            dialect=self._dialect,
        )
        await self._execute(
            sql,
            # Store None (SQL NULL) instead of empty string so the unique index
            # doesn't collide when multiple users have no chatgpt_user_id.
            (row_id, user_id, chatgpt_user_id or None, id_token, access_token, token_expires_at),
        )
        return await self.get_by_user(user_id) or {
            "user_id": user_id,
            "chatgpt_user_id": chatgpt_user_id,
        }

    async def get_by_chatgpt_user_id(self, chatgpt_user_id: str) -> dict | None:
        """Fetch token row by ChatGPT user ID, or None."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE chatgpt_user_id = %s",
            (chatgpt_user_id,),
        )
        return rows[0] if rows else None

    async def delete(self, user_id: str) -> None:
        """Delete all tokens for a user."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE user_id = %s",
            (user_id,),
        )
