"""Tests for the enhanced ToolDefinition schema (NEURA-292)."""

from __future__ import annotations

from neura.agents.schema import ToolCategory, ToolDefinition, ToolTier


class TestToolTierEnum:
    def test_values(self) -> None:
        assert ToolTier.ALWAYS_LOADED.value == "always_loaded"
        assert ToolTier.DEFERRED.value == "deferred"


class TestToolCategoryEnum:
    def test_all_categories_exist(self) -> None:
        expected = {
            "filesystem",
            "git",
            "code_analysis",
            "communication",
            "database",
            "search",
            "testing",
            "deployment",
            "mcp",
            "meta",
            "custom",
        }
        actual = {c.value for c in ToolCategory}
        assert expected == actual


class TestEnhancedToolDefinition:
    def test_defaults(self) -> None:
        td = ToolDefinition(name="test")
        assert td.tier == ToolTier.DEFERRED
        assert td.category == ToolCategory.CUSTOM
        assert td.token_estimate == 200
        assert td.parameters_schema == {}
        assert td.mcp_server is None

    def test_full_definition(self) -> None:
        td = ToolDefinition(
            name="read_file",
            description="Read a file",
            tier=ToolTier.ALWAYS_LOADED,
            category=ToolCategory.FILESYSTEM,
            token_estimate=150,
            parameters_schema={"type": "object"},
            mcp_server="filesystem-server",
        )
        assert td.tier == ToolTier.ALWAYS_LOADED
        assert td.category == ToolCategory.FILESYSTEM
        assert td.mcp_server == "filesystem-server"

    def test_backward_compatible(self) -> None:
        """Old-style ToolDefinition still works."""
        td = ToolDefinition(
            name="old_tool",
            description="Legacy tool",
            command_template="echo {msg}",
            function_ref="module.func",
        )
        assert td.name == "old_tool"
        assert td.command_template == "echo {msg}"
        assert td.tier == ToolTier.DEFERRED

    def test_serialization_roundtrip(self) -> None:
        td = ToolDefinition(
            name="test",
            tier=ToolTier.ALWAYS_LOADED,
            category=ToolCategory.GIT,
        )
        data = td.model_dump(mode="json")
        restored = ToolDefinition.model_validate(data)
        assert restored == td
