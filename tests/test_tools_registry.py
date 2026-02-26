"""Tests for the enhanced ToolRegistry in neura.tools.registry (NEURA-292)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from neura.agents.schema import ToolCategory, ToolDefinition, ToolTier
from neura.tools.registry import ToolRegistry


def _tool(
    name: str,
    category: ToolCategory = ToolCategory.CUSTOM,
    tier: ToolTier = ToolTier.DEFERRED,
) -> ToolDefinition:
    return ToolDefinition(
        name=name,
        description=f"Tool {name}",
        category=category,
        tier=tier,
        token_estimate=150,
    )


class TestToolRegistryCRUD:
    @pytest.fixture
    def registry(self) -> ToolRegistry:
        return ToolRegistry()

    def test_register_and_get(self, registry: ToolRegistry) -> None:
        tool = _tool("read_file")
        registry.register(tool)
        assert registry.get("read_file") == tool

    def test_register_duplicate_raises(self, registry: ToolRegistry) -> None:
        tool = _tool("read_file")
        registry.register(tool)
        with pytest.raises(ValueError, match="already registered"):
            registry.register(tool)

    def test_get_unknown_raises(self, registry: ToolRegistry) -> None:
        with pytest.raises(KeyError, match="not found"):
            registry.get("nonexistent")

    def test_list_all(self, registry: ToolRegistry) -> None:
        registry.register(_tool("a"))
        registry.register(_tool("b"))
        assert len(registry.list_all()) == 2

    def test_clear(self, registry: ToolRegistry) -> None:
        registry.register(_tool("a"))
        registry.clear()
        assert registry.list_all() == []


class TestToolRegistryFiltering:
    @pytest.fixture
    def registry(self) -> ToolRegistry:
        r = ToolRegistry()
        r.register(_tool("rf", ToolCategory.FILESYSTEM, ToolTier.ALWAYS_LOADED))
        r.register(_tool("wf", ToolCategory.FILESYSTEM, ToolTier.DEFERRED))
        r.register(_tool("gd", ToolCategory.GIT, ToolTier.DEFERRED))
        return r

    def test_list_by_category(self, registry: ToolRegistry) -> None:
        fs = registry.list_by_category(ToolCategory.FILESYSTEM)
        assert len(fs) == 2
        names = {t.name for t in fs}
        assert names == {"rf", "wf"}

    def test_list_by_category_empty(self, registry: ToolRegistry) -> None:
        assert registry.list_by_category(ToolCategory.DATABASE) == []

    def test_list_by_tier(self, registry: ToolRegistry) -> None:
        always = registry.list_by_tier(ToolTier.ALWAYS_LOADED)
        assert len(always) == 1
        assert always[0].name == "rf"

    def test_search(self, registry: ToolRegistry) -> None:
        results = registry.search("file")
        # search matches on name and description
        assert isinstance(results, list)


class TestToolRegistryRedisCache:
    @pytest.fixture
    def mock_redis(self) -> AsyncMock:
        return AsyncMock()

    @pytest.fixture
    def registry(self, mock_redis: AsyncMock) -> ToolRegistry:
        return ToolRegistry(redis=mock_redis)

    @pytest.mark.asyncio
    async def test_cache_category(
        self, registry: ToolRegistry, mock_redis: AsyncMock
    ) -> None:
        registry.register(
            _tool("read_file", ToolCategory.FILESYSTEM, ToolTier.ALWAYS_LOADED)
        )
        await registry.cache_category(ToolCategory.FILESYSTEM)
        mock_redis.set.assert_called_once()
        key = mock_redis.set.call_args[0][0]
        assert key == "tool:filesystem"

    @pytest.mark.asyncio
    async def test_get_cached_category_miss(
        self, registry: ToolRegistry, mock_redis: AsyncMock
    ) -> None:
        mock_redis.get.return_value = None
        result = await registry.get_cached_category(ToolCategory.GIT)
        assert result is None

    @pytest.mark.asyncio
    async def test_get_cached_category_hit(
        self, registry: ToolRegistry, mock_redis: AsyncMock
    ) -> None:
        tool = _tool("git_diff", ToolCategory.GIT)
        mock_redis.get.return_value = json.dumps([tool.model_dump(mode="json")])
        result = await registry.get_cached_category(ToolCategory.GIT)
        assert result is not None
        assert len(result) == 1
        assert result[0].name == "git_diff"

    @pytest.mark.asyncio
    async def test_cache_with_no_redis(self) -> None:
        registry = ToolRegistry(redis=None)
        # Should not raise.
        await registry.cache_category(ToolCategory.GIT)
        result = await registry.get_cached_category(ToolCategory.GIT)
        assert result is None


class TestToolRegistryDB:
    @pytest.mark.asyncio
    async def test_save_to_db_noop_without_db(self) -> None:
        registry = ToolRegistry(db=None)
        tool = _tool("a")
        # Should not raise.
        await registry.save_to_db(tool)

    @pytest.mark.asyncio
    async def test_save_to_db(self) -> None:
        mock_db = AsyncMock()
        registry = ToolRegistry(db=mock_db)
        tool = _tool("a")
        await registry.save_to_db(tool)
        mock_db.save_tool_definition.assert_called_once()

    @pytest.mark.asyncio
    async def test_load_from_db_empty(self) -> None:
        registry = ToolRegistry(db=None)
        result = await registry.load_from_db()
        assert result == []

    @pytest.mark.asyncio
    async def test_load_from_db(self) -> None:
        mock_db = AsyncMock()
        mock_db.load_tool_definitions.return_value = [
            {"name": "t1", "description": "Test tool"}
        ]
        registry = ToolRegistry(db=mock_db)
        tools = await registry.load_from_db()
        assert len(tools) == 1
        assert tools[0].name == "t1"
        # Also registered in-memory.
        assert registry.get("t1").name == "t1"
