"""Tests for MCP server registry (NEURA-276)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from neura.agents.schema import ToolDefinition
from neura.mcp.client_manager import MCPClientManager
from neura.mcp.registry import MCPServerRegistry
from neura.mcp.server_config import MCPServerConfig


@pytest.fixture
def mock_manager() -> MCPClientManager:
    """Create a manager with a mock transport."""
    mgr = MCPClientManager()
    config = MCPServerConfig(
        name="test-server",
        transport="http",
        url="https://mcp.test",
        categories=["code"],
        always_loaded_tools=["read_file"],
    )
    mgr._configs["test-server"] = config
    mock_transport = AsyncMock()
    mock_transport.send_request = AsyncMock(
        return_value={
            "tools": [
                {"name": "read_file", "description": "Read a file"},
                {"name": "write_file", "description": "Write a file"},
            ]
        }
    )
    mgr._transports["test-server"] = mock_transport
    return mgr


class TestMCPServerRegistry:
    @pytest.mark.asyncio
    async def test_get_tools_from_server(self, mock_manager: MCPClientManager) -> None:
        """get_tools discovers tools from server when no cache."""
        registry = MCPServerRegistry(mock_manager)
        tools = await registry.get_tools("test-server")
        assert len(tools) == 2
        assert tools[0].name == "read_file"
        assert tools[0].source == "mcp"
        assert tools[0].server_name == "test-server"

    @pytest.mark.asyncio
    async def test_get_tools_uses_memory_cache(self, mock_manager: MCPClientManager) -> None:
        """Second call returns from in-memory cache."""
        registry = MCPServerRegistry(mock_manager)
        tools1 = await registry.get_tools("test-server")
        tools2 = await registry.get_tools("test-server")
        assert tools1 == tools2
        # Transport should only be called once
        transport = mock_manager._transports["test-server"]
        transport.send_request.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_tools_uses_redis_cache(self, mock_manager: MCPClientManager) -> None:
        """get_tools reads from Redis when available."""
        mock_redis = AsyncMock()
        cached_tools = [
            ToolDefinition(
                name="cached_tool", description="From cache", source="mcp", server_name="test"
            ).model_dump()
        ]
        mock_redis.get = AsyncMock(return_value=json.dumps(cached_tools))

        registry = MCPServerRegistry(mock_manager, redis=mock_redis)
        tools = await registry.get_tools("test-server")
        assert len(tools) == 1
        assert tools[0].name == "cached_tool"

    @pytest.mark.asyncio
    async def test_get_tools_writes_redis_cache(self, mock_manager: MCPClientManager) -> None:
        """get_tools writes to Redis after discovery."""
        mock_redis = AsyncMock()
        mock_redis.get = AsyncMock(return_value=None)

        registry = MCPServerRegistry(mock_manager, redis=mock_redis)
        await registry.get_tools("test-server")
        mock_redis.set.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_tools_redis_failure_falls_through(
        self, mock_manager: MCPClientManager
    ) -> None:
        """Redis failure in read falls through to server discovery."""
        mock_redis = AsyncMock()
        mock_redis.get = AsyncMock(side_effect=Exception("Redis down"))
        mock_redis.set = AsyncMock(side_effect=Exception("Redis down"))

        registry = MCPServerRegistry(mock_manager, redis=mock_redis)
        tools = await registry.get_tools("test-server")
        assert len(tools) == 2  # Falls through to server

    @pytest.mark.asyncio
    async def test_discover_all_tools(self, mock_manager: MCPClientManager) -> None:
        """discover_all_tools returns tools keyed by server name."""
        registry = MCPServerRegistry(mock_manager)
        all_tools = await registry.discover_all_tools()
        assert "test-server" in all_tools
        assert len(all_tools["test-server"]) == 2

    @pytest.mark.asyncio
    async def test_discover_all_tools_handles_failures(self) -> None:
        """discover_all_tools continues past server failures."""
        mgr = MCPClientManager()
        mock_transport = AsyncMock()
        mock_transport.send_request = AsyncMock(side_effect=Exception("Server error"))
        mgr._transports["bad-server"] = mock_transport
        mgr._configs["bad-server"] = MagicMock()

        registry = MCPServerRegistry(mgr)
        all_tools = await registry.discover_all_tools()
        assert "bad-server" not in all_tools

    @pytest.mark.asyncio
    async def test_invalidate_cache_specific(self, mock_manager: MCPClientManager) -> None:
        """invalidate_cache clears cache for specific server."""
        registry = MCPServerRegistry(mock_manager)
        registry._tool_cache["test-server"] = [ToolDefinition(name="t", source="mcp")]
        registry._tool_cache["other"] = [ToolDefinition(name="o", source="mcp")]

        await registry.invalidate_cache("test-server")
        assert "test-server" not in registry._tool_cache
        assert "other" in registry._tool_cache

    @pytest.mark.asyncio
    async def test_invalidate_cache_all(self, mock_manager: MCPClientManager) -> None:
        """invalidate_cache with no arg clears all caches."""
        registry = MCPServerRegistry(mock_manager)
        registry._tool_cache["s1"] = [ToolDefinition(name="t", source="mcp")]
        registry._tool_cache["s2"] = [ToolDefinition(name="t", source="mcp")]

        await registry.invalidate_cache()
        assert registry._tool_cache == {}

    @pytest.mark.asyncio
    async def test_invalidate_cache_clears_redis(self, mock_manager: MCPClientManager) -> None:
        """invalidate_cache also deletes Redis keys."""
        mock_redis = AsyncMock()
        registry = MCPServerRegistry(mock_manager, redis=mock_redis)
        registry._tool_cache["test-server"] = [ToolDefinition(name="t", source="mcp")]

        await registry.invalidate_cache("test-server")
        mock_redis.delete.assert_called_once_with("mcp:test-server:tools")
        assert "test-server" not in registry._tool_cache
