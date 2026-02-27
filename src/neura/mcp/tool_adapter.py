"""Adapts MCP tool descriptions to ToolDefinition models."""

from __future__ import annotations

import contextlib
import json
from typing import Any

from neura.agents.schema import ToolCategory, ToolDefinition, ToolTier


def mcp_tool_to_definition(
    tool_data: dict[str, Any],
    server_name: str,
    always_loaded: list[str] | None = None,
    categories: list[str] | None = None,
) -> ToolDefinition:
    """Convert an MCP tool description to a ToolDefinition.

    Args:
        tool_data: Raw tool dict from MCP tools/list response.
        server_name: Name of the MCP server.
        always_loaded: List of tool names that are always loaded.
        categories: List of categories from the server config.
    """
    name = tool_data.get("name", "")
    always = always_loaded or []
    tier = ToolTier.ALWAYS if name in always else ToolTier.DEFERRED

    category = ToolCategory.CUSTOM
    if categories:
        with contextlib.suppress(ValueError):
            category = ToolCategory(categories[0])

    return ToolDefinition(
        name=name,
        description=tool_data.get("description", ""),
        source="mcp",
        input_schema=tool_data.get("inputSchema", {}),
        tier=tier,
        category=category,
        tags=categories or [],
        token_estimate=_estimate_tokens(tool_data),
        server_name=server_name,
    )


def _estimate_tokens(tool_data: dict[str, Any]) -> int:
    """Rough token estimate for a tool definition."""
    text = json.dumps(tool_data)
    return len(text) // 4  # Rough char-to-token ratio
