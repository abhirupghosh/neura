"""Unified memory store delegating to scope-specific backends (NEURA-301).

The MemoryStore provides a single facade for reading and writing memories
across three scopes:

- USER: keyed by Slack user ID, permanent MySQL storage.
- CHAT: keyed by channel:thread_ts, Redis-cached with MySQL archive.
- REPO: keyed by owner/repo, permanent MySQL storage.

Each scope is handled by a dedicated store class.  The unified interface
accepts a ``scope`` parameter and forwards to the appropriate backend.
"""

from __future__ import annotations

import enum
from typing import Any

import structlog

from neura.memory.chat_memory import ChatMemoryStore
from neura.memory.repo_memory import RepoMemoryStore
from neura.memory.user_memory import UserMemoryStore

log = structlog.get_logger(__name__)


class MemoryScope(enum.StrEnum):
    """Supported memory scopes."""

    USER = "user"
    CHAT = "chat"
    REPO = "repo"


class MemoryStore:
    """Unified memory interface delegating to scope-specific stores.

    Args:
        user_store: Store for user-scoped memories.
        chat_store: Store for chat-scoped memories.
        repo_store: Store for repo-scoped memories.
    """

    def __init__(
        self,
        user_store: UserMemoryStore | None = None,
        chat_store: ChatMemoryStore | None = None,
        repo_store: RepoMemoryStore | None = None,
    ) -> None:
        self._user = user_store or UserMemoryStore()
        self._chat = chat_store or ChatMemoryStore()
        self._repo = repo_store or RepoMemoryStore()

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    async def read(
        self,
        scope: MemoryScope | str,
        key: str,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Read memories for a given scope and key.

        Args:
            scope: The memory scope (user, chat, repo).
            key: The primary key within that scope (user_id, chat_id, owner/repo).
            context: Optional context dict with user_id, channel, thread_ts, etc.

        Returns:
            Dict of key-value memory entries.
        """
        scope = MemoryScope(scope)
        context = context or {}
        log.debug("memory.read", scope=scope.value, key=key)

        if scope == MemoryScope.USER:
            return await self._user.read(key)
        if scope == MemoryScope.CHAT:
            return await self._chat.read(key)
        if scope == MemoryScope.REPO:
            owner, repo = self._parse_repo_key(key, context)
            return await self._repo.read(owner, repo)
        return {}

    async def write(
        self,
        scope: MemoryScope | str,
        key: str,
        value: Any,
        context: dict[str, Any] | None = None,
    ) -> None:
        """Write a memory entry.

        Args:
            scope: The memory scope.
            key: The primary key within the scope.
            value: The value to store (for user/repo the ``key`` inside
                value is used as the memory key; for chat, ``key`` is the
                chat_id and ``value`` should be a dict).
            context: Optional context dict.
        """
        scope = MemoryScope(scope)
        context = context or {}
        log.debug("memory.write", scope=scope.value, key=key)

        if scope == MemoryScope.USER:
            user_id = context.get("user_id", key)
            mem_key = context.get("memory_key", key)
            await self._user.write(user_id, mem_key, value)
        elif scope == MemoryScope.CHAT:
            chat_id = key
            mem_key = context.get("memory_key", "default")
            await self._chat.write(chat_id, mem_key, value)
        elif scope == MemoryScope.REPO:
            owner, repo = self._parse_repo_key(key, context)
            mem_key = context.get("memory_key", key)
            await self._repo.write(owner, repo, mem_key, value)

    async def search(
        self,
        scope: MemoryScope | str,
        query: str,
        context: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Search memories by keyword within a scope.

        Args:
            scope: The memory scope to search.
            query: Search query string.
            context: Optional context dict.

        Returns:
            List of matching memory dicts.
        """
        scope = MemoryScope(scope)
        context = context or {}
        log.debug("memory.search", scope=scope.value, query=query)

        if scope == MemoryScope.USER:
            user_id = context.get("user_id", "")
            return await self._user.search(user_id, query)
        if scope == MemoryScope.CHAT:
            chat_id = context.get("chat_id", "")
            return await self._chat.search(chat_id, query)
        if scope == MemoryScope.REPO:
            owner = context.get("repo_owner", "")
            repo = context.get("repo_name", "")
            return await self._repo.search(owner, repo, query)
        return []

    async def delete(
        self,
        scope: MemoryScope | str,
        key: str,
        context: dict[str, Any] | None = None,
    ) -> None:
        """Delete a memory entry.

        Args:
            scope: The memory scope.
            key: The primary key within the scope.
            context: Optional context dict.
        """
        scope = MemoryScope(scope)
        context = context or {}
        log.debug("memory.delete", scope=scope.value, key=key)

        if scope == MemoryScope.USER:
            user_id = context.get("user_id", key)
            mem_key = context.get("memory_key", key)
            await self._user.delete(user_id, mem_key)
        elif scope == MemoryScope.CHAT:
            chat_id = key
            mem_key = context.get("memory_key", "default")
            await self._chat.delete(chat_id, mem_key)
        elif scope == MemoryScope.REPO:
            owner, repo = self._parse_repo_key(key, context)
            mem_key = context.get("memory_key", key)
            await self._repo.delete(owner, repo, mem_key)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_repo_key(
        key: str,
        context: dict[str, Any],
    ) -> tuple[str, str]:
        """Extract owner and repo from key or context.

        The key can be ``owner/repo`` or the context can contain
        ``repo_owner`` and ``repo_name`` fields.
        """
        owner = context.get("repo_owner", "")
        repo = context.get("repo_name", "")
        if not owner and "/" in key:
            parts = key.split("/", 1)
            owner, repo = parts[0], parts[1]
        return owner, repo
