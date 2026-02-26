"""Tests for AgentLifecycleManager.spawn_sub_agent (NEURA-298)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from neura.agents.base import AgentResult
from neura.agents.lifecycle import (
    BACKEND_CLASSES,
    AgentLifecycleManager,
    SessionHandle,
)
from neura.agents.registry import AgentRegistry
from neura.agents.schema import AgentDefinition

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_definition(
    name: str = "test-agent",
    backend: str = "claude-cli",
    timeout: int = 30,
) -> AgentDefinition:
    return AgentDefinition(
        name=name,
        description="A test agent",
        backend=backend,
        timeout_seconds=timeout,
    )


def _make_result(exit_code: int = 0) -> AgentResult:
    return AgentResult(
        output="done",
        exit_code=exit_code,
        duration_seconds=1.0,
        backend="claude-cli",
    )


@pytest.fixture
def registry() -> AgentRegistry:
    AgentRegistry.reset()
    reg = AgentRegistry()
    reg.register(_make_definition("test-agent"))
    reg.register(_make_definition("sub-agent"))
    yield reg
    AgentRegistry.reset()


@pytest.fixture
def manager(registry: AgentRegistry) -> AgentLifecycleManager:
    return AgentLifecycleManager(registry=registry)


# ---------------------------------------------------------------------------
# spawn_sub_agent
# ---------------------------------------------------------------------------


class TestSpawnSubAgent:
    @pytest.mark.asyncio
    async def test_spawn_sub_agent_returns_session_handle(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        """spawn_sub_agent returns a SessionHandle."""
        mock_run = AsyncMock(return_value=_make_result())
        with patch.object(BACKEND_CLASSES["claude-cli"], "run", mock_run):
            parent_id, _ = await manager.spawn("test-agent", "parent task", tmp_path)

        handle = await manager.spawn_sub_agent(parent_id, "child task")
        assert isinstance(handle, SessionHandle)
        assert handle.parent_session_id == parent_id
        assert handle.agent_name == "test-agent"

    @pytest.mark.asyncio
    async def test_spawn_sub_agent_with_provider_name(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        """spawn_sub_agent uses the specified provider name."""
        mock_run = AsyncMock(return_value=_make_result())
        with patch.object(BACKEND_CLASSES["claude-cli"], "run", mock_run):
            parent_id, _ = await manager.spawn("test-agent", "parent", tmp_path)

        handle = await manager.spawn_sub_agent(parent_id, "child", provider_name="sub-agent")
        assert handle.agent_name == "sub-agent"

    @pytest.mark.asyncio
    async def test_spawn_sub_agent_tracks_child(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        """Sub-agent is tracked in the manager."""
        mock_run = AsyncMock(return_value=_make_result())
        with patch.object(BACKEND_CLASSES["claude-cli"], "run", mock_run):
            parent_id, _ = await manager.spawn("test-agent", "parent", tmp_path)

        handle = await manager.spawn_sub_agent(parent_id, "child")
        assert handle.session_id in manager._agents
        entry = manager._agents[handle.session_id]
        assert entry.parent_session_id == parent_id

    @pytest.mark.asyncio
    async def test_spawn_sub_agent_unknown_parent_raises(
        self, manager: AgentLifecycleManager
    ) -> None:
        """Raises KeyError for unknown parent session."""
        with pytest.raises(KeyError, match="not found"):
            await manager.spawn_sub_agent("nonexistent", "task")

    @pytest.mark.asyncio
    async def test_spawn_sub_agent_unknown_provider_raises(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        """Raises KeyError for unknown provider name."""
        mock_run = AsyncMock(return_value=_make_result())
        with patch.object(BACKEND_CLASSES["claude-cli"], "run", mock_run):
            parent_id, _ = await manager.spawn("test-agent", "parent", tmp_path)

        with pytest.raises(KeyError, match="not found"):
            await manager.spawn_sub_agent(parent_id, "task", provider_name="nonexistent")

    @pytest.mark.asyncio
    async def test_spawn_sub_agent_working_dir(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        """Sub-agent working dir is derived from parent session."""
        mock_run = AsyncMock(return_value=_make_result())
        with patch.object(BACKEND_CLASSES["claude-cli"], "run", mock_run):
            parent_id, _ = await manager.spawn("test-agent", "parent", tmp_path)

        handle = await manager.spawn_sub_agent(parent_id, "child")
        assert isinstance(handle.working_dir, Path)
        assert parent_id in str(handle.working_dir)

    @pytest.mark.asyncio
    async def test_spawn_sub_agent_unique_ids(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        """Each sub-agent gets a unique session ID."""
        mock_run = AsyncMock(return_value=_make_result())
        with patch.object(BACKEND_CLASSES["claude-cli"], "run", mock_run):
            parent_id, _ = await manager.spawn("test-agent", "parent", tmp_path)

        h1 = await manager.spawn_sub_agent(parent_id, "child 1")
        h2 = await manager.spawn_sub_agent(parent_id, "child 2")
        assert h1.session_id != h2.session_id
