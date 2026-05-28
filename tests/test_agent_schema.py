"""Tests for ToolDefinition schema."""

from __future__ import annotations

from neura.agents.schema import ToolDefinition


class TestToolDefinition:
    def test_minimal_tool(self) -> None:
        """Tool can be created with only name."""
        tool = ToolDefinition(name="read_file")
        assert tool.name == "read_file"
        assert tool.description == ""
        assert tool.command_template is None
        assert tool.function_ref is None

    def test_command_tool(self) -> None:
        """Tool with a command template."""
        tool = ToolDefinition(
            name="git_diff",
            description="Run git diff",
            command_template="git diff {path}",
        )
        assert tool.command_template == "git diff {path}"
        assert tool.function_ref is None

    def test_function_tool(self) -> None:
        """Tool with a function reference."""
        tool = ToolDefinition(
            name="analyze",
            description="Analyze code",
            function_ref="neura.tools.analyze:run",
        )
        assert tool.function_ref == "neura.tools.analyze:run"
        assert tool.command_template is None
