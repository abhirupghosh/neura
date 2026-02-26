"""Tests for meta-tools (NEURA-294)."""

from __future__ import annotations

import pytest

from neura.agents.schema import ToolCategory, ToolDefinition, ToolTier
from neura.tools import meta_tools
from neura.tools.budget import ContextBudgetManager
from neura.tools.orchestrator import ToolOrchestrator
from neura.tools.registry import ToolRegistry


def _tool(name: str, category: ToolCategory = ToolCategory.CUSTOM) -> ToolDefinition:
    return ToolDefinition(
        name=name,
        description=f"Tool {name}",
        category=category,
        tier=ToolTier.DEFERRED,
        token_estimate=100,
    )


@pytest.fixture(autouse=True)
def _setup_meta_tools() -> None:
    """Configure meta_tools with a registry and orchestrator."""
    registry = ToolRegistry()
    registry.register(_tool("read_file", ToolCategory.FILESYSTEM))
    registry.register(_tool("git_diff", ToolCategory.GIT))
    registry.register(_tool("search_code", ToolCategory.SEARCH))
    budget = ContextBudgetManager(redis=None, default_budget=2000)
    orchestrator = ToolOrchestrator(registry=registry, budget_manager=budget)
    meta_tools.configure(registry, orchestrator)
    yield
    # Reset module-level state.
    meta_tools._registry = None
    meta_tools._orchestrator = None


class TestToolSearch:
    def test_search_finds_tools(self) -> None:
        results = meta_tools.tool_search("file")
        assert len(results) >= 1
        names = {r["name"] for r in results}
        assert "read_file" in names

    def test_search_with_category(self) -> None:
        results = meta_tools.tool_search("file", category="filesystem")
        assert all(r["category"] == "filesystem" for r in results)

    def test_search_invalid_category(self) -> None:
        results = meta_tools.tool_search("file", category="bogus")
        assert len(results) == 1
        assert "error" in results[0]

    def test_search_no_registry(self) -> None:
        meta_tools._registry = None
        results = meta_tools.tool_search("test")
        assert results[0]["error"] == "Tool registry not configured"


class TestLoadTool:
    def test_load_tool_success(self) -> None:
        result = meta_tools.load_tool("s1", "read_file")
        assert result["loaded"] == "read_file"
        assert isinstance(result["evicted"], list)

    def test_load_tool_unknown(self) -> None:
        result = meta_tools.load_tool("s1", "nonexistent")
        assert "error" in result

    def test_load_tool_no_orchestrator(self) -> None:
        meta_tools._orchestrator = None
        result = meta_tools.load_tool("s1", "anything")
        assert "error" in result


class TestListCategories:
    def test_returns_all_categories(self) -> None:
        cats = meta_tools.list_categories()
        values = {c["value"] for c in cats}
        assert "filesystem" in values
        assert "git" in values
        assert "meta" in values
