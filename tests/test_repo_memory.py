"""Tests for RepoMemoryStore (NEURA-301)."""

from __future__ import annotations

import pytest

from neura.memory.repo_memory import RepoMemoryStore


@pytest.fixture
def store() -> RepoMemoryStore:
    """Return a RepoMemoryStore with in-memory fallback."""
    return RepoMemoryStore()


class TestRepoMemoryRead:
    async def test_read_empty(self, store: RepoMemoryStore) -> None:
        result = await store.read("acme", "app")
        assert result == {}

    async def test_read_after_write(self, store: RepoMemoryStore) -> None:
        await store.write("acme", "app", "formatter", "black")
        result = await store.read("acme", "app")
        assert result == {"formatter": "black"}

    async def test_read_multiple_keys(self, store: RepoMemoryStore) -> None:
        await store.write("acme", "app", "formatter", "black")
        await store.write("acme", "app", "test_framework", "pytest")
        result = await store.read("acme", "app")
        assert result == {"formatter": "black", "test_framework": "pytest"}

    async def test_read_different_repos_isolated(
        self,
        store: RepoMemoryStore,
    ) -> None:
        await store.write("acme", "app1", "key", "val1")
        await store.write("acme", "app2", "key", "val2")
        assert (await store.read("acme", "app1"))["key"] == "val1"
        assert (await store.read("acme", "app2"))["key"] == "val2"


class TestRepoMemoryWrite:
    async def test_write_creates_entry(self, store: RepoMemoryStore) -> None:
        await store.write("acme", "app", "convention", "async/await")
        result = await store.read("acme", "app")
        assert result.get("convention") == "async/await"

    async def test_write_overwrites_existing(
        self,
        store: RepoMemoryStore,
    ) -> None:
        await store.write("acme", "app", "convention", "callbacks")
        await store.write("acme", "app", "convention", "async/await")
        result = await store.read("acme", "app")
        assert result["convention"] == "async/await"

    async def test_write_preserves_created_at(
        self,
        store: RepoMemoryStore,
    ) -> None:
        await store.write("acme", "app", "key", "val1")
        created = store._cache["acme/app"]["key"]["created_at"]
        await store.write("acme", "app", "key", "val2")
        assert store._cache["acme/app"]["key"]["created_at"] == created


class TestRepoMemorySearch:
    async def test_search_finds_by_key(
        self,
        store: RepoMemoryStore,
    ) -> None:
        await store.write("acme", "app", "formatter", "black")
        results = await store.search("acme", "app", "formatter")
        assert len(results) >= 1
        assert results[0]["key"] == "formatter"

    async def test_search_finds_by_value(
        self,
        store: RepoMemoryStore,
    ) -> None:
        await store.write("acme", "app", "formatter", "black")
        results = await store.search("acme", "app", "black")
        assert len(results) >= 1

    async def test_search_no_match(self, store: RepoMemoryStore) -> None:
        await store.write("acme", "app", "formatter", "black")
        results = await store.search("acme", "app", "ruff")
        assert len(results) == 0

    async def test_search_case_insensitive(
        self,
        store: RepoMemoryStore,
    ) -> None:
        await store.write("acme", "app", "Formatter", "Black")
        results = await store.search("acme", "app", "black")
        assert len(results) >= 1


class TestRepoMemoryDelete:
    async def test_delete_removes_entry(
        self,
        store: RepoMemoryStore,
    ) -> None:
        await store.write("acme", "app", "key", "val")
        await store.delete("acme", "app", "key")
        result = await store.read("acme", "app")
        assert "key" not in result

    async def test_delete_nonexistent_is_noop(
        self,
        store: RepoMemoryStore,
    ) -> None:
        await store.delete("acme", "app", "nonexistent")

    async def test_delete_preserves_other_keys(
        self,
        store: RepoMemoryStore,
    ) -> None:
        await store.write("acme", "app", "keep", "yes")
        await store.write("acme", "app", "remove", "no")
        await store.delete("acme", "app", "remove")
        result = await store.read("acme", "app")
        assert result == {"keep": "yes"}


class TestRepoMemoryListAll:
    async def test_list_all_empty(self, store: RepoMemoryStore) -> None:
        result = await store.list_all("acme", "app")
        assert result == []

    async def test_list_all_returns_entries(
        self,
        store: RepoMemoryStore,
    ) -> None:
        await store.write("acme", "app", "a", "1")
        await store.write("acme", "app", "b", "2")
        entries = await store.list_all("acme", "app")
        assert len(entries) == 2
        keys = {e["key"] for e in entries}
        assert keys == {"a", "b"}


class TestRepoMemoryScopeKey:
    def test_scope_key_format(self) -> None:
        assert RepoMemoryStore._scope_key("acme", "app") == "acme/app"
