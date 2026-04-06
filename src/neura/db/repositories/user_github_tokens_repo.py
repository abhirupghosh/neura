"""Repository for the user_github_tokens table."""

from __future__ import annotations

import uuid

from neura.db.repositories.base import BaseRepository


class UserGitHubTokensRepository(BaseRepository):
    """CRUD operations for per-user GitHub OAuth tokens."""

    TABLE = "user_github_tokens"

    async def get_by_user(self, user_id: str) -> dict | None:
        """Fetch token row for a user, or None."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE user_id = %s",
            (user_id,),
        )
        return rows[0] if rows else None

    async def get_by_github_user_id(self, github_user_id: str) -> dict | None:
        """Fetch token row by GitHub user ID, or None."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE github_user_id = %s",
            (github_user_id,),
        )
        return rows[0] if rows else None

    async def upsert(
        self,
        *,
        user_id: str,
        github_user_id: str = "",
        github_login: str = "",
        access_token: str,
        scopes: str = "",
    ) -> dict:
        """Insert or update tokens for a user (atomic via UNIQUE user_id)."""
        if github_user_id:
            existing = await self.get_by_github_user_id(github_user_id)
            if existing and existing["user_id"] != user_id:
                raise ValueError(
                    f"GitHub account {github_user_id} is already connected to another user"
                )

        row_id = str(uuid.uuid4())
        await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(id, user_id, github_user_id, github_login, access_token, scopes)"
            " VALUES (%s, %s, %s, %s, %s, %s)"
            " ON DUPLICATE KEY UPDATE"
            " github_user_id=VALUES(github_user_id),"
            " github_login=VALUES(github_login),"
            " access_token=VALUES(access_token),"
            " scopes=VALUES(scopes)",
            (row_id, user_id, github_user_id or None, github_login, access_token, scopes),
        )
        return {
            "id": row_id,
            "user_id": user_id,
            "github_user_id": github_user_id,
            "github_login": github_login,
            "access_token": access_token,
            "scopes": scopes,
        }

    async def delete(self, user_id: str) -> None:
        """Delete all tokens for a user."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE user_id = %s",
            (user_id,),
        )
