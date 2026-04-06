"""Repository for the user_devin_tokens table."""

from __future__ import annotations

import uuid

from neura.db.repositories.base import BaseRepository


class UserDevinTokensRepository(BaseRepository):
    """CRUD operations for per-user Devin API keys."""

    TABLE = "user_devin_tokens"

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
        devin_org_id: str = "",
        api_key: str,
        devin_principal_name: str = "",
        devin_principal_type: str = "",
    ) -> dict:
        """Insert or update Devin API key for a user (atomic via UNIQUE user_id)."""
        row_id = str(uuid.uuid4())
        await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(id, user_id, devin_org_id, api_key, devin_principal_name, devin_principal_type)"
            " VALUES (%s, %s, %s, %s, %s, %s)"
            " ON DUPLICATE KEY UPDATE"
            " devin_org_id=VALUES(devin_org_id),"
            " api_key=VALUES(api_key),"
            " devin_principal_name=VALUES(devin_principal_name),"
            " devin_principal_type=VALUES(devin_principal_type)",
            (
                row_id,
                user_id,
                devin_org_id,
                api_key,
                devin_principal_name,
                devin_principal_type,
            ),
        )
        return {
            "id": row_id,
            "user_id": user_id,
            "devin_org_id": devin_org_id,
            "api_key": api_key,
            "devin_principal_name": devin_principal_name,
            "devin_principal_type": devin_principal_type,
        }

    async def delete(self, user_id: str) -> None:
        """Delete all tokens for a user."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE user_id = %s",
            (user_id,),
        )
