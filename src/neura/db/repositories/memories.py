"""Memory repository -- full CRUD for the memories table (NEURA-301).

Provides create, get, update, delete, list_by_scope, list_by_user,
and search_by_content operations against the ``memories`` table.
"""

from __future__ import annotations

import json
from typing import Any

from neura.db.repositories.base import BaseRepository, _validate_column_names


def _escape_like(s: str) -> str:
    """Escape SQL LIKE wildcard characters."""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class MemoryRepository(BaseRepository):
    """CRUD operations for the memories table."""

    TABLE = "memories"

    async def create(
        self,
        scope: str,
        scope_key: str,
        content: str,
        metadata_json: str | None = None,
    ) -> int:
        """Insert a new memory row.

        Args:
            scope: Memory scope (user, chat, repo).
            scope_key: The key within the scope (user_id, chat_id, owner/repo).
            content: JSON-serialized content string.
            metadata_json: Optional JSON metadata string.

        Returns:
            The auto-generated row id.
        """
        return await self._execute_insert(
            f"INSERT INTO {self.TABLE} (scope, scope_key, content, metadata_json) "
            "VALUES (%s, %s, %s, %s)",
            (scope, scope_key, content, metadata_json),
        )

    async def get(self, memory_id: int) -> dict | None:
        """Fetch a single memory by id.

        Args:
            memory_id: Primary key of the memory row.

        Returns:
            Dict of the row or None if not found.
        """
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE id = %s",
            (memory_id,),
        )
        return rows[0] if rows else None

    async def update(
        self,
        memory_id: int,
        **kwargs: Any,
    ) -> None:
        """Update fields of an existing memory.

        Args:
            memory_id: Primary key of the row to update.
            **kwargs: Column-value pairs to update (e.g. content="...").
        """
        if not kwargs:
            return
        _validate_column_names(kwargs.keys())
        sets = ", ".join(f"{k} = %s" for k in kwargs)
        await self._execute(
            f"UPDATE {self.TABLE} SET {sets} WHERE id = %s",
            (*kwargs.values(), memory_id),
        )

    async def delete(self, memory_id: int) -> None:
        """Delete a memory by id.

        Args:
            memory_id: Primary key of the row to delete.
        """
        await self._execute(
            f"DELETE FROM {self.TABLE} WHERE id = %s",
            (memory_id,),
        )

    async def list_by_scope(
        self,
        scope: str,
        scope_key: str,
    ) -> list[dict]:
        """List all memories for a given scope and scope_key.

        Args:
            scope: Memory scope (user, chat, repo).
            scope_key: The key within the scope.

        Returns:
            List of memory row dicts ordered by created_at ASC.
        """
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE scope = %s AND scope_key = %s "
            "ORDER BY created_at ASC",
            (scope, scope_key),
        )

    async def list_by_user(self, user_id: str) -> list[dict]:
        """List all user-scoped memories for a given user.

        Args:
            user_id: The Slack user ID.

        Returns:
            List of memory row dicts.
        """
        return await self.list_by_scope("user", user_id)

    async def search_by_content(
        self,
        scope: str,
        scope_key: str,
        query: str,
    ) -> list[dict]:
        """Search memories by content substring within a scope.

        Args:
            scope: Memory scope.
            scope_key: The key within the scope.
            query: Search query to match against content.

        Returns:
            List of matching memory row dicts.
        """
        return await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE scope = %s AND scope_key = %s AND content LIKE %s "
            "ORDER BY created_at DESC",
            (scope, scope_key, f"%{_escape_like(query)}%"),
        )

    async def get_by_scope_and_content_key(
        self,
        scope: str,
        scope_key: str,
        content_key: str,
    ) -> dict | None:
        """Find a memory by its scope, scope_key, and the key inside content JSON.

        The ``content`` column stores JSON like ``{"key": "...", "value": "..."}``.
        This method does a LIKE search on the content column looking for the
        JSON key field.

        Args:
            scope: Memory scope.
            scope_key: The scope key.
            content_key: The key value to search for inside the JSON content.

        Returns:
            Matching memory row dict or None.
        """
        # Use JSON-safe search pattern
        search_pattern = json.dumps({"key": content_key})[:-1]  # '{"key": "...'
        rows = await self._execute(
            f"SELECT * FROM {self.TABLE} "
            "WHERE scope = %s AND scope_key = %s AND content LIKE %s "
            "LIMIT 1",
            (scope, scope_key, f"%{_escape_like(search_pattern)}%"),
        )
        return rows[0] if rows else None
