"""Tests for the ContextBudgetManager (NEURA-293)."""

from __future__ import annotations

import pytest

from neura.agents.schema import ToolCategory, ToolDefinition, ToolTier
from neura.tools.budget import DEFAULT_BUDGET, ContextBudgetManager


def _tool(name: str, tokens: int = 200) -> ToolDefinition:
    """Helper to create a tool definition."""
    return ToolDefinition(
        name=name,
        description=f"Tool {name}",
        token_estimate=tokens,
        tier=ToolTier.DEFERRED,
        category=ToolCategory.CUSTOM,
    )


class TestContextBudgetManager:
    @pytest.fixture
    def mgr(self) -> ContextBudgetManager:
        return ContextBudgetManager(redis=None, default_budget=1000)

    def test_can_load_empty_session(self, mgr: ContextBudgetManager) -> None:
        tool = _tool("a", tokens=500)
        assert mgr.can_load("s1", tool) is True

    def test_can_load_exceeds_budget(self, mgr: ContextBudgetManager) -> None:
        tool = _tool("big", tokens=1500)
        # Tool is bigger than the entire budget.
        assert mgr.can_load("s1", tool) is False

    def test_load_single_tool(self, mgr: ContextBudgetManager) -> None:
        tool = _tool("a", tokens=400)
        evicted = mgr.load("s1", tool)
        assert evicted == []
        loaded = mgr.get_loaded_tools("s1")
        assert len(loaded) == 1
        assert loaded[0].name == "a"

    def test_load_already_loaded_moves_to_end(self, mgr: ContextBudgetManager) -> None:
        a = _tool("a", tokens=300)
        b = _tool("b", tokens=300)
        mgr.load("s1", a)
        mgr.load("s1", b)
        mgr.load("s1", a)  # Re-load a
        loaded = mgr.get_loaded_tools("s1")
        assert [t.name for t in loaded] == ["b", "a"]

    def test_load_evicts_lru(self, mgr: ContextBudgetManager) -> None:
        a = _tool("a", tokens=400)
        b = _tool("b", tokens=400)
        c = _tool("c", tokens=400)
        mgr.load("s1", a)
        mgr.load("s1", b)
        # Budget is 1000, used is 800.  Loading c (400) needs 1200 > 1000.
        evicted = mgr.load("s1", c)
        assert "a" in evicted
        loaded = mgr.get_loaded_tools("s1")
        names = [t.name for t in loaded]
        assert "a" not in names
        assert "c" in names

    def test_evict_existing_tool(self, mgr: ContextBudgetManager) -> None:
        tool = _tool("a", tokens=300)
        mgr.load("s1", tool)
        assert mgr.evict("s1", "a") is True
        assert mgr.get_loaded_tools("s1") == []

    def test_evict_nonexistent_returns_false(self, mgr: ContextBudgetManager) -> None:
        assert mgr.evict("s1", "nope") is False

    def test_get_usage(self, mgr: ContextBudgetManager) -> None:
        mgr.load("s1", _tool("a", tokens=300))
        mgr.load("s1", _tool("b", tokens=200))
        usage = mgr.get_usage("s1")
        assert usage.prompt_tokens == 500
        assert usage.total_tokens == 500

    def test_get_budget(self, mgr: ContextBudgetManager) -> None:
        assert mgr.get_budget("s1") == 1000

    def test_default_budget(self) -> None:
        mgr = ContextBudgetManager(redis=None)
        assert mgr.get_budget("s1") == DEFAULT_BUDGET

    def test_sessions_are_independent(self, mgr: ContextBudgetManager) -> None:
        mgr.load("s1", _tool("a", tokens=300))
        mgr.load("s2", _tool("b", tokens=400))
        assert len(mgr.get_loaded_tools("s1")) == 1
        assert len(mgr.get_loaded_tools("s2")) == 1
        assert mgr.get_loaded_tools("s1")[0].name == "a"
        assert mgr.get_loaded_tools("s2")[0].name == "b"

    def test_multiple_evictions(self, mgr: ContextBudgetManager) -> None:
        """When a big tool is loaded, multiple small tools may be evicted."""
        mgr.load("s1", _tool("a", tokens=200))
        mgr.load("s1", _tool("b", tokens=200))
        mgr.load("s1", _tool("c", tokens=200))
        # Used: 600. Loading a 500-token tool needs 1100 > 1000.
        evicted = mgr.load("s1", _tool("big", tokens=500))
        # Must evict enough to free 100 tokens.
        assert len(evicted) >= 1
        loaded_names = {t.name for t in mgr.get_loaded_tools("s1")}
        assert "big" in loaded_names
