"""Tests for MCP tool adapter (NEURA-276)."""

from __future__ import annotations

from neura.agents.schema import ToolCategory, ToolTier
from neura.mcp.tool_adapter import _estimate_tokens, mcp_tool_to_definition


class TestMCPToolToDefinition:
    def test_basic_conversion(self) -> None:
        """Convert a minimal MCP tool description."""
        tool_data = {"name": "read_file", "description": "Read a file"}
        td = mcp_tool_to_definition(tool_data, server_name="filesystem")
        assert td.name == "read_file"
        assert td.description == "Read a file"
        assert td.source == "mcp"
        assert td.server_name == "filesystem"
        assert td.tier == ToolTier.DEFERRED
        assert td.category == ToolCategory.CUSTOM
        assert td.tags == []

    def test_always_loaded_tool(self) -> None:
        """Tool in always_loaded list gets ALWAYS tier."""
        tool_data = {"name": "read_file", "description": "Read a file"}
        td = mcp_tool_to_definition(
            tool_data, server_name="fs", always_loaded=["read_file", "write_file"]
        )
        assert td.tier == ToolTier.ALWAYS

    def test_deferred_tool(self) -> None:
        """Tool not in always_loaded list gets DEFERRED tier."""
        tool_data = {"name": "delete_file", "description": "Delete a file"}
        td = mcp_tool_to_definition(
            tool_data, server_name="fs", always_loaded=["read_file"]
        )
        assert td.tier == ToolTier.DEFERRED

    def test_with_valid_category(self) -> None:
        """First category from list is used if valid."""
        tool_data = {"name": "search", "description": "Search"}
        td = mcp_tool_to_definition(
            tool_data, server_name="s", categories=["search", "general"]
        )
        assert td.category == ToolCategory.SEARCH
        assert td.tags == ["search", "general"]

    def test_with_invalid_category(self) -> None:
        """Invalid category is gracefully ignored."""
        tool_data = {"name": "tool", "description": "A tool"}
        td = mcp_tool_to_definition(
            tool_data, server_name="s", categories=["nonexistent-category"]
        )
        assert td.category == ToolCategory.CUSTOM
        assert td.tags == ["nonexistent-category"]

    def test_with_input_schema(self) -> None:
        """inputSchema from tool data is preserved."""
        schema = {"type": "object", "properties": {"path": {"type": "string"}}}
        tool_data = {"name": "read", "description": "Read", "inputSchema": schema}
        td = mcp_tool_to_definition(tool_data, server_name="s")
        assert td.input_schema == schema

    def test_missing_fields_default(self) -> None:
        """Missing fields in tool_data default gracefully."""
        td = mcp_tool_to_definition({}, server_name="s")
        assert td.name == ""
        assert td.description == ""
        assert td.input_schema == {}

    def test_token_estimate_populated(self) -> None:
        """Token estimate is computed from tool data."""
        tool_data = {"name": "test", "description": "A test tool with a description"}
        td = mcp_tool_to_definition(tool_data, server_name="s")
        assert td.token_estimate > 0

    def test_no_always_loaded(self) -> None:
        """When always_loaded is None, all tools are DEFERRED."""
        tool_data = {"name": "test", "description": "Test"}
        td = mcp_tool_to_definition(tool_data, server_name="s", always_loaded=None)
        assert td.tier == ToolTier.DEFERRED


class TestEstimateTokens:
    def test_estimate_proportional_to_length(self) -> None:
        """Token estimate is roughly proportional to JSON length."""
        small = {"name": "x"}
        large = {"name": "x", "description": "A" * 400, "inputSchema": {"type": "object"}}
        assert _estimate_tokens(large) > _estimate_tokens(small)

    def test_empty_tool(self) -> None:
        """Empty tool data gives a small estimate."""
        assert _estimate_tokens({}) >= 0
