"""Browser test credential repository."""

from __future__ import annotations

from typing import Any

from neura.db.repositories.base import BaseRepository, _validate_column_names


class BrowserTestCredentialRepository(BaseRepository):
    """CRUD operations for browser_test_credentials table."""

    TABLE = "browser_test_credentials"

    async def create(self, cred_id: str, **kwargs: Any) -> dict:
        _validate_column_names(kwargs.keys())
        cols = ["id", *list(kwargs.keys())]
        placeholders = ", ".join(["%s"] * len(cols))
        col_names = ", ".join(cols)
        await self._execute(
            f"INSERT INTO {self.TABLE} ({col_names}) VALUES ({placeholders})",
            (cred_id, *kwargs.values()),
        )
        return {"id": cred_id, **kwargs}

    async def get(self, cred_id: str) -> dict | None:
        rows = await self._execute(f"SELECT * FROM {self.TABLE} WHERE id = %s", (cred_id,))
        return rows[0] if rows else None

    async def update(self, cred_id: str, **kwargs: Any) -> None:
        _validate_column_names(kwargs.keys())
        set_clause = ", ".join(f"{k} = %s" for k in kwargs)
        await self._execute(
            f"UPDATE {self.TABLE} SET {set_clause} WHERE id = %s",
            (*kwargs.values(), cred_id),
        )

    async def delete(self, cred_id: str) -> None:
        await self._execute(f"DELETE FROM {self.TABLE} WHERE id = %s", (cred_id,))

    async def list_all(self) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} ORDER BY created_at DESC"
        )

    async def list_by_domain(self, domain: str) -> list[dict]:
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE domain = %s ORDER BY created_at DESC",
            (domain,),
        )
