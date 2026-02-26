"""Tests for ToolRegistry."""

from __future__ import annotations

import pytest

from runners.agents.schema import ToolDefinition
from runners.agents.tools import ToolRegistry


@pytest.fixture
def tool_registry() -> ToolRegistry:
    return ToolRegistry()


@pytest.fixture
def sample_tool() -> ToolDefinition:
    return ToolDefinition(
        name="read_file",
        description="Read a file from disk",
        command_template="cat {path}",
    )


class TestToolRegistry:
    def test_register_and_get(
        self, tool_registry: ToolRegistry, sample_tool: ToolDefinition
    ) -> None:
        """Can register and retrieve a tool."""
        tool_registry.register_tool(sample_tool)
        result = tool_registry.get_tool("read_file")
        assert result == sample_tool

    def test_get_nonexistent_raises(self, tool_registry: ToolRegistry) -> None:
        """Getting an unregistered tool raises KeyError."""
        with pytest.raises(KeyError, match="not found"):
            tool_registry.get_tool("nonexistent")

    def test_register_duplicate_raises(
        self, tool_registry: ToolRegistry, sample_tool: ToolDefinition
    ) -> None:
        """Registering a duplicate tool name raises ValueError."""
        tool_registry.register_tool(sample_tool)
        with pytest.raises(ValueError, match="already registered"):
            tool_registry.register_tool(sample_tool)

    def test_list_tools_empty(self, tool_registry: ToolRegistry) -> None:
        """list_tools returns empty list when no tools registered."""
        assert tool_registry.list_tools() == []

    def test_list_tools(self, tool_registry: ToolRegistry) -> None:
        """list_tools returns all registered tools."""
        t1 = ToolDefinition(name="tool-1", description="First")
        t2 = ToolDefinition(name="tool-2", description="Second")
        tool_registry.register_tool(t1)
        tool_registry.register_tool(t2)
        tools = tool_registry.list_tools()
        assert len(tools) == 2
        names = {t.name for t in tools}
        assert names == {"tool-1", "tool-2"}

    def test_get_tools_for_agent_empty(self, tool_registry: ToolRegistry) -> None:
        """get_tools_for_agent returns empty list for unknown agent."""
        assert tool_registry.get_tools_for_agent("unknown") == []

    def test_assign_and_get_tools_for_agent(self, tool_registry: ToolRegistry) -> None:
        """Can assign tools to an agent and retrieve them."""
        t1 = ToolDefinition(name="read_file", description="Read")
        t2 = ToolDefinition(name="git_diff", description="Diff")
        t3 = ToolDefinition(name="write_file", description="Write")
        tool_registry.register_tool(t1)
        tool_registry.register_tool(t2)
        tool_registry.register_tool(t3)

        tool_registry.assign_tools_to_agent("reviewer", ["read_file", "git_diff"])
        agent_tools = tool_registry.get_tools_for_agent("reviewer")
        assert len(agent_tools) == 2
        names = {t.name for t in agent_tools}
        assert names == {"read_file", "git_diff"}

    def test_get_tools_for_agent_skips_unregistered(self, tool_registry: ToolRegistry) -> None:
        """get_tools_for_agent silently skips tool names not in the registry."""
        t1 = ToolDefinition(name="read_file", description="Read")
        tool_registry.register_tool(t1)
        tool_registry.assign_tools_to_agent("agent", ["read_file", "nonexistent"])
        tools = tool_registry.get_tools_for_agent("agent")
        assert len(tools) == 1
        assert tools[0].name == "read_file"

    def test_clear(self, tool_registry: ToolRegistry, sample_tool: ToolDefinition) -> None:
        """clear removes all tools and assignments."""
        tool_registry.register_tool(sample_tool)
        tool_registry.assign_tools_to_agent("agent", ["read_file"])
        tool_registry.clear()
        assert tool_registry.list_tools() == []
        assert tool_registry.get_tools_for_agent("agent") == []
