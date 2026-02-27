"""User-scoped memory store -- keyed by Slack user ID (NEURA-301).

Stores per-user preferences, notes, and facts permanently in MySQL
via the MemoryRepository.  Falls back to an in-memory dict when no
database is available.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:
    from neura.db.repositories.memories import MemoryRepository

log = structlog.get_logger(__name__)


class UserMemoryStore:
    """Per-user permanent memory backed by MySQL.

    Args:
        repo: Optional MemoryRepository for MySQL persistence.
              When ``None``, an in-memory dict is used instead.
    """

    SCOPE = "user"

    def __init__(self, repo: MemoryRepository | None = None) -> None:
        self._repo = repo
        # In-memory fallback: {user_id: {key: {value, created_at, updated_at}}}
        self._cache: dict[str, dict[str, dict[str, Any]]] = {}

    async def read(self, user_id: str) -> dict[str, Any]:
        """Read all memories for a user.

        Args:
            user_id: Slack user ID.

        Returns:
            Dict mapping memory keys to their values.
        """
        if self._repo is not None:
            rows = await self._repo.list_by_scope(self.SCOPE, user_id)
            return self._rows_to_dict(rows)

        entries = self._cache.get(user_id, {})
        return {k: v["value"] for k, v in entries.items()}

    async def write(self, user_id: str, key: str, value: Any) -> None:
        """Write or update a memory entry for a user.

        Args:
            user_id: Slack user ID.
            key: Memory key (e.g. "preferred_language").
            value: Value to store.
        """
        content = json.dumps({"key": key, "value": value})
        metadata = json.dumps({"user_id": user_id})

        if self._repo is not None:
            existing = await self._repo.get_by_scope_and_content_key(
                self.SCOPE,
                user_id,
                key,
            )
            if existing:
                await self._repo.update(existing["id"], content=content)
            else:
                await self._repo.create(
                    scope=self.SCOPE,
                    scope_key=user_id,
                    content=content,
                    metadata_json=metadata,
                )
            log.debug("user_memory.write", user_id=user_id, key=key)
            return

        # In-memory fallback
        if user_id not in self._cache:
            self._cache[user_id] = {}
        now = datetime.now(tz=UTC).isoformat()
        self._cache[user_id][key] = {
            "value": value,
            "created_at": self._cache.get(user_id, {}).get(key, {}).get("created_at", now),
            "updated_at": now,
        }
        log.debug("user_memory.write_fallback", user_id=user_id, key=key)

    async def search(self, user_id: str, query: str) -> list[dict[str, Any]]:
        """Search user memories by keyword.

        Args:
            user_id: Slack user ID.
            query: Search query string.

        Returns:
            List of matching memory dicts with key, value, and score.
        """
        if self._repo is not None:
            rows = await self._repo.search_by_content(self.SCOPE, user_id, query)
            return self._rows_to_search_results(rows, query)

        # In-memory search
        entries = self._cache.get(user_id, {})
        results = []
        query_lower = query.lower()
        for key, entry in entries.items():
            value_str = str(entry["value"]).lower()
            if query_lower in key.lower() or query_lower in value_str:
                results.append(
                    {
                        "key": key,
                        "value": entry["value"],
                        "score": 1.0,
                    }
                )
        return results

    async def delete(self, user_id: str, key: str) -> None:
        """Delete a memory entry.

        Args:
            user_id: Slack user ID.
            key: Memory key to delete.
        """
        if self._repo is not None:
            existing = await self._repo.get_by_scope_and_content_key(
                self.SCOPE,
                user_id,
                key,
            )
            if existing:
                await self._repo.delete(existing["id"])
            log.debug("user_memory.delete", user_id=user_id, key=key)
            return

        if user_id in self._cache:
            self._cache[user_id].pop(key, None)
        log.debug("user_memory.delete_fallback", user_id=user_id, key=key)

    async def list_all(self, user_id: str) -> list[dict[str, Any]]:
        """List all memory keys for a user.

        Args:
            user_id: Slack user ID.

        Returns:
            List of dicts with key and value for each memory entry.
        """
        memories = await self.read(user_id)
        return [{"key": k, "value": v} for k, v in memories.items()]

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _rows_to_dict(rows: list[dict]) -> dict[str, Any]:
        """Convert DB rows to a key-value dict."""
        result: dict[str, Any] = {}
        for row in rows:
            try:
                content = json.loads(row.get("content", "{}"))
                key = content.get("key", "")
                value = content.get("value", "")
                if key:
                    result[key] = value
            except (json.JSONDecodeError, TypeError):
                continue
        return result

    @staticmethod
    def _rows_to_search_results(
        rows: list[dict],
        query: str,
    ) -> list[dict[str, Any]]:
        """Convert DB rows to search result dicts with relevance scores."""
        results: list[dict[str, Any]] = []
        query_lower = query.lower()
        for row in rows:
            try:
                content = json.loads(row.get("content", "{}"))
                key = content.get("key", "")
                value = content.get("value", "")
                # Simple relevance: count keyword occurrences
                text = f"{key} {value}".lower()
                words = query_lower.split()
                hits = sum(1 for w in words if w in text)
                score = hits / max(len(words), 1)
                if score > 0:
                    results.append({"key": key, "value": value, "score": score})
            except (json.JSONDecodeError, TypeError):
                continue
        results.sort(key=lambda r: r["score"], reverse=True)
        return results
