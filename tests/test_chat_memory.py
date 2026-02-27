"""Tests for ChatMemoryStore (NEURA-301)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.memory.chat_memory import CHAT_MEMORY_TTL, ChatMemoryStore


@pytest.fixture
def store() -> ChatMemoryStore:
    """Return a ChatMemoryStore with in-memory fallback."""
    return ChatMemoryStore()


@pytest.fixture
def mock_redis() -> AsyncMock:
    """Return a mock async Redis client."""
    redis = AsyncMock()
    redis.hgetall = AsyncMock(return_value={})
    redis.hset = AsyncMock()
    redis.hdel = AsyncMock()
    redis.expire = AsyncMock()
    redis.delete = AsyncMock()
    return redis


class TestChatMemoryRead:
    async def test_read_empty(self, store: ChatMemoryStore) -> None:
        result = await store.read("C001:ts123")
        assert result == {}

    async def test_read_after_write(self, store: ChatMemoryStore) -> None:
        await store.write("C001:ts123", "topic", "API design")
        result = await store.read("C001:ts123")
        assert result.get("topic") == "API design"

    async def test_read_multiple_keys(self, store: ChatMemoryStore) -> None:
        await store.write("C1:ts1", "topic", "design")
        await store.write("C1:ts1", "decision", "use REST")
        result = await store.read("C1:ts1")
        assert result == {"topic": "design", "decision": "use REST"}

    async def test_read_different_chats_isolated(
        self,
        store: ChatMemoryStore,
    ) -> None:
        await store.write("C1:ts1", "key", "val1")
        await store.write("C2:ts2", "key", "val2")
        assert (await store.read("C1:ts1"))["key"] == "val1"
        assert (await store.read("C2:ts2"))["key"] == "val2"


class TestChatMemoryRedis:
    async def test_read_from_redis(self, mock_redis: AsyncMock) -> None:
        mock_redis.hgetall.return_value = {
            b"topic": b'"API design"',
        }
        store = ChatMemoryStore(redis=mock_redis)
        result = await store.read("C1:ts1")
        assert result.get("topic") == "API design"
        mock_redis.hgetall.assert_awaited_once()

    async def test_write_to_redis(self, mock_redis: AsyncMock) -> None:
        store = ChatMemoryStore(redis=mock_redis)
        await store.write("C1:ts1", "topic", "API design")
        mock_redis.hset.assert_awaited_once()
        mock_redis.expire.assert_awaited_once_with(
            "memory:chat:C1:ts1",
            CHAT_MEMORY_TTL,
        )

    async def test_delete_from_redis(self, mock_redis: AsyncMock) -> None:
        store = ChatMemoryStore(redis=mock_redis)
        await store.delete("C1:ts1", "topic")
        mock_redis.hdel.assert_awaited_once_with(
            "memory:chat:C1:ts1",
            "topic",
        )

    async def test_redis_read_fallback_on_error(
        self,
        mock_redis: AsyncMock,
    ) -> None:
        mock_redis.hgetall.side_effect = Exception("connection error")
        store = ChatMemoryStore(redis=mock_redis)
        # Should not raise, falls back gracefully
        result = await store.read("C1:ts1")
        assert result == {}


class TestChatMemoryWrite:
    async def test_write_creates_entry(self, store: ChatMemoryStore) -> None:
        await store.write("C1:ts1", "pref", "concise")
        result = await store.read("C1:ts1")
        assert result.get("pref") == "concise"

    async def test_write_overwrites_existing(
        self,
        store: ChatMemoryStore,
    ) -> None:
        await store.write("C1:ts1", "pref", "verbose")
        await store.write("C1:ts1", "pref", "concise")
        result = await store.read("C1:ts1")
        assert result["pref"] == "concise"

    async def test_write_preserves_created_at(
        self,
        store: ChatMemoryStore,
    ) -> None:
        await store.write("C1:ts1", "key", "val1")
        created = store._cache["C1:ts1"]["key"]["created_at"]
        await store.write("C1:ts1", "key", "val2")
        assert store._cache["C1:ts1"]["key"]["created_at"] == created


class TestChatMemorySearch:
    async def test_search_finds_by_key(
        self,
        store: ChatMemoryStore,
    ) -> None:
        await store.write("C1:ts1", "topic", "API design")
        results = await store.search("C1:ts1", "topic")
        assert len(results) >= 1

    async def test_search_finds_by_value(
        self,
        store: ChatMemoryStore,
    ) -> None:
        await store.write("C1:ts1", "topic", "API design")
        results = await store.search("C1:ts1", "API")
        assert len(results) >= 1

    async def test_search_no_match(self, store: ChatMemoryStore) -> None:
        await store.write("C1:ts1", "topic", "API design")
        results = await store.search("C1:ts1", "golang")
        assert len(results) == 0


class TestChatMemoryDelete:
    async def test_delete_removes_entry(
        self,
        store: ChatMemoryStore,
    ) -> None:
        await store.write("C1:ts1", "key", "val")
        await store.delete("C1:ts1", "key")
        result = await store.read("C1:ts1")
        assert "key" not in result

    async def test_delete_nonexistent_is_noop(
        self,
        store: ChatMemoryStore,
    ) -> None:
        await store.delete("C1:ts1", "nonexistent")

    async def test_delete_preserves_other_keys(
        self,
        store: ChatMemoryStore,
    ) -> None:
        await store.write("C1:ts1", "keep", "yes")
        await store.write("C1:ts1", "remove", "no")
        await store.delete("C1:ts1", "remove")
        result = await store.read("C1:ts1")
        assert result == {"keep": "yes"}


class TestChatMemoryArchive:
    async def test_archive_skips_without_backends(
        self,
        store: ChatMemoryStore,
    ) -> None:
        # Should not raise even without redis/repo
        await store.archive("C1:ts1")

    async def test_archive_with_redis_and_repo(
        self,
        mock_redis: AsyncMock,
    ) -> None:
        from unittest.mock import MagicMock

        # Build mock cursor (async context manager)
        mock_cursor = AsyncMock()
        mock_cursor.fetchone = AsyncMock(return_value={"id": 1})
        mock_cursor.__aenter__ = AsyncMock(return_value=mock_cursor)
        mock_cursor.__aexit__ = AsyncMock(return_value=False)

        # Build mock connection (async context manager)
        mock_conn = AsyncMock()
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)
        mock_conn.cursor = MagicMock(return_value=mock_cursor)

        # Build mock pool
        mock_pool = MagicMock()
        mock_pool.acquire = MagicMock(return_value=mock_conn)

        mock_db = AsyncMock()
        mock_db.execute = AsyncMock(return_value=[])
        mock_db.pool = mock_pool

        from neura.db.repositories.memories import MemoryRepository

        repo = MemoryRepository(db=mock_db)

        mock_redis.hgetall.return_value = {
            b"topic": b'"API design"',
            b"decision": b'"use REST"',
        }

        store = ChatMemoryStore(redis=mock_redis, repo=repo)
        await store.archive("C1:ts1")

        # Should have written entries to MySQL via the pool
        assert mock_cursor.execute.call_count >= 2
        # Should have deleted the Redis key
        mock_redis.delete.assert_awaited_once_with("memory:chat:C1:ts1")


class TestChatMemoryRedisKey:
    def test_redis_key_format(self) -> None:
        assert ChatMemoryStore._redis_key("C1:ts1") == "memory:chat:C1:ts1"
