"""Tests for memory-related Redis key helpers (NEURA-301)."""

from __future__ import annotations

from neura.redis_keys import memory_chat_key, memory_repo_key, memory_user_key


class TestMemoryChatKey:
    def test_basic(self) -> None:
        assert memory_chat_key("C1:ts1") == "memory:chat:C1:ts1"

    def test_starts_with_prefix(self) -> None:
        assert memory_chat_key("any").startswith("memory:chat:")

    def test_contains_chat_id(self) -> None:
        assert "C1:ts1" in memory_chat_key("C1:ts1")

    def test_different_chats_produce_different_keys(self) -> None:
        assert memory_chat_key("C1:ts1") != memory_chat_key("C2:ts2")


class TestMemoryUserKey:
    def test_basic(self) -> None:
        assert memory_user_key("U12345") == "memory:user:U12345"

    def test_starts_with_prefix(self) -> None:
        assert memory_user_key("any").startswith("memory:user:")

    def test_contains_user_id(self) -> None:
        assert "U12345" in memory_user_key("U12345")

    def test_different_users_produce_different_keys(self) -> None:
        assert memory_user_key("U1") != memory_user_key("U2")


class TestMemoryRepoKey:
    def test_basic(self) -> None:
        assert memory_repo_key("acme", "app") == "memory:repo:acme/app"

    def test_starts_with_prefix(self) -> None:
        assert memory_repo_key("o", "r").startswith("memory:repo:")

    def test_contains_owner_and_repo(self) -> None:
        key = memory_repo_key("acme", "app")
        assert "acme" in key
        assert "app" in key

    def test_different_repos_produce_different_keys(self) -> None:
        assert memory_repo_key("a", "b") != memory_repo_key("c", "d")
