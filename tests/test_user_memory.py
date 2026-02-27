"""Tests for UserMemoryStore (NEURA-301)."""

from __future__ import annotations

import pytest

from neura.memory.user_memory import UserMemoryStore


@pytest.fixture
def store() -> UserMemoryStore:
    """Return a UserMemoryStore with in-memory fallback."""
    return UserMemoryStore()


class TestUserMemoryRead:
    async def test_read_empty(self, store: UserMemoryStore) -> None:
        result = await store.read("U12345")
        assert result == {}

    async def test_read_after_write(self, store: UserMemoryStore) -> None:
        await store.write("U12345", "language", "python")
        result = await store.read("U12345")
        assert result == {"language": "python"}

    async def test_read_multiple_keys(self, store: UserMemoryStore) -> None:
        await store.write("U1", "language", "python")
        await store.write("U1", "theme", "dark")
        result = await store.read("U1")
        assert result == {"language": "python", "theme": "dark"}

    async def test_read_different_users_isolated(
        self,
        store: UserMemoryStore,
    ) -> None:
        await store.write("U1", "key", "val1")
        await store.write("U2", "key", "val2")
        assert (await store.read("U1"))["key"] == "val1"
        assert (await store.read("U2"))["key"] == "val2"


class TestUserMemoryWrite:
    async def test_write_creates_entry(self, store: UserMemoryStore) -> None:
        await store.write("U1", "pref", "concise")
        result = await store.read("U1")
        assert result.get("pref") == "concise"

    async def test_write_overwrites_existing(
        self,
        store: UserMemoryStore,
    ) -> None:
        await store.write("U1", "pref", "verbose")
        await store.write("U1", "pref", "concise")
        result = await store.read("U1")
        assert result["pref"] == "concise"

    async def test_write_preserves_created_at(
        self,
        store: UserMemoryStore,
    ) -> None:
        await store.write("U1", "key", "val1")
        created = store._cache["U1"]["key"]["created_at"]
        await store.write("U1", "key", "val2")
        assert store._cache["U1"]["key"]["created_at"] == created


class TestUserMemorySearch:
    async def test_search_finds_by_key(
        self,
        store: UserMemoryStore,
    ) -> None:
        await store.write("U1", "language", "python")
        results = await store.search("U1", "language")
        assert len(results) >= 1
        assert results[0]["key"] == "language"

    async def test_search_finds_by_value(
        self,
        store: UserMemoryStore,
    ) -> None:
        await store.write("U1", "language", "python")
        results = await store.search("U1", "python")
        assert len(results) >= 1

    async def test_search_no_match(self, store: UserMemoryStore) -> None:
        await store.write("U1", "language", "python")
        results = await store.search("U1", "golang")
        assert len(results) == 0

    async def test_search_case_insensitive(
        self,
        store: UserMemoryStore,
    ) -> None:
        await store.write("U1", "Language", "Python")
        results = await store.search("U1", "python")
        assert len(results) >= 1

    async def test_search_empty_user(self, store: UserMemoryStore) -> None:
        results = await store.search("U99", "anything")
        assert results == []


class TestUserMemoryDelete:
    async def test_delete_removes_entry(
        self,
        store: UserMemoryStore,
    ) -> None:
        await store.write("U1", "key", "val")
        await store.delete("U1", "key")
        result = await store.read("U1")
        assert "key" not in result

    async def test_delete_nonexistent_key_is_noop(
        self,
        store: UserMemoryStore,
    ) -> None:
        await store.delete("U1", "nonexistent")
        result = await store.read("U1")
        assert result == {}

    async def test_delete_preserves_other_keys(
        self,
        store: UserMemoryStore,
    ) -> None:
        await store.write("U1", "keep", "yes")
        await store.write("U1", "remove", "no")
        await store.delete("U1", "remove")
        result = await store.read("U1")
        assert result == {"keep": "yes"}


class TestUserMemoryListAll:
    async def test_list_all_empty(self, store: UserMemoryStore) -> None:
        result = await store.list_all("U1")
        assert result == []

    async def test_list_all_returns_entries(
        self,
        store: UserMemoryStore,
    ) -> None:
        await store.write("U1", "a", "1")
        await store.write("U1", "b", "2")
        entries = await store.list_all("U1")
        assert len(entries) == 2
        keys = {e["key"] for e in entries}
        assert keys == {"a", "b"}
