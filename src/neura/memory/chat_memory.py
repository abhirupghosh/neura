"""Chat-scoped memory store -- keyed by channel:thread_ts (NEURA-301).

Active conversations are cached in Redis with a 24-hour TTL.  Older
conversations are archived to MySQL via the MemoryRepository.  Falls
back to an in-memory dict when neither Redis nor MySQL is available.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:
    from neura.db.repositories.memories import MemoryRepository

log = structlog.get_logger(__name__)

# Redis TTL for active chat memories (24 hours).
CHAT_MEMORY_TTL = 86400


class ChatMemoryStore:
    """Per-chat memory with Redis hot cache and MySQL archive.

    Args:
        redis: Optional async Redis client for hot caching.
        repo: Optional MemoryRepository for MySQL persistence.
              When both are ``None``, an in-memory dict is used.
    """

    SCOPE = "chat"

    def __init__(
        self,
        redis: Any | None = None,
        repo: MemoryRepository | None = None,
    ) -> None:
        self._redis = redis
        self._repo = repo
        # In-memory fallback: {chat_id: {key: {value, created_at, updated_at}}}
        self._cache: dict[str, dict[str, dict[str, Any]]] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def read(self, chat_id: str) -> dict[str, Any]:
        """Read all memories for a chat.

        Checks Redis first, falls back to MySQL, then in-memory.

        Args:
            chat_id: Chat identifier in ``channel:thread_ts`` format.

        Returns:
            Dict mapping memory keys to their values.
        """
        # 1. Try Redis hot cache
        if self._redis is not None:
            try:
                raw = await self._redis.hgetall(self._redis_key(chat_id))
                if raw:
                    return {
                        k.decode() if isinstance(k, bytes) else k: json.loads(
                            v.decode() if isinstance(v, bytes) else v
                        )
                        for k, v in raw.items()
                    }
            except Exception:
                log.debug("chat_memory.redis_read_failed", chat_id=chat_id)

        # 2. Try MySQL archive
        if self._repo is not None:
            rows = await self._repo.list_by_scope(self.SCOPE, chat_id)
            return self._rows_to_dict(rows)

        # 3. In-memory fallback
        entries = self._cache.get(chat_id, {})
        return {k: v["value"] for k, v in entries.items()}

    async def write(self, chat_id: str, key: str, value: Any) -> None:
        """Write a memory entry for a chat.

        Writes to Redis (with TTL) and MySQL simultaneously when available.

        Args:
            chat_id: Chat identifier.
            key: Memory key.
            value: Value to store.
        """
        serialized = json.dumps(value)

        # Write to Redis hot cache
        if self._redis is not None:
            try:
                redis_key = self._redis_key(chat_id)
                await self._redis.hset(redis_key, key, serialized)
                await self._redis.expire(redis_key, CHAT_MEMORY_TTL)
            except Exception:
                log.debug("chat_memory.redis_write_failed", chat_id=chat_id)

        # Write to MySQL
        if self._repo is not None:
            content = json.dumps({"key": key, "value": value})
            metadata = json.dumps({"chat_id": chat_id})
            existing = await self._repo.get_by_scope_and_content_key(
                self.SCOPE,
                chat_id,
                key,
            )
            if existing:
                await self._repo.update(existing["id"], content=content)
            else:
                await self._repo.create(
                    scope=self.SCOPE,
                    scope_key=chat_id,
                    content=content,
                    metadata_json=metadata,
                )
            log.debug("chat_memory.write", chat_id=chat_id, key=key)
            return

        # In-memory fallback
        if chat_id not in self._cache:
            self._cache[chat_id] = {}
        now = datetime.now(tz=UTC).isoformat()
        self._cache[chat_id][key] = {
            "value": value,
            "created_at": self._cache.get(chat_id, {}).get(key, {}).get("created_at", now),
            "updated_at": now,
        }
        log.debug("chat_memory.write_fallback", chat_id=chat_id, key=key)

    async def search(self, chat_id: str, query: str) -> list[dict[str, Any]]:
        """Search chat memories by keyword.

        Args:
            chat_id: Chat identifier.
            query: Search query string.

        Returns:
            List of matching memory dicts with key, value, and score.
        """
        memories = await self.read(chat_id)
        results: list[dict[str, Any]] = []
        query_lower = query.lower()
        for key, value in memories.items():
            text = f"{key} {value}".lower()
            if query_lower in text:
                results.append({"key": key, "value": value, "score": 1.0})
        return results

    async def delete(self, chat_id: str, key: str) -> None:
        """Delete a memory entry for a chat.

        Args:
            chat_id: Chat identifier.
            key: Memory key to delete.
        """
        # Remove from Redis
        if self._redis is not None:
            try:
                await self._redis.hdel(self._redis_key(chat_id), key)
            except Exception:
                log.debug("chat_memory.redis_delete_failed", chat_id=chat_id)

        # Remove from MySQL
        if self._repo is not None:
            existing = await self._repo.get_by_scope_and_content_key(
                self.SCOPE,
                chat_id,
                key,
            )
            if existing:
                await self._repo.delete(existing["id"])
            log.debug("chat_memory.delete", chat_id=chat_id, key=key)
            return

        # In-memory fallback
        if chat_id in self._cache:
            self._cache[chat_id].pop(key, None)
        log.debug("chat_memory.delete_fallback", chat_id=chat_id, key=key)

    async def archive(self, chat_id: str) -> None:
        """Archive a chat's Redis-cached memories to MySQL.

        Copies all entries from Redis to MySQL and removes the Redis key.
        Only operates when both Redis and MySQL are configured.

        Args:
            chat_id: Chat identifier to archive.
        """
        if self._redis is None or self._repo is None:
            log.debug("chat_memory.archive_skip", reason="missing_backend")
            return

        try:
            raw = await self._redis.hgetall(self._redis_key(chat_id))
            if not raw:
                return

            for k, v in raw.items():
                mem_key = k.decode() if isinstance(k, bytes) else k
                mem_value = json.loads(v.decode() if isinstance(v, bytes) else v)
                content = json.dumps({"key": mem_key, "value": mem_value})
                metadata = json.dumps({"chat_id": chat_id, "archived": True})

                existing = await self._repo.get_by_scope_and_content_key(
                    self.SCOPE,
                    chat_id,
                    mem_key,
                )
                if existing:
                    await self._repo.update(existing["id"], content=content)
                else:
                    await self._repo.create(
                        scope=self.SCOPE,
                        scope_key=chat_id,
                        content=content,
                        metadata_json=metadata,
                    )

            # Remove Redis key after archival
            await self._redis.delete(self._redis_key(chat_id))
            log.info("chat_memory.archived", chat_id=chat_id, entries=len(raw))
        except Exception:
            log.warning("chat_memory.archive_failed", chat_id=chat_id, exc_info=True)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _redis_key(chat_id: str) -> str:
        """Build the Redis hash key for a chat's memories."""
        from neura.redis_keys import memory_chat_key

        return memory_chat_key(chat_id)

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
