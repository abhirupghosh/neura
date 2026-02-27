"""Tests for MemoryRetrieval (NEURA-301)."""

from __future__ import annotations

import pytest

from neura.memory.chat_memory import ChatMemoryStore
from neura.memory.repo_memory import RepoMemoryStore
from neura.memory.retrieval import MemoryEntry, MemoryRetrieval
from neura.memory.store import MemoryScope, MemoryStore
from neura.memory.user_memory import UserMemoryStore


@pytest.fixture
async def populated_store() -> MemoryStore:
    """Return a MemoryStore with some pre-populated data."""
    user_store = UserMemoryStore()
    chat_store = ChatMemoryStore()
    repo_store = RepoMemoryStore()
    store = MemoryStore(
        user_store=user_store,
        chat_store=chat_store,
        repo_store=repo_store,
    )

    # User memories
    await store.write(
        MemoryScope.USER,
        "U1",
        "python",
        context={"user_id": "U1", "memory_key": "language"},
    )
    await store.write(
        MemoryScope.USER,
        "U1",
        "dark",
        context={"user_id": "U1", "memory_key": "theme"},
    )

    # Chat memories
    await store.write(
        MemoryScope.CHAT,
        "C1:ts1",
        "API design discussion",
        context={"memory_key": "topic"},
    )

    # Repo memories
    await store.write(
        MemoryScope.REPO,
        "acme/app",
        "use black formatter",
        context={"repo_owner": "acme", "repo_name": "app", "memory_key": "formatter"},
    )
    await store.write(
        MemoryScope.REPO,
        "acme/app",
        "use pytest for testing",
        context={"repo_owner": "acme", "repo_name": "app", "memory_key": "testing"},
    )

    return store


@pytest.fixture
def retrieval(populated_store: MemoryStore) -> MemoryRetrieval:
    return MemoryRetrieval(store=populated_store)


class TestMemoryEntry:
    def test_memory_entry_creation(self) -> None:
        entry = MemoryEntry(
            key="language",
            value="python",
            scope=MemoryScope.USER,
            relevance_score=0.9,
        )
        assert entry.key == "language"
        assert entry.value == "python"
        assert entry.scope == MemoryScope.USER
        assert entry.relevance_score == 0.9

    def test_memory_entry_defaults(self) -> None:
        entry = MemoryEntry(key="k", value="v", scope=MemoryScope.CHAT)
        assert entry.relevance_score == 0.0
        assert entry.created_at is not None


class TestMemoryRetrievalSearch:
    async def test_search_user_scope(
        self,
        retrieval: MemoryRetrieval,
    ) -> None:
        results = await retrieval.search(
            "python",
            scope=MemoryScope.USER,
            context={"user_id": "U1"},
        )
        assert len(results) >= 1
        assert any(e.key == "language" for e in results)

    async def test_search_repo_scope(
        self,
        retrieval: MemoryRetrieval,
    ) -> None:
        results = await retrieval.search(
            "formatter",
            scope=MemoryScope.REPO,
            context={"repo_owner": "acme", "repo_name": "app"},
        )
        assert len(results) >= 1
        assert any(e.key == "formatter" for e in results)

    async def test_search_chat_scope(
        self,
        retrieval: MemoryRetrieval,
    ) -> None:
        results = await retrieval.search(
            "API",
            scope=MemoryScope.CHAT,
            context={"chat_id": "C1:ts1"},
        )
        assert len(results) >= 1

    async def test_search_all_scopes(
        self,
        retrieval: MemoryRetrieval,
    ) -> None:
        results = await retrieval.search(
            "python",
            context={
                "user_id": "U1",
                "chat_id": "C1:ts1",
                "repo_owner": "acme",
                "repo_name": "app",
            },
        )
        assert len(results) >= 1

    async def test_search_respects_limit(
        self,
        retrieval: MemoryRetrieval,
    ) -> None:
        results = await retrieval.search(
            "use",
            scope=MemoryScope.REPO,
            context={"repo_owner": "acme", "repo_name": "app"},
            limit=1,
        )
        assert len(results) <= 1

    async def test_search_returns_sorted_by_score(
        self,
        retrieval: MemoryRetrieval,
    ) -> None:
        results = await retrieval.search(
            "python language",
            scope=MemoryScope.USER,
            context={"user_id": "U1"},
        )
        if len(results) >= 2:
            for i in range(len(results) - 1):
                assert results[i].relevance_score >= results[i + 1].relevance_score

    async def test_search_no_match(
        self,
        retrieval: MemoryRetrieval,
    ) -> None:
        results = await retrieval.search(
            "nonexistent_xyz_123",
            scope=MemoryScope.USER,
            context={"user_id": "U1"},
        )
        assert len(results) == 0


class TestResolveScopes:
    def test_explicit_scope(self) -> None:
        scopes = MemoryRetrieval._resolve_scopes(MemoryScope.USER, {})
        assert scopes == [MemoryScope.USER]

    def test_scope_from_context_user(self) -> None:
        scopes = MemoryRetrieval._resolve_scopes(None, {"user_id": "U1"})
        assert MemoryScope.USER in scopes

    def test_scope_from_context_chat(self) -> None:
        scopes = MemoryRetrieval._resolve_scopes(None, {"chat_id": "C1:ts1"})
        assert MemoryScope.CHAT in scopes

    def test_scope_from_context_repo(self) -> None:
        scopes = MemoryRetrieval._resolve_scopes(
            None,
            {"repo_owner": "acme", "repo_name": "app"},
        )
        assert MemoryScope.REPO in scopes

    def test_all_scopes_when_no_context(self) -> None:
        scopes = MemoryRetrieval._resolve_scopes(None, {})
        assert set(scopes) == set(MemoryScope)

    def test_string_scope(self) -> None:
        scopes = MemoryRetrieval._resolve_scopes("user", {})
        assert scopes == [MemoryScope.USER]


class TestRanking:
    def test_rank_boosts_keyword_matches(self) -> None:
        entries = [
            MemoryEntry(
                key="language",
                value="python",
                scope=MemoryScope.USER,
                relevance_score=1.0,
            ),
            MemoryEntry(
                key="theme",
                value="dark",
                scope=MemoryScope.USER,
                relevance_score=1.0,
            ),
        ]
        ranked = MemoryRetrieval._rank(entries, "python")
        # "language python" contains "python", "theme dark" does not
        python_entry = next(e for e in ranked if e.key == "language")
        theme_entry = next(e for e in ranked if e.key == "theme")
        assert python_entry.relevance_score > theme_entry.relevance_score

    def test_rank_empty_query(self) -> None:
        entries = [
            MemoryEntry(key="k", value="v", scope=MemoryScope.USER, relevance_score=0.5),
        ]
        ranked = MemoryRetrieval._rank(entries, "")
        assert ranked == entries

    def test_rank_empty_entries(self) -> None:
        ranked = MemoryRetrieval._rank([], "query")
        assert ranked == []
