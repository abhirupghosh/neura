"""Enhanced tool registry with tier awareness and caching (NEURA-292).

Replaces the simple agents.tools.ToolRegistry with category browsing,
tier-based loading, Redis caching, and MySQL persistence support.
"""

from __future__ import annotations

import json
from typing import Any

import structlog

from neura.agents.schema import ToolCategory, ToolDefinition, ToolTier
from neura.redis_keys import tool_category_key
from neura.tools.search import ToolSearchEngine, ToolSummary

log = structlog.get_logger()

# Redis cache TTL for category lists: 5 minutes.
_CATEGORY_CACHE_TTL = 300


class ToolRegistry:
    """Enhanced tool registry with tier awareness and optional persistence.

    Parameters:
        redis: Async Redis client (optional).
        db: Database connection / repository (optional).
    """

    def __init__(
        self,
        redis: Any | None = None,
        db: Any | None = None,
    ) -> None:
        self._redis = redis
        self._db = db
        self._tools: dict[str, ToolDefinition] = {}
        self._search_engine = ToolSearchEngine()

    # ------------------------------------------------------------------
    # Core CRUD
    # ------------------------------------------------------------------

    def register(self, tool: ToolDefinition) -> None:
        """Register a tool definition.

        Args:
            tool: The tool definition to register.

        Raises:
            ValueError: If a tool with the same name is already registered.
        """
        if tool.name in self._tools:
            raise ValueError(f"Tool '{tool.name}' is already registered")
        self._tools[tool.name] = tool
        self._search_engine.set_tools(list(self._tools.values()))
        log.info("tool_registered", name=tool.name, tier=tool.tier, category=tool.category)

    def get(self, name: str) -> ToolDefinition:
        """Get a tool by name.

        Args:
            name: Tool name.

        Returns:
            The ToolDefinition.

        Raises:
            KeyError: If no tool with that name exists.
        """
        if name not in self._tools:
            raise KeyError(f"Tool '{name}' not found in registry")
        return self._tools[name]

    def list_all(self) -> list[ToolDefinition]:
        """Return all registered tool definitions."""
        return list(self._tools.values())

    # ------------------------------------------------------------------
    # Filtering
    # ------------------------------------------------------------------

    def list_by_category(self, category: ToolCategory) -> list[ToolDefinition]:
        """Return tools belonging to *category*.

        Args:
            category: The category to filter by.

        Returns:
            List of matching ToolDefinitions.
        """
        return [t for t in self._tools.values() if t.category == category]

    def list_by_tier(self, tier: ToolTier) -> list[ToolDefinition]:
        """Return tools belonging to *tier*.

        Args:
            tier: The tier to filter by.

        Returns:
            List of matching ToolDefinitions.
        """
        return [t for t in self._tools.values() if t.tier == tier]

    def search(
        self,
        query: str,
        category: ToolCategory | None = None,
        limit: int = 10,
    ) -> list[ToolSummary]:
        """Search tools by keyword with optional category filter.

        Args:
            query: Search query string.
            category: Optional category filter.
            limit: Maximum results.

        Returns:
            Ranked list of ToolSummary.
        """
        return self._search_engine.search(query, category=category, limit=limit)

    # ------------------------------------------------------------------
    # Redis cache helpers
    # ------------------------------------------------------------------

    async def cache_category(self, category: ToolCategory) -> None:
        """Cache tools for *category* in Redis.

        Args:
            category: The category to cache.
        """
        if self._redis is None:
            return
        tools = self.list_by_category(category)
        key = tool_category_key(category.value)
        data = json.dumps([t.model_dump(mode="json") for t in tools])
        await self._redis.set(key, data, ex=_CATEGORY_CACHE_TTL)
        log.debug("category_cached", category=category, count=len(tools))

    async def get_cached_category(self, category: ToolCategory) -> list[ToolDefinition] | None:
        """Load tools for *category* from Redis cache.

        Args:
            category: The category to load.

        Returns:
            Cached list or None if cache miss.
        """
        if self._redis is None:
            return None
        key = tool_category_key(category.value)
        raw = await self._redis.get(key)
        if raw is None:
            return None
        items = json.loads(raw)
        return [ToolDefinition.model_validate(item) for item in items]

    # ------------------------------------------------------------------
    # MySQL persistence helpers
    # ------------------------------------------------------------------

    async def save_to_db(self, tool: ToolDefinition) -> None:
        """Persist a tool definition to the database.

        This is a no-op when ``db`` is None.

        Args:
            tool: The tool definition to save.
        """
        if self._db is None:
            return
        # Delegate to whatever repository interface the db object exposes.
        if hasattr(self._db, "save_tool_definition"):
            await self._db.save_tool_definition(tool.model_dump(mode="json"))
            log.debug("tool_saved_to_db", name=tool.name)

    async def load_from_db(self) -> list[ToolDefinition]:
        """Load all tool definitions from the database.

        Returns:
            List of loaded ToolDefinitions (empty if db is None).
        """
        if self._db is None:
            return []
        if not hasattr(self._db, "load_tool_definitions"):
            return []
        rows = await self._db.load_tool_definitions()
        tools: list[ToolDefinition] = []
        for row in rows:
            td = ToolDefinition.model_validate(row)
            tools.append(td)
            if td.name not in self._tools:
                self._tools[td.name] = td
        self._search_engine.set_tools(list(self._tools.values()))
        log.info("tools_loaded_from_db", count=len(tools))
        return tools

    # ------------------------------------------------------------------
    # Housekeeping
    # ------------------------------------------------------------------

    def clear(self) -> None:
        """Remove all registered tools."""
        self._tools.clear()
        self._search_engine.set_tools([])
