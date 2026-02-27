"""Repo-scoped memory store -- keyed by owner/repo (NEURA-301).

Stores per-repository conventions, coding standards, and project facts
permanently in MySQL via the MemoryRepository.  Falls back to an
in-memory dict when no database is available.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:
    from neura.db.repositories.memories import MemoryRepository

log = structlog.get_logger(__name__)


class RepoMemoryStore:
    """Per-repository permanent memory backed by MySQL.

    Args:
        repo: Optional MemoryRepository for MySQL persistence.
              When ``None``, an in-memory dict is used instead.
    """

    SCOPE = "repo"

    def __init__(self, repo: MemoryRepository | None = None) -> None:
        self._repo = repo
        # In-memory fallback: {scope_key: {key: {value, created_at, updated_at}}}
        self._cache: dict[str, dict[str, dict[str, Any]]] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def read(self, owner: str, repo: str) -> dict[str, Any]:
        """Read all memories for a repository.

        Args:
            owner: Repository owner (e.g. ``abhirupghosh``).
            repo: Repository name (e.g. ``platform``).

        Returns:
            Dict mapping memory keys to their values.
        """
        scope_key = self._scope_key(owner, repo)
        if self._repo is not None:
            rows = await self._repo.list_by_scope(self.SCOPE, scope_key)
            return self._rows_to_dict(rows)

        entries = self._cache.get(scope_key, {})
        return {k: v["value"] for k, v in entries.items()}

    async def write(
        self,
        owner: str,
        repo: str,
        key: str,
        value: Any,
    ) -> None:
        """Write or update a memory entry for a repository.

        Args:
            owner: Repository owner.
            repo: Repository name.
            key: Memory key (e.g. ``coding_style``).
            value: Value to store.
        """
        scope_key = self._scope_key(owner, repo)
        content = json.dumps({"key": key, "value": value})
        metadata = json.dumps({"owner": owner, "repo": repo})

        if self._repo is not None:
            existing = await self._repo.get_by_scope_and_content_key(
                self.SCOPE,
                scope_key,
                key,
            )
            if existing:
                await self._repo.update(existing["id"], content=content)
            else:
                await self._repo.create(
                    scope=self.SCOPE,
                    scope_key=scope_key,
                    content=content,
                    metadata_json=metadata,
                )
            log.debug("repo_memory.write", owner=owner, repo=repo, key=key)
            return

        # In-memory fallback
        if scope_key not in self._cache:
            self._cache[scope_key] = {}
        now = datetime.now(tz=UTC).isoformat()
        self._cache[scope_key][key] = {
            "value": value,
            "created_at": (self._cache.get(scope_key, {}).get(key, {}).get("created_at", now)),
            "updated_at": now,
        }
        log.debug("repo_memory.write_fallback", owner=owner, repo=repo, key=key)

    async def search(
        self,
        owner: str,
        repo: str,
        query: str,
    ) -> list[dict[str, Any]]:
        """Search repo memories by keyword.

        Args:
            owner: Repository owner.
            repo: Repository name.
            query: Search query string.

        Returns:
            List of matching memory dicts with key, value, and score.
        """
        scope_key = self._scope_key(owner, repo)

        if self._repo is not None:
            rows = await self._repo.search_by_content(
                self.SCOPE,
                scope_key,
                query,
            )
            return self._rows_to_search_results(rows, query)

        # In-memory search
        entries = self._cache.get(scope_key, {})
        results: list[dict[str, Any]] = []
        query_lower = query.lower()
        for key, entry in entries.items():
            value_str = str(entry["value"]).lower()
            if query_lower in key.lower() or query_lower in value_str:
                results.append({"key": key, "value": entry["value"], "score": 1.0})
        return results

    async def delete(self, owner: str, repo: str, key: str) -> None:
        """Delete a memory entry for a repository.

        Args:
            owner: Repository owner.
            repo: Repository name.
            key: Memory key to delete.
        """
        scope_key = self._scope_key(owner, repo)

        if self._repo is not None:
            existing = await self._repo.get_by_scope_and_content_key(
                self.SCOPE,
                scope_key,
                key,
            )
            if existing:
                await self._repo.delete(existing["id"])
            log.debug("repo_memory.delete", owner=owner, repo=repo, key=key)
            return

        if scope_key in self._cache:
            self._cache[scope_key].pop(key, None)
        log.debug("repo_memory.delete_fallback", owner=owner, repo=repo, key=key)

    async def list_all(self, owner: str, repo: str) -> list[dict[str, Any]]:
        """List all memory entries for a repository.

        Args:
            owner: Repository owner.
            repo: Repository name.

        Returns:
            List of dicts with key and value.
        """
        memories = await self.read(owner, repo)
        return [{"key": k, "value": v} for k, v in memories.items()]

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _scope_key(owner: str, repo: str) -> str:
        """Build the scope key for a repository."""
        return f"{owner}/{repo}"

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
