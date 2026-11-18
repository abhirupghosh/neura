"""Repository for the github_app_installations table."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql


class GitHubAppInstallationsRepo(BaseRepository):
    """CRUD operations for the github_app_installations table."""

    TABLE = "github_app_installations"

    async def get(self, installation_id: int) -> dict[str, Any] | None:
        """Fetch a single installation row by GitHub installation ID, or None."""
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE installation_id = %s",
            (installation_id,),
        )
        return rows[0] if rows else None

    async def upsert(
        self,
        *,
        installation_id: int,
        account_login: str,
        account_type: str,
        account_id: int,
        repository_selection: str,
        permissions: dict[str, Any],
        suspended_at: datetime | None = None,
    ) -> None:
        """Insert or update an installation row by ``installation_id`` (atomic).

        ``permissions`` is a dict and is JSON-serialized inside this method.
        """
        permissions_json = json.dumps(permissions)
        sql = upsert_sql(
            table=self.TABLE,
            insert_columns=[
                "installation_id",
                "account_login",
                "account_type",
                "account_id",
                "repository_selection",
                "permissions",
                "suspended_at",
            ],
            conflict_columns=["installation_id"],
            update_columns=[
                "account_login",
                "account_type",
                "account_id",
                "repository_selection",
                "permissions",
                "suspended_at",
            ],
            dialect=self._dialect,
        )
        await self._execute(
            sql,
            (
                installation_id,
                account_login,
                account_type,
                account_id,
                repository_selection,
                permissions_json,
                suspended_at,
            ),
        )

    async def delete(self, installation_id: int) -> None:
        """Delete the installation row for a given GitHub installation ID."""
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE installation_id = %s",
            (installation_id,),
        )

    async def list_by_account(
        self,
        account_type: str,
        account_id: int,
    ) -> list[dict[str, Any]]:
        """Return all installations for a given GitHub account."""
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE account_type = %s AND account_id = %s "
            "ORDER BY created_at",
            (account_type, account_id),
        )

    async def find_by_account_login(self, account_login: str) -> dict[str, Any] | None:
        """Return the most relevant installation for a GitHub account login.

        Active (non-suspended) rows win over suspended ones; ties broken by
        most-recently-created. Used by the lazy github_client resolver to wire
        webhook-driven flows where the only repo identifier in the payload is
        ``repository.owner.login``.
        """
        # GitHub logins are case-insensitive; callers pass whatever casing a URL
        # or a lowercased repo key carries (e.g. the Reviews view's ``abhirupghosh``).
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE}"
            " WHERE lower(account_login) = lower(%s)"
            " ORDER BY (suspended_at IS NULL) DESC, created_at DESC",
            (account_login,),
        )
        return rows[0] if rows else None
