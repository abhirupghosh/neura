"""Repository for the ``user_codex_auth`` table (project 015, P2 / NEURA-639).

The persistence layer behind the per-user Codex credential store. Each row
holds one Neura user's encrypted ChatGPT-account ``auth.json`` so that a
background coding session runs on the *actor's* own subscription/quota and
attributes PRs to them (spec §Per-user Codex credentials, ADR-0022 §8).

Security posture (enforced by the layers above this repo —
:mod:`neura.codex.auth_store` and the API/CLI surfaces): only ciphertext
is ever passed in/out of ``auth_json_encrypted``; the plaintext tokens are
encrypted by :mod:`neura.codex.crypto` before reaching this layer and are
never logged. Decryption is scoped to the dispatch path.

Mirrors the raw-SQL ``BaseRepository._execute`` pattern. No JSONB columns,
so no ``_encode`` / ``_decode`` helpers are needed.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from neura.db.repositories.base import BaseRepository


class UserCodexAuthRepository(BaseRepository):
    """CRUD + refresh write-back for per-user Codex credentials."""

    TABLE = "user_codex_auth"

    async def upsert(
        self,
        *,
        user_id: str,
        auth_json_encrypted: str,
        account_id: str | None,
        last_refresh: datetime | None,
    ) -> dict:
        """Insert or replace a user's Codex credential, clearing revocation.

        Re-running ``neura codex connect`` overwrites the stored blob and
        un-revokes the row (``revoked_at = NULL``), so a reconnect after a
        ``disconnect`` works without a manual un-revoke step. ``created_at``
        is preserved on conflict; ``updated_at`` is bumped.
        """
        rows = await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(user_id, auth_json_encrypted, account_id, last_refresh) "
            "VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (user_id) DO UPDATE SET "
            "auth_json_encrypted = EXCLUDED.auth_json_encrypted, "
            "account_id = EXCLUDED.account_id, "
            "last_refresh = EXCLUDED.last_refresh, "
            "updated_at = CURRENT_TIMESTAMP, "
            "revoked_at = NULL "
            "RETURNING *",
            (user_id, auth_json_encrypted, account_id, last_refresh),
        )
        return rows[0] if rows else {}

    async def get_active(self, user_id: str) -> dict | None:
        """Return the user's credential only if present and not revoked."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE user_id = %s AND revoked_at IS NULL",
            (user_id,),
        )
        return rows[0] if rows else None

    async def get(self, user_id: str) -> dict | None:
        """Return the user's credential row regardless of revocation state."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE user_id = %s",
            (user_id,),
        )
        return rows[0] if rows else None

    async def revoke(self, user_id: str) -> dict | None:
        """Soft-revoke a user's credential; idempotent. Returns the row.

        Stamps ``revoked_at`` only on a currently-active row. Calling it on
        an already-revoked or absent row is a no-op that returns the
        existing row (or ``None``) — the CLI reports "already disconnected"
        without an error.
        """
        rows = await self._execute(
            f"UPDATE {self.TABLE} SET revoked_at = CURRENT_TIMESTAMP, "
            "updated_at = CURRENT_TIMESTAMP "
            "WHERE user_id = %s AND revoked_at IS NULL "
            "RETURNING *",
            (user_id,),
        )
        if rows:
            return rows[0]
        return await self.get(user_id)

    async def update_auth_if_newer(
        self,
        *,
        user_id: str,
        auth_json_encrypted: str,
        last_refresh: datetime | None,
    ) -> dict | None:
        """Write back a refreshed auth blob, guarded against stale clobber.

        A rotated token must never be overwritten by an older one when two
        sessions for the same user run concurrently (spec §Per-user Codex
        credentials — Open-Inspect's concurrency guard). The guard is a
        monotonic ``last_refresh`` watermark: the update only lands when the
        incoming ``last_refresh`` is strictly newer than the stored one (or
        the stored one is ``NULL``). Returns the updated row, or ``None``
        when the guard rejected the write (caller keeps the newer stored
        token).

        A ``NULL`` incoming ``last_refresh`` cannot be ordered, so it is
        rejected outright rather than allowed to clobber a timestamped row.
        """
        if last_refresh is None:
            return None
        rows = await self._execute(
            f"UPDATE {self.TABLE} SET auth_json_encrypted = %s, "
            "last_refresh = %s, updated_at = CURRENT_TIMESTAMP "
            "WHERE user_id = %s AND revoked_at IS NULL "
            "AND (last_refresh IS NULL OR last_refresh < %s) "
            "RETURNING *",
            (auth_json_encrypted, last_refresh, user_id, last_refresh),
        )
        return rows[0] if rows else None

    async def list_connected(self) -> list[dict[str, Any]]:
        """Return all non-revoked credential rows (admin/audit helper)."""
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE revoked_at IS NULL ORDER BY updated_at DESC"
        )
