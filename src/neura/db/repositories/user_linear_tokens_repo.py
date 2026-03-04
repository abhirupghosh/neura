"""Repository for the user_linear_tokens table."""

from __future__ import annotations

import uuid

from neura.db.repositories.base import BaseRepository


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
        """Insert or update tokens for a user."""
        existing = await self.get_by_user(user_id)
        if existing:
            await self._execute(
                f"UPDATE {self.TABLE} SET linear_user_id=%s, access_token=%s, "
                "refresh_token=%s, token_expires_at=%s, scopes=%s WHERE user_id=%s",
                (linear_user_id, access_token, refresh_token, token_expires_at, scopes, user_id),
            )
            return {
                **existing,
                "linear_user_id": linear_user_id,
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_expires_at": token_expires_at,
                "scopes": scopes,
            }

        row_id = str(uuid.uuid4())
        await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(id, user_id, linear_user_id, access_token, refresh_token, token_expires_at, scopes)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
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
