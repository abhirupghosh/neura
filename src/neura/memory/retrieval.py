"""Memory retrieval with cross-scope search and relevance ranking (NEURA-301).

Provides a high-level search interface over all memory scopes with
simple keyword-overlap relevance ranking.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import structlog

from neura.memory.store import MemoryScope, MemoryStore

log = structlog.get_logger(__name__)


@dataclass
class MemoryEntry:
    """A single memory entry with metadata and relevance score."""

    key: str
    value: Any
    scope: MemoryScope
    relevance_score: float = 0.0
    created_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))


class MemoryRetrieval:
    """Cross-scope memory search with relevance ranking.

    Args:
        store: The unified MemoryStore instance.
    """

    def __init__(self, store: MemoryStore) -> None:
        self._store = store

    async def search(
        self,
        query: str,
        scope: MemoryScope | str | None = None,
        context: dict[str, Any] | None = None,
        limit: int = 10,
    ) -> list[MemoryEntry]:
        """Search memories with relevance ranking.

        When ``scope`` is provided, searches only that scope.  When
        ``scope`` is ``None``, searches all scopes for which sufficient
        context is available.

        Args:
            query: Search query string.
            scope: Optional scope to restrict the search.
            context: Context dict with user_id, chat_id, repo_owner, etc.
            limit: Maximum number of results to return.

        Returns:
            List of MemoryEntry objects sorted by relevance score
            (highest first).
        """
        context = context or {}
        entries: list[MemoryEntry] = []

        scopes_to_search = self._resolve_scopes(scope, context)

        for s in scopes_to_search:
            try:
                results = await self._store.search(s, query, context)
                for r in results:
                    entries.append(
                        MemoryEntry(
                            key=r.get("key", ""),
                            value=r.get("value", ""),
                            scope=s,
                            relevance_score=r.get("score", 0.0),
                        )
                    )
            except Exception:
                log.debug("memory_retrieval.scope_search_failed", scope=s.value)

        # Re-rank by keyword overlap against query
        entries = self._rank(entries, query)

        # Sort by relevance score descending
        entries.sort(key=lambda e: e.relevance_score, reverse=True)

        log.debug(
            "memory_retrieval.search",
            query=query,
            total=len(entries),
            returned=min(len(entries), limit),
        )
        return entries[:limit]

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_scopes(
        scope: MemoryScope | str | None,
        context: dict[str, Any],
    ) -> list[MemoryScope]:
        """Determine which scopes to search based on scope param and context."""
        if scope is not None:
            return [MemoryScope(scope)]

        scopes: list[MemoryScope] = []
        if context.get("user_id"):
            scopes.append(MemoryScope.USER)
        if context.get("chat_id"):
            scopes.append(MemoryScope.CHAT)
        if context.get("repo_owner") and context.get("repo_name"):
            scopes.append(MemoryScope.REPO)

        # If no context is available, search all scopes
        if not scopes:
            scopes = list(MemoryScope)

        return scopes

    @staticmethod
    def _rank(
        entries: list[MemoryEntry],
        query: str,
    ) -> list[MemoryEntry]:
        """Re-rank entries by keyword overlap with the query.

        Uses a simple word-overlap scoring approach.  The final score
        is the average of the original score and the keyword overlap
        ratio.
        """
        if not query:
            return entries

        query_words = set(query.lower().split())
        if not query_words:
            return entries

        for entry in entries:
            text = f"{entry.key} {entry.value}".lower()
            text_words = set(text.split())
            overlap = len(query_words & text_words)
            keyword_score = overlap / len(query_words)
            # Average the original score with the keyword score
            entry.relevance_score = (entry.relevance_score + keyword_score) / 2

        return entries
