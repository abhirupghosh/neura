"""Repository for ``user_github_tokens`` (GitHub App user access tokens, ciphertext only).

Only Fernet ciphertext crosses this layer. Encryption, decryption, refresh and
revocation live in :mod:`neura.github.user_tokens`. Mirrors the raw-SQL
``BaseRepository._execute`` pattern of
:class:`neura.db.repositories.user_codex_auth_repo.UserCodexAuthRepository`.
"""

from __future__ import annotations

from datetime import datetime

from neura.db.repositories.base import BaseRepository


class UserGitHubTokenRepository(BaseRepository):
    """CRUD + refresh write-back for per-user GitHub user access tokens."""

    TABLE = "user_github_tokens"

    async def get(self, user_id: str) -> dict | None:
        """Return the user's token row (any status), or ``None``."""
        rows = await self._execute(f"SELECT * FROM {self.TABLE} WHERE user_id = %s", (user_id,))
        return rows[0] if rows else None

    async def get_for_update(self, user_id: str) -> dict | None:
        """Row-lock the user's token row. Only meaningful inside ``transaction()``.

        Serializes refreshes: GitHub refresh tokens are single use, so two
        concurrent refreshes would make the second one fail and look revoked.
        """
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE user_id = %s FOR UPDATE", (user_id,)
        )
        return rows[0] if rows else None

    async def get_by_github_user_id(self, github_user_id: int) -> dict | None:
        """Return the row bound to a GitHub account, or ``None``."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE github_user_id = %s", (github_user_id,)
        )
        return rows[0] if rows else None

    async def upsert(
        self,
        *,
        user_id: str,
        github_user_id: int,
        github_login: str,
        client_id: str,
        access_token_encrypted: str,
        access_token_expires_at: datetime | None,
        refresh_token_encrypted: str | None,
        refresh_token_expires_at: datetime | None,
        replace_if_created_before: datetime | None = None,
    ) -> dict:
        """Insert or replace the user's token, resetting status to ``active``.

        With ``replace_if_created_before`` an existing row is replaced only when it
        was connected at or before that moment; otherwise nothing is written and
        ``{}`` is returned (a newer connection wins over an older flow).

        ``created_at`` restarts too: it marks this connection (one GitHub
        authorization), so a refresh of the same grant keeps it while any new
        connect gives a new value. Disconnect uses it to tell the two apart.
        """
        rows = await self._execute(
            f"INSERT INTO {self.TABLE} "
            "(user_id, github_user_id, github_login, client_id, access_token_encrypted, "
            "access_token_expires_at, refresh_token_encrypted, refresh_token_expires_at, "
            "status, status_reason, last_refreshed_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'active', NULL, NULL) "
            "ON CONFLICT (user_id) DO UPDATE SET "
            "github_user_id = EXCLUDED.github_user_id, "
            "github_login = EXCLUDED.github_login, "
            "client_id = EXCLUDED.client_id, "
            "access_token_encrypted = EXCLUDED.access_token_encrypted, "
            "access_token_expires_at = EXCLUDED.access_token_expires_at, "
            "refresh_token_encrypted = EXCLUDED.refresh_token_encrypted, "
            "refresh_token_expires_at = EXCLUDED.refresh_token_expires_at, "
            "status = 'active', status_reason = NULL, last_refreshed_at = NULL, "
            "created_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
            + (
                f"WHERE {self.TABLE}.created_at <= %s "
                if replace_if_created_before is not None
                else ""
            )
            + "RETURNING *",
            (
                user_id,
                github_user_id,
                github_login,
                client_id,
                access_token_encrypted,
                access_token_expires_at,
                refresh_token_encrypted,
                refresh_token_expires_at,
                *(() if replace_if_created_before is None else (replace_if_created_before,)),
            ),
        )
        return rows[0] if rows else {}

    async def update_tokens(
        self,
        *,
        user_id: str,
        access_token_encrypted: str,
        access_token_expires_at: datetime | None,
        refresh_token_encrypted: str | None,
        refresh_token_expires_at: datetime | None,
        refreshed_at: datetime,
    ) -> dict | None:
        """Write back a refreshed token set. Returns the row, or ``None`` if gone."""
        rows = await self._execute(
            f"UPDATE {self.TABLE} SET access_token_encrypted = %s, "
            "access_token_expires_at = %s, refresh_token_encrypted = %s, "
            "refresh_token_expires_at = %s, last_refreshed_at = %s, "
            "status = 'active', status_reason = NULL, updated_at = CURRENT_TIMESTAMP "
            "WHERE user_id = %s RETURNING *",
            (
                access_token_encrypted,
                access_token_expires_at,
                refresh_token_encrypted,
                refresh_token_expires_at,
                refreshed_at,
                user_id,
            ),
        )
        return rows[0] if rows else None

    async def mark_reconnect_required(
        self, user_id: str, reason: str, *, ciphertext: str | None = None
    ) -> bool:
        """Flag the token as unusable until the user reconnects.

        With ``ciphertext`` only a row still holding that access token is flagged.
        Returns whether a row was flagged.
        """
        sql = (
            f"UPDATE {self.TABLE} SET status = 'reconnect_required', status_reason = %s, "
            "updated_at = CURRENT_TIMESTAMP WHERE user_id = %s"
        )
        params: tuple = (reason, user_id)
        if ciphertext is not None:
            sql += " AND access_token_encrypted = %s"
            params = (reason, user_id, ciphertext)
        rows = await self._execute(sql + " RETURNING user_id", params)
        return bool(rows)

    async def delete(self, user_id: str, *, ciphertext: str | None = None) -> bool:
        """Delete the user's token row. Returns whether a row was deleted.

        With ``ciphertext`` only a row still holding that access token is deleted, so
        a disconnect cannot remove a connection saved after it read the row.
        """
        sql = f"DELETE FROM {self.TABLE} WHERE user_id = %s"
        params: tuple = (user_id,)
        if ciphertext is not None:
            sql += " AND access_token_encrypted = %s"
            params = (user_id, ciphertext)
        rows = await self._execute(sql + " RETURNING user_id", params)
        return bool(rows)
