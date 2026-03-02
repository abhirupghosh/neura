"""MCP server registry with Redis-cached tool lists."""

from __future__ import annotations

import contextlib
import json
from typing import Any

import structlog

from neura.agents.schema import ToolDefinition
from neura.mcp.client_manager import MCPClientManager
from neura.mcp.tool_adapter import mcp_tool_to_definition
from neura.redis_keys import mcp_tools_key

logger = structlog.get_logger(__name__)

# Cache TTL for tool lists: 5 minutes
TOOL_CACHE_TTL = 300


class MCPServerRegistry:
    """Registry of MCP servers with tool caching."""

    def __init__(self, client_manager: MCPClientManager, redis: Any | None = None) -> None:
        self._manager = client_manager
        self._redis = redis
        self._tool_cache: dict[str, list[ToolDefinition]] = {}

    async def discover_all_tools(self) -> dict[str, list[ToolDefinition]]:
        """Discover tools from all connected MCP servers."""
        all_tools: dict[str, list[ToolDefinition]] = {}
        for server_name in self._manager.list_servers():
            try:
                tools = await self.get_tools(server_name)
                all_tools[server_name] = tools
            except Exception as e:
                logger.error("mcp.discovery_failed", server=server_name, error=str(e))
        return all_tools

    async def get_tools(self, server_name: str) -> list[ToolDefinition]:
        """Get tools for a server, using cache if available."""
        # Check in-memory cache
        if server_name in self._tool_cache:
            return self._tool_cache[server_name]

        # Check Redis cache
        if self._redis:
            cache_key = mcp_tools_key(server_name)
            try:
                cached = await self._redis.get(cache_key)
                if cached:
                    tools_data = json.loads(cached)
                    tools = [ToolDefinition.model_validate(t) for t in tools_data]
                    self._tool_cache[server_name] = tools
                    return tools
            except Exception:
                pass

        # Discover from server
        config = self._manager.get_config(server_name)
        raw_tools = await self._manager.discover_tools(server_name)
        tools = [
            mcp_tool_to_definition(
                t,
                server_name=server_name,
                always_loaded=config.always_loaded_tools if config else None,
                categories=config.categories if config else None,
            )
            for t in raw_tools
        ]

        # Cache results
        self._tool_cache[server_name] = tools
        if self._redis:
            cache_key = mcp_tools_key(server_name)
            try:
                tools_json = json.dumps([t.model_dump() for t in tools])
                await self._redis.set(cache_key, tools_json, ex=TOOL_CACHE_TTL)
            except Exception:
                pass

        return tools

    async def invalidate_cache(self, server_name: str | None = None) -> None:
        """Invalidate tool cache for a server or all servers.

        Clears both the in-memory cache and the corresponding Redis keys
        so stale tool definitions are not served after invalidation.
        """
        if server_name:
            self._tool_cache.pop(server_name, None)
            if self._redis:
                with contextlib.suppress(Exception):
                    await self._redis.delete(mcp_tools_key(server_name))
        else:
            if self._redis:
                keys = [mcp_tools_key(name) for name in self._tool_cache]
                with contextlib.suppress(Exception):
                    for key in keys:
                        await self._redis.delete(key)
            self._tool_cache.clear()
