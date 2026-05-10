"""Repository for the user_github_installations link table."""

from __future__ import annotations

import uuid
from typing import Any

from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql


class UserGithubInstallationsRepo(BaseRepository):
    """CRUD operations for the user_github_installations link table."""

    TABLE = "user_github_installations"

    async def list_by_user(self, user_id: str) -> list[dict[str, Any]]:
        """Return all installations linked to a user, enriched with account info.

        Performs a single SQL JOIN against ``github_app_installations`` so
        callers receive ``account_login``, ``account_type``, ``account_id``,
        ``repository_selection``, ``suspended_at`` alongside the link-table
        columns.
        """
        return await self._execute(
            f"SELECT ugi.id, ugi.user_id, ugi.installation_id, ugi.is_primary,"
            " ugi.created_at,"
            " gai.account_login, gai.account_type, gai.account_id,"
            " gai.repository_selection, gai.permissions, gai.suspended_at"
            f" FROM {self.TABLE} ugi"
            " JOIN github_app_installations gai"
            "  ON gai.installation_id = ugi.installation_id"
            " WHERE ugi.user_id = %s"
            " ORDER BY ugi.is_primary DESC, ugi.created_at",
            (user_id,),
        )

    async def link(
        self,
        *,
        user_id: str,
        installation_id: int,
        is_primary: bool = False,
    ) -> None:
        """Link a user to an installation. Idempotent.

        On UNIQUE conflict (``user_id``, ``installation_id``) updates only
        ``is_primary`` — the existing row's ``id``/``created_at`` are
        preserved.
        """
        row_id = str(uuid.uuid4())
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=["id", "user_id", "installation_id", "is_primary"],
            conflict_columns=["user_id", "installation_id"],
            update_columns=["is_primary"],
            dialect=self._dialect,
        )
        await self._execute(sql, (row_id, user_id, installation_id, is_primary))

    async def unlink(self, *, user_id: str, installation_id: int) -> None:
        """Remove the link between a user and an installation."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE user_id = %s AND installation_id = %s",
            (user_id, installation_id),
        )

    async def set_primary(self, *, user_id: str, installation_id: int) -> bool:
        """Atomically promote one installation to primary for a user.

        Returns False when the (user_id, installation_id) link does not exist
        (caller should respond 403). Otherwise demotes all other installations
        for the user in the same transaction so the (user_id, is_primary=1)
        invariant is preserved even under concurrent updates.

        Existence is checked with a SELECT first because aiomysql uses MySQL's
        default rowcount semantics (changed rows, not matched rows) — without
        CLIENT_FOUND_ROWS, an UPDATE that matches a row but doesn't change any
        column reports rowcount=0, which would falsely look like "not linked".
        """
        async with self._transaction() as (_, cur):
            await cur.execute(
                f"SELECT 1 FROM {self.TABLE} WHERE user_id = %s AND installation_id = %s",
                (user_id, installation_id),
            )
            if await cur.fetchone() is None:
                return False
            await cur.execute(
                f"UPDATE {self.TABLE} SET is_primary = 1"
                " WHERE user_id = %s AND installation_id = %s",
                (user_id, installation_id),
            )
            await cur.execute(
                f"UPDATE {self.TABLE} SET is_primary = 0"
                " WHERE user_id = %s AND installation_id <> %s",
                (user_id, installation_id),
            )
        return True
