"""User repository for CRUD operations on the users table."""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import structlog

from neura.db.models.user import User
from neura.db.models.user_api_token import hash_api_token
from neura.db.repositories.base import BaseRepository

logger = structlog.get_logger(__name__)


_USER_FIELDS = frozenset(f.name for f in dataclasses.fields(User))


def _row_to_user(row: dict) -> User:
    """Build a :class:`User` from a ``SELECT *`` row, ignoring unknown columns.

    A column added by a migration that ships ahead of (or without) the matching
    dataclass field would otherwise make ``User(**row)`` raise on every lookup —
    by id, email, token and slot — i.e. break authentication for everyone
    until the code catches up.
    """
    return User(**{k: v for k, v in row.items() if k in _USER_FIELDS})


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
        return _row_to_user(rows[0]) if rows else None

    async def get_by_email_any_status(self, email: str) -> User | None:
        """Fetch a user by email, including soft-deleted rows."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE email = %s",
            (email,),
        )
        return _row_to_user(rows[0]) if rows else None

    async def get_by_api_token(self, token: str) -> User | None:
        """Fetch an active user by personal API token.

        Looks up the SHA-256 of *token* in ``user_api_tokens`` first. A
        matching hash is terminal: a revoked row or inactive user is a
        hard deny and the leftover ``users.api_token`` column is not
        consulted. Only an unknown hash falls back to that column so
        un-backfilled rows still authenticate.
        """
        token_hash = hash_api_token(token)
        rows = await self._execute(
            f"SELECT u.*, t.revoked_at AS token_revoked_at FROM {self.TABLE} u "
            "JOIN user_api_tokens t ON t.user_id = u.id "
            "WHERE t.token_hash = %s",
            (token_hash,),
        )
        if rows:
            payload = dict(rows[0])
            revoked_at = payload.pop("token_revoked_at", None)
            if revoked_at is not None or not payload.get("is_active"):
                logger.info(
                    "auth.api_token_hash_denied",
                    user_id=str(payload.get("id", ""))[:8],
                    revoked=revoked_at is not None,
                    active=bool(payload.get("is_active")),
                )
                return None
            try:
                await self._execute(
                    "UPDATE user_api_tokens SET last_used_at = NOW() "
                    "WHERE token_hash = %s AND revoked_at IS NULL "
                    "AND (last_used_at IS NULL "
                    "OR last_used_at < NOW() - INTERVAL '5 minutes')",
                    (token_hash,),
                )
            except Exception:
                logger.warning("auth.api_token_last_used_failed", exc_info=True)
            return _row_to_user(payload)

        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE api_token = %s AND is_active = TRUE",
            (token,),
        )
        if not rows:
            return None
        logger.info(
            "auth.api_token_legacy_fallback",
            user_id=str(rows[0].get("id", ""))[:8],
        )
        return _row_to_user(rows[0])

    async def get_by_id(self, user_id: str) -> User | None:
        """Fetch a user by primary key."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (user_id,),
        )
        return _row_to_user(rows[0]) if rows else None

    async def get_by_auth_user_id(self, auth_user_id: str) -> User | None:
        """Fetch the row an operator linked to a Better Auth id (``auth_user_id``)."""
        if not auth_user_id:
            return None
        try:
            rows = await self._execute(
                f"SELECT * FROM {self.TABLE} WHERE auth_user_id = %s",
                (auth_user_id,),
            )
        except Exception as exc:
            # The column ships in a later migration than this code (so a
            # rolling deploy never runs old readers against the new column).
            # Until it exists there are no links: fall through to email.
            if "auth_user_id" in str(exc) and (
                getattr(exc, "sqlstate", None) == "42703" or "does not exist" in str(exc)
            ):
                return None
            raise
        return _row_to_user(rows[0]) if rows else None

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
        return _row_to_user(rows[0]) if rows else None

    async def delete_by_agent_slot(self, slot: str) -> None:
        """Soft-delete all users for an agent slot (used during teardown)."""
        await self._execute(
            f"UPDATE {self.TABLE} SET is_active = FALSE WHERE agent_slot = %s",
            (slot,),
        )

    # NOTE: there is deliberately no ``reactivate`` here. The proxy
    # sign-in path used to call one, which let an ``X-User-Is-Active: true``
    # header undo a local deactivation — including for an admin row, whose
    # role came back with it. ``is_active`` is now only ever cleared *or*
    # restored by an operator statement against the database; see
    # docs/encyclopedia/db/users.md.

    async def list_active(self) -> list[dict]:
        """List all active users."""
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE is_active = TRUE ORDER BY created_at DESC"
        )

    async def list_profiles(self, user_ids: list[str]) -> list[dict]:
        """``id`` / ``name`` / ``email`` for the given ids, active or not.

        Labels the owner of a team-readable transcript: a deactivated
        colleague's sessions stay readable, so their name must still resolve.
        Only display columns are selected — never hashes or tokens.
        """
        ids = sorted({uid for uid in user_ids if uid})
        if not ids:
            return []
        return await self._execute(
            f"SELECT id, name, email FROM {self.TABLE} WHERE id = ANY(%s)",
            (ids,),
        )

    async def list_active_profiles(self) -> list[dict]:
        """``id`` / ``name`` / ``email`` of every active user, by name.

        The team a transcript reader can filter by. Display columns only,
        unlike :meth:`list_active`.
        """
        return await self._execute(
            f"SELECT id, name, email FROM {self.TABLE} WHERE is_active = TRUE ORDER BY name, email"
        )

    async def list_all_profiles(self) -> list[dict]:
        """``id`` / ``name`` / ``email`` / ``is_active`` of every user, by name.

        Resolves a transcript owner named by an agent: team search returns
        deactivated colleagues' sessions too, so their names must resolve.
        Display columns only.
        """
        return await self._execute(
            f"SELECT id, name, email, is_active FROM {self.TABLE} ORDER BY name, email"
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
