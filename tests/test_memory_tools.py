"""Tests for memory meta-tools (NEURA-302)."""

from __future__ import annotations

import pytest

from neura.agents.schema import ToolCategory, ToolDefinition, ToolTier
from neura.memory.chat_memory import ChatMemoryStore
from neura.memory.repo_memory import RepoMemoryStore
from neura.memory.store import MemoryStore
from neura.memory.user_memory import UserMemoryStore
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
    """Configure meta_tools with a registry, orchestrator, and memory store."""
    registry = ToolRegistry()
    registry.register(_tool("read_file", ToolCategory.FILE))
    budget = ContextBudgetManager(redis=None, default_budget=2000)
    orchestrator = ToolOrchestrator(registry=registry, budget_manager=budget)
    memory_store = MemoryStore(
        user_store=UserMemoryStore(),
        chat_store=ChatMemoryStore(),
        repo_store=RepoMemoryStore(),
    )
    meta_tools.configure(registry, orchestrator, memory_store=memory_store)
    yield
    meta_tools._registry = None
    meta_tools._orchestrator = None
    meta_tools._memory_store = None


class TestMemoryRead:
    async def test_read_empty_user(self) -> None:
        result = await meta_tools.memory_read("user", "U1")
        assert result["scope"] == "user"
        assert result["memories"] == {}

    async def test_read_after_write(self) -> None:
        await meta_tools.memory_write(
            "user",
            "U1",
            "python",
            context={"user_id": "U1", "memory_key": "language"},
        )
        result = await meta_tools.memory_read("user", "U1")
        assert result["memories"].get("language") == "python"

    async def test_read_not_configured(self) -> None:
        meta_tools._memory_store = None
        result = await meta_tools.memory_read("user", "U1")
        assert "error" in result

    async def test_read_chat_scope(self) -> None:
        await meta_tools.memory_write(
            "chat",
            "C1:ts1",
            "API design",
            context={"memory_key": "topic"},
        )
        result = await meta_tools.memory_read("chat", "C1:ts1")
        assert result["memories"].get("topic") == "API design"

    async def test_read_repo_scope(self) -> None:
        await meta_tools.memory_write(
            "repo",
            "acme/app",
            "black",
            context={"repo_owner": "acme", "repo_name": "app", "memory_key": "formatter"},
        )
        result = await meta_tools.memory_read("repo", "acme/app")
        assert result["memories"].get("formatter") == "black"


class TestMemoryWrite:
    async def test_write_user(self) -> None:
        result = await meta_tools.memory_write(
            "user",
            "U1",
            "dark",
            context={"user_id": "U1", "memory_key": "theme"},
        )
        assert result["status"] == "written"

    async def test_write_not_configured(self) -> None:
        meta_tools._memory_store = None
        result = await meta_tools.memory_write("user", "U1", "val")
        assert "error" in result

    async def test_write_returns_scope_and_key(self) -> None:
        result = await meta_tools.memory_write(
            "chat",
            "C1:ts1",
            "notes",
            context={"memory_key": "type"},
        )
        assert result["scope"] == "chat"
        assert result["key"] == "C1:ts1"
