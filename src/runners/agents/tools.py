"""Tool registry — registry of tools available to agents."""

from __future__ import annotations

from runners.agents.schema import ToolDefinition


class ToolRegistry:
    """Registry of tools available to agents."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}
        self._agent_tools: dict[str, list[str]] = {}

    def register_tool(self, tool_def: ToolDefinition) -> None:
        """Register a tool definition.

        Args:
            tool_def: The tool definition to register.

        Raises:
            ValueError: If a tool with the same name is already registered.
        """
        if tool_def.name in self._tools:
            raise ValueError(f"Tool '{tool_def.name}' is already registered")
        self._tools[tool_def.name] = tool_def

    def get_tool(self, name: str) -> ToolDefinition:
        """Get a tool definition by name.

        Args:
            name: The tool name.

        Returns:
            The tool definition.

        Raises:
            KeyError: If no tool with that name is registered.
        """
        if name not in self._tools:
            raise KeyError(f"Tool '{name}' not found in registry")
        return self._tools[name]

    def get_tools_for_agent(self, agent_name: str) -> list[ToolDefinition]:
        """Get all tools assigned to a specific agent.

        Args:
            agent_name: The name of the agent.

        Returns:
            List of tool definitions assigned to the agent.
        """
        tool_names = self._agent_tools.get(agent_name, [])
        return [self._tools[name] for name in tool_names if name in self._tools]

    def assign_tools_to_agent(self, agent_name: str, tool_names: list[str]) -> None:
        """Assign tools to an agent by name.

        Args:
            agent_name: The name of the agent.
            tool_names: List of tool names to assign.
        """
        self._agent_tools[agent_name] = tool_names

    def list_tools(self) -> list[ToolDefinition]:
        """Return all registered tool definitions."""
        return list(self._tools.values())

    def clear(self) -> None:
        """Remove all registered tools and assignments. Useful for testing."""
        self._tools.clear()
        self._agent_tools.clear()
