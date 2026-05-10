"""Repository for the user_linear_tokens table."""

from __future__ import annotations

import uuid

from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql


class UserLinearTokensRepository(BaseRepository):
    """CRUD operations for per-user Linear OAuth tokens."""

    TABLE = "user_linear_tokens"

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
        linear_user_id: str = "",
        access_token: str,
        refresh_token: str = "",
        token_expires_at: str | None = None,
        scopes: str = "",
    ) -> dict:
        """Insert or update tokens for a user (atomic via UNIQUE user_id)."""
        row_id = str(uuid.uuid4())
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=[
                "id",
                "user_id",
                "linear_user_id",
                "access_token",
                "refresh_token",
                "token_expires_at",
                "scopes",
            ],
            conflict_columns=["user_id"],
            update_columns=[
                "linear_user_id",
                "access_token",
                "refresh_token",
                "token_expires_at",
                "scopes",
            ],
            dialect=self._dialect,
        )
        await self._execute(
            sql,
            (
                row_id,
                user_id,
                linear_user_id,
                access_token,
                refresh_token,
                token_expires_at,
                scopes,
            ),
        )
        return {
            "id": row_id,
            "user_id": user_id,
            "linear_user_id": linear_user_id,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_expires_at": token_expires_at,
            "scopes": scopes,
        }

    async def delete(self, user_id: str) -> None:
        """Delete all tokens for a user."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE user_id = %s",
            (user_id,),
        )
