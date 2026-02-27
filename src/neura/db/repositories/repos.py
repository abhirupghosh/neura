"""Repository configuration repository."""

from __future__ import annotations

from typing import Any

from neura.db.repositories.base import BaseRepository, _validate_column_names


class RepoConfigRepository(BaseRepository):
    """CRUD operations for repositories table."""

    TABLE = "repositories"

    async def upsert(self, owner: str, name: str, **kwargs: Any) -> dict:
        _validate_column_names(kwargs.keys())
        existing = await self.get(owner, name)
        if existing:
            sets = ", ".join(f"{k} = %s" for k in kwargs)
            await self._execute(
                f"UPDATE {self.TABLE} SET {sets} WHERE owner = %s AND name = %s",
                (*kwargs.values(), owner, name),
            )
        else:
            cols = ["owner", "name", *list(kwargs.keys())]
            placeholders = ", ".join(["%s"] * len(cols))
            col_names = ", ".join(cols)
            await self._execute(
                f"INSERT INTO {self.TABLE} ({col_names}) VALUES ({placeholders})",
                (owner, name, *kwargs.values()),
            )
        return {"owner": owner, "name": name, **kwargs}

    async def get(self, owner: str, name: str) -> dict | None:
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE owner = %s AND name = %s",
            (owner, name),
        )
        return rows[0] if rows else None

    async def list_all(self) -> list[dict]:
        return await self._execute(f"SELECT * FROM {self.TABLE} ORDER BY owner, name")
