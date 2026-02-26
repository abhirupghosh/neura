"""Tests for the ToolOrchestrator (NEURA-292)."""

from __future__ import annotations

import pytest

from neura.agents.schema import ToolCategory, ToolDefinition, ToolTier
from neura.errors import ToolNotFoundError
from neura.tools.budget import ContextBudgetManager
from neura.tools.orchestrator import ToolOrchestrator
from neura.tools.registry import ToolRegistry


def _tool(
    name: str,
    tier: ToolTier = ToolTier.DEFERRED,
    tokens: int = 200,
) -> ToolDefinition:
    return ToolDefinition(
        name=name,
        description=f"Tool {name}",
        tier=tier,
        category=ToolCategory.CUSTOM,
        token_estimate=tokens,
    )


@pytest.fixture
def registry() -> ToolRegistry:
    r = ToolRegistry()
    r.register(_tool("always_a", ToolTier.ALWAYS_LOADED, 100))
    r.register(_tool("always_b", ToolTier.ALWAYS_LOADED, 100))
    r.register(_tool("deferred_x", ToolTier.DEFERRED, 300))
    r.register(_tool("deferred_y", ToolTier.DEFERRED, 300))
    return r


@pytest.fixture
def budget_mgr() -> ContextBudgetManager:
    return ContextBudgetManager(redis=None, default_budget=1000)


@pytest.fixture
def orchestrator(registry: ToolRegistry, budget_mgr: ContextBudgetManager) -> ToolOrchestrator:
    return ToolOrchestrator(registry=registry, budget_manager=budget_mgr)


class TestToolOrchestrator:
    def test_bootstrap_loads_always_tools(self, orchestrator: ToolOrchestrator) -> None:
        loaded = orchestrator.bootstrap_session("s1")
        names = {t.name for t in loaded}
        assert "always_a" in names
        assert "always_b" in names
        assert "deferred_x" not in names

    def test_get_session_tools_after_bootstrap(self, orchestrator: ToolOrchestrator) -> None:
        orchestrator.bootstrap_session("s1")
        tools = orchestrator.get_session_tools("s1")
        assert len(tools) == 2

    def test_load_deferred_tool(self, orchestrator: ToolOrchestrator) -> None:
        orchestrator.bootstrap_session("s1")
        evicted = orchestrator.load_tool("s1", "deferred_x")
        assert isinstance(evicted, list)
        tools = orchestrator.get_session_tools("s1")
        names = {t.name for t in tools}
        assert "deferred_x" in names

    def test_load_unknown_tool_raises(self, orchestrator: ToolOrchestrator) -> None:
        with pytest.raises(ToolNotFoundError):
            orchestrator.load_tool("s1", "nonexistent")

    def test_unload_tool(self, orchestrator: ToolOrchestrator) -> None:
        orchestrator.bootstrap_session("s1")
        orchestrator.load_tool("s1", "deferred_x")
        assert orchestrator.unload_tool("s1", "deferred_x") is True
        names = {t.name for t in orchestrator.get_session_tools("s1")}
        assert "deferred_x" not in names

    def test_unload_nonexistent_returns_false(self, orchestrator: ToolOrchestrator) -> None:
        assert orchestrator.unload_tool("s1", "nope") is False

    def test_get_budget_usage(self, orchestrator: ToolOrchestrator) -> None:
        orchestrator.bootstrap_session("s1")
        usage = orchestrator.get_budget_usage("s1")
        # always_a (100) + always_b (100) = 200
        assert usage.prompt_tokens == 200

    def test_load_triggers_eviction(self) -> None:
        """When budget is tight, loading a deferred tool evicts LRU."""
        registry = ToolRegistry()
        registry.register(_tool("a", ToolTier.ALWAYS_LOADED, 400))
        registry.register(_tool("b", ToolTier.DEFERRED, 400))
        registry.register(_tool("c", ToolTier.DEFERRED, 400))
        budget = ContextBudgetManager(redis=None, default_budget=800)
        orch = ToolOrchestrator(registry=registry, budget_manager=budget)

        orch.bootstrap_session("s1")
        orch.load_tool("s1", "b")
        # Budget is 800, used is 800. Loading c should evict a.
        evicted = orch.load_tool("s1", "c")
        assert "a" in evicted
