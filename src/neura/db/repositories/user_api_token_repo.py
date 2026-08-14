"""Repository for the ``user_api_tokens`` table."""

from __future__ import annotations

from typing import Any

from neura.db.models.user_api_token import (
    MAX_ACTIVE_API_TOKENS,
    ApiTokenCapExceededError,
    UserApiToken,
    fingerprint_api_token,
    hash_api_token,
    normalize_token_name,
)
from neura.db.repositories.base import BaseRepository


def _row_to_model(row: dict[str, Any]) -> UserApiToken:
    return UserApiToken(
        id=row["id"],
        user_id=row["user_id"],
        name=row["name"],
        token_hash=row["token_hash"],
        fingerprint=row["fingerprint"],
        issued_at=row["issued_at"],
        last_used_at=row.get("last_used_at"),
        revoked_at=row.get("revoked_at"),
        created_at=row["created_at"],
    )


class UserApiTokenRepository(BaseRepository):
    """CRUD for hashed per-user API tokens."""

    TABLE = "user_api_tokens"

    async def count_active(self, user_id: str) -> int:
        """Return the number of non-revoked tokens for *user_id*."""
        rows = await self._execute(
            f"SELECT COUNT(*) AS n FROM {self.TABLE} WHERE user_id = %s AND revoked_at IS NULL",
            (user_id,),
        )
        if not rows:
            return 0
        return int(rows[0]["n"])

    async def list_active(self, user_id: str) -> list[UserApiToken]:
        """Active tokens for *user_id*, newest first."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE user_id = %s AND revoked_at IS NULL "
            "ORDER BY issued_at DESC",
            (user_id,),
        )
        return [_row_to_model(row) for row in rows]

    async def get_newest_active(self, user_id: str) -> UserApiToken | None:
        """Most recently issued active token, or None."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE user_id = %s AND revoked_at IS NULL "
            "ORDER BY issued_at DESC LIMIT 1",
            (user_id,),
        )
        return _row_to_model(rows[0]) if rows else None

    async def get_for_user(self, token_id: str, user_id: str) -> UserApiToken | None:
        """Fetch a token owned by *user_id*, including revoked rows."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s AND user_id = %s",
            (token_id, user_id),
        )
        return _row_to_model(rows[0]) if rows else None

    async def get_by_hash(self, token_hash: str) -> UserApiToken | None:
        """Fetch an active token by its SHA-256 hex."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE token_hash = %s AND revoked_at IS NULL",
            (token_hash,),
        )
        return _row_to_model(rows[0]) if rows else None

    async def create(
        self,
        *,
        user_id: str,
        raw_token: str,
        name: str | None = None,
    ) -> UserApiToken:
        """Insert a hashed token. Raises ``ApiTokenCapExceededError`` at the cap."""
        if await self.count_active(user_id) >= MAX_ACTIVE_API_TOKENS:
            raise ApiTokenCapExceededError(MAX_ACTIVE_API_TOKENS)

        token_id = UserApiToken.generate_id()
        token_hash = hash_api_token(raw_token)
        fingerprint = fingerprint_api_token(raw_token)
        display_name = normalize_token_name(name)
        rows = await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(id, user_id, name, token_hash, fingerprint, issued_at, created_at) "
            "VALUES (%s, %s, %s, %s, %s, NOW(), NOW()) "
            "RETURNING *",
            (token_id, user_id, display_name, token_hash, fingerprint),
        )
        return _row_to_model(rows[0])

    async def revoke(self, token_id: str, user_id: str) -> bool | None:
        """Soft-revoke one token owned by *user_id*.

        Returns ``True`` when the row is now revoked (including already-revoked),
        or ``None`` when the id is missing or owned by someone else.
        """
        existing = await self.get_for_user(token_id, user_id)
        if existing is None:
            return None
        if existing.revoked_at is not None:
            return True
        await self._execute(
            f"UPDATE {self.TABLE} SET revoked_at = NOW() "
            "WHERE id = %s AND user_id = %s AND revoked_at IS NULL",
            (token_id, user_id),
        )
        return True

    async def revoke_all(self, user_id: str) -> int:
        """Soft-revoke every active token for *user_id*. Returns the count."""
        rows = await self._execute(
            f"UPDATE {self.TABLE} SET revoked_at = NOW() "
            "WHERE user_id = %s AND revoked_at IS NULL "
            "RETURNING id",
            (user_id,),
        )
        return len(rows)

    async def touch_last_used(self, token_hash: str) -> None:
        """Stamp ``last_used_at`` at most once per 5 minutes."""
        await self._execute(
            f"UPDATE {self.TABLE} SET last_used_at = NOW() "
            "WHERE token_hash = %s AND revoked_at IS NULL "
            "AND (last_used_at IS NULL "
            "OR last_used_at < NOW() - INTERVAL '5 minutes')",
            (token_hash,),
        )
