"""Tests for the unified MemoryStore (NEURA-301)."""

from __future__ import annotations

import pytest

from neura.memory.chat_memory import ChatMemoryStore
from neura.memory.repo_memory import RepoMemoryStore
from neura.memory.store import MemoryScope, MemoryStore
from neura.memory.user_memory import UserMemoryStore


@pytest.fixture
def store() -> MemoryStore:
    """Return a MemoryStore backed by in-memory fallback stores."""
    return MemoryStore(
        user_store=UserMemoryStore(),
        chat_store=ChatMemoryStore(),
        repo_store=RepoMemoryStore(),
    )


class TestMemoryScope:
    def test_user_scope(self) -> None:
        assert MemoryScope.USER == "user"

    def test_chat_scope(self) -> None:
        assert MemoryScope.CHAT == "chat"

    def test_repo_scope(self) -> None:
        assert MemoryScope.REPO == "repo"

    def test_scope_from_string(self) -> None:
        assert MemoryScope("user") == MemoryScope.USER
        assert MemoryScope("chat") == MemoryScope.CHAT
        assert MemoryScope("repo") == MemoryScope.REPO


class TestMemoryStoreRead:
    async def test_read_user_scope_empty(self, store: MemoryStore) -> None:
        result = await store.read(MemoryScope.USER, "U12345")
        assert result == {}

    async def test_read_chat_scope_empty(self, store: MemoryStore) -> None:
        result = await store.read(MemoryScope.CHAT, "C001:ts123")
        assert result == {}

    async def test_read_repo_scope_empty(self, store: MemoryStore) -> None:
        result = await store.read(MemoryScope.REPO, "owner/repo")
        assert result == {}

    async def test_read_accepts_string_scope(self, store: MemoryStore) -> None:
        result = await store.read("user", "U12345")
        assert result == {}


class TestMemoryStoreWrite:
    async def test_write_and_read_user(self, store: MemoryStore) -> None:
        await store.write(
            MemoryScope.USER,
            "U12345",
            "dark",
            context={"user_id": "U12345", "memory_key": "theme"},
        )
        result = await store.read(MemoryScope.USER, "U12345")
        assert result.get("theme") == "dark"

    async def test_write_and_read_chat(self, store: MemoryStore) -> None:
        await store.write(
            MemoryScope.CHAT,
            "C001:ts123",
            "discussed API design",
            context={"memory_key": "topic"},
        )
        result = await store.read(MemoryScope.CHAT, "C001:ts123")
        assert result.get("topic") == "discussed API design"

    async def test_write_and_read_repo(self, store: MemoryStore) -> None:
        await store.write(
            MemoryScope.REPO,
            "acme/app",
            "use black formatter",
            context={"repo_owner": "acme", "repo_name": "app", "memory_key": "formatter"},
        )
        result = await store.read(MemoryScope.REPO, "acme/app")
        assert result.get("formatter") == "use black formatter"


class TestMemoryStoreSearch:
    async def test_search_user(self, store: MemoryStore) -> None:
        await store.write(
            MemoryScope.USER,
            "U1",
            "python",
            context={"user_id": "U1", "memory_key": "language"},
        )
        results = await store.search(
            MemoryScope.USER,
            "python",
            context={"user_id": "U1"},
        )
        assert len(results) >= 1

    async def test_search_chat(self, store: MemoryStore) -> None:
        await store.write(
            MemoryScope.CHAT,
            "C1:ts1",
            "API design patterns",
            context={"memory_key": "topic"},
        )
        results = await store.search(
            MemoryScope.CHAT,
            "API",
            context={"chat_id": "C1:ts1"},
        )
        assert len(results) >= 1

    async def test_search_repo(self, store: MemoryStore) -> None:
        await store.write(
            MemoryScope.REPO,
            "acme/app",
            "pytest",
            context={"repo_owner": "acme", "repo_name": "app", "memory_key": "test_framework"},
        )
        results = await store.search(
            MemoryScope.REPO,
            "pytest",
            context={"repo_owner": "acme", "repo_name": "app"},
        )
        assert len(results) >= 1


class TestMemoryStoreDelete:
    async def test_delete_user(self, store: MemoryStore) -> None:
        await store.write(
            MemoryScope.USER,
            "U1",
            "val",
            context={"user_id": "U1", "memory_key": "k"},
        )
        await store.delete(
            MemoryScope.USER,
            "U1",
            context={"user_id": "U1", "memory_key": "k"},
        )
        result = await store.read(MemoryScope.USER, "U1")
        assert "k" not in result

    async def test_delete_chat(self, store: MemoryStore) -> None:
        await store.write(
            MemoryScope.CHAT,
            "C1:ts1",
            "val",
            context={"memory_key": "k"},
        )
        await store.delete(
            MemoryScope.CHAT,
            "C1:ts1",
            context={"memory_key": "k"},
        )
        result = await store.read(MemoryScope.CHAT, "C1:ts1")
        assert "k" not in result

    async def test_delete_repo(self, store: MemoryStore) -> None:
        await store.write(
            MemoryScope.REPO,
            "a/b",
            "val",
            context={"repo_owner": "a", "repo_name": "b", "memory_key": "k"},
        )
        await store.delete(
            MemoryScope.REPO,
            "a/b",
            context={"repo_owner": "a", "repo_name": "b", "memory_key": "k"},
        )
        result = await store.read(MemoryScope.REPO, "a/b")
        assert "k" not in result


class TestParseRepoKey:
    def test_parse_from_slash_key(self) -> None:
        owner, repo = MemoryStore._parse_repo_key("owner/repo", {})
        assert owner == "owner"
        assert repo == "repo"

    def test_parse_from_context(self) -> None:
        owner, repo = MemoryStore._parse_repo_key(
            "ignored",
            {"repo_owner": "acme", "repo_name": "app"},
        )
        assert owner == "acme"
        assert repo == "app"

    def test_context_takes_precedence(self) -> None:
        owner, repo = MemoryStore._parse_repo_key(
            "other/repo",
            {"repo_owner": "acme", "repo_name": "app"},
        )
        assert owner == "acme"
        assert repo == "app"


class TestMemoryStoreDefaultStores:
    def test_creates_default_stores(self) -> None:
        store = MemoryStore()
        assert store._user is not None
        assert store._chat is not None
        assert store._repo is not None
