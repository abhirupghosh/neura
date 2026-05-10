"""Browser test definition repository."""

from __future__ import annotations

import json
from typing import Any

from neura.db.repositories.base import BaseRepository, _validate_column_names


class BrowserTestRepository(BaseRepository):
    """CRUD operations for browser_tests table."""

    TABLE = "browser_tests"

    async def create(self, test_id: str, **kwargs: Any) -> dict:
        _validate_column_names(kwargs.keys())
        cols = ["id", *list(kwargs.keys())]
        placeholders = ", ".join(["%s"] * len(cols))
        col_names = ", ".join(cols)
        await self._execute(
            f"INSERT INTO {self.TABLE} ({col_names}) VALUES ({placeholders})",
            (test_id, *kwargs.values()),
        )
        return {"id": test_id, **kwargs}

    async def get(self, test_id: str) -> dict | None:
        rows = await self._execute(f"SELECT * FROM {self.TABLE} WHERE id = %s", (test_id,))
        return rows[0] if rows else None

    async def update(self, test_id: str, **kwargs: Any) -> None:
        _validate_column_names(kwargs.keys())
        set_clause = ", ".join(f"{k} = %s" for k in kwargs)
        await self._execute(
            f"UPDATE {self.TABLE} SET {set_clause} WHERE id = %s",
            (*kwargs.values(), test_id),
        )

    async def delete(self, test_id: str) -> None:
        await self._execute(f"DELETE FROM {self.TABLE} WHERE id = %s", (test_id,))

    async def list_all(self, tag: str | None = None) -> list[dict]:
        if tag:
            if self._dialect == "postgres":
                return await self._execute(
                    f"SELECT * FROM {self.TABLE} "
                    "WHERE tags_json IS NOT NULL AND tags_json::jsonb ? %s "
                    "ORDER BY created_at DESC",
                    (tag,),
                )
            return await self._execute(
                f"SELECT * FROM {self.TABLE} WHERE JSON_CONTAINS(tags_json, %s)"
                " ORDER BY created_at DESC",
                (json.dumps(tag),),
            )
        return await self._execute(f"SELECT * FROM {self.TABLE} ORDER BY created_at DESC")
