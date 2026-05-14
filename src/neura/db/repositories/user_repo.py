"""User repository for CRUD operations on the users table."""

from __future__ import annotations

import json
from typing import Any

from neura.db.models.user import User
from neura.db.repositories.base import BaseRepository


class UserRepository(BaseRepository):
    """CRUD operations for the users table."""

    TABLE = "users"

    async def get_model_reasoning_prefs(self, user_id: str) -> dict[str, Any]:
        """Return the user's sticky chat model/reasoning preferences."""
        rows = await self._execute(
            f"SELECT model_reasoning_prefs FROM {self.TABLE} WHERE id = %s",
            (user_id,),
        )
        if not rows:
            return {}
        raw = rows[0].get("model_reasoning_prefs")
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str) and raw:
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                return {}
            return parsed if isinstance(parsed, dict) else {}
        return {}

    async def set_model_reasoning_prefs(
        self,
        user_id: str,
        prefs: dict[str, Any],
    ) -> None:
        """Persist the user's sticky chat model/reasoning preferences."""
        await self._execute(
            f"UPDATE {self.TABLE} SET model_reasoning_prefs = %s WHERE id = %s",
            (json.dumps(prefs), user_id),
        )

    async def create(self, user: User) -> User:
        """Insert a new user row."""
        await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(id, email, name, password_hash, api_token, role, agent_slot, is_active) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                user.id,
                user.email,
                user.name,
                user.password_hash,
                user.api_token,
                user.role,
                user.agent_slot,
                user.is_active,
            ),
        )
        return user

    async def get_by_email(self, email: str) -> User | None:
        """Fetch an active user by email address."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE email = %s AND is_active = TRUE",
            (email,),
        )
        return User(**rows[0]) if rows else None

    async def get_by_email_any_status(self, email: str) -> User | None:
        """Fetch a user by email, including soft-deleted rows."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE email = %s",
            (email,),
        )
        return User(**rows[0]) if rows else None

    async def get_by_api_token(self, token: str) -> User | None:
        """Fetch an active user by API token."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE api_token = %s AND is_active = TRUE",
            (token,),
        )
        return User(**rows[0]) if rows else None

    async def get_by_id(self, user_id: str) -> User | None:
        """Fetch a user by primary key."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (user_id,),
        )
        return User(**rows[0]) if rows else None

    async def update_api_token(self, user_id: str, token: str) -> None:
        """Set the user's personal API token and stamp issued_at to NOW().

        Used by the self-service /api/me/api-token mint+rotate endpoint. Any
        previous token is silently replaced — rotation is idempotent.
        """
        await self._execute(
            f"UPDATE {self.TABLE} SET api_token = %s, api_token_issued_at = NOW() WHERE id = %s",
            (token, user_id),
        )

    async def clear_api_token(self, user_id: str) -> None:
        """Revoke the user's personal API token. Idempotent."""
        await self._execute(
            f"UPDATE {self.TABLE} SET api_token = NULL, api_token_issued_at = NULL WHERE id = %s",
            (user_id,),
        )

    async def get_by_agent_slot(self, slot: str) -> User | None:
        """Fetch an active user by agent slot."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE agent_slot = %s AND is_active = TRUE",
            (slot,),
        )
        return User(**rows[0]) if rows else None

    async def delete_by_agent_slot(self, slot: str) -> None:
        """Soft-delete all users for an agent slot (used during teardown)."""
        await self._execute(
            f"UPDATE {self.TABLE} SET is_active = FALSE WHERE agent_slot = %s",
            (slot,),
        )

    async def reactivate(self, user_id: str, *, name: str, role: str) -> User | None:
        """Reactivate a soft-deleted user row and refresh proxy-managed fields."""
        await self._execute(
            f"UPDATE {self.TABLE} "
            "SET name = %s, role = %s, is_active = TRUE, updated_at = NOW() "
            "WHERE id = %s",
            (name, role, user_id),
        )
        return await self.get_by_id(user_id)

    async def list_active(self) -> list[dict]:
        """List all active users."""
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE is_active = TRUE ORDER BY created_at DESC"
        )

    async def search_active(self, query: str = "", limit: int = 20) -> list[dict]:
        """Search active users by name or email for membership autocomplete."""
        stripped = query.strip()
        escaped = stripped.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        return await self._execute(
            f"SELECT id, email, name, role FROM {self.TABLE} "
            "WHERE is_active = TRUE "
            "AND (%s = '' OR email LIKE %s ESCAPE '\\\\' OR name LIKE %s ESCAPE '\\\\') "
            "ORDER BY name, email LIMIT %s",
            (stripped, like, like, limit),
        )
