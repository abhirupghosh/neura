"""Tests for AgentLifecycleManager."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from neura.agents.base import AgentResult, AgentStatus
from neura.agents.claude_agent_sdk_backend import ClaudeAgentSDKBackend
from neura.agents.lifecycle import (
    BACKEND_CLASSES,
    AgentLifecycleManager,
    RunningAgent,
    _create_backend,
)
from neura.agents.registry import AgentRegistry
from neura.agents.schema import AgentDefinition

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_definition(
    name: str = "test-agent",
    backend: str = "claude-cli",
    model: str | None = None,
    timeout: int = 30,
) -> AgentDefinition:
    return AgentDefinition(
        name=name,
        description="A test agent",
        backend=backend,
        model=model,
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
    reg.register(_make_definition("other-agent", model="opus"))
    yield reg
    AgentRegistry.reset()


@pytest.fixture
def manager(registry: AgentRegistry) -> AgentLifecycleManager:
    return AgentLifecycleManager(registry=registry)


# ---------------------------------------------------------------------------
# _create_backend
# ---------------------------------------------------------------------------


class TestCreateBackend:
    def test_creates_claude_cli(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        defn = _make_definition()
        backend = _create_backend(defn)
        assert backend.name == "claude-cli"

    def test_creates_claude_agent_sdk(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
        defn = _make_definition(backend="claude-agent-sdk")
        backend = _create_backend(defn)
        assert backend.name == "claude-agent-sdk"

    def test_unknown_backend_raises(self) -> None:
        defn = _make_definition(backend="nonexistent")
        with pytest.raises(ValueError, match="Unknown backend"):
            _create_backend(defn)


# ---------------------------------------------------------------------------
# spawn
# ---------------------------------------------------------------------------


class TestSpawn:
    @pytest.mark.asyncio
    async def test_spawn_returns_id_and_result(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        mock_run = AsyncMock(return_value=_make_result())
        with patch.object(
            BACKEND_CLASSES["claude-cli"], "run", mock_run
        ):
            agent_id, result = await manager.spawn("test-agent", "do work", tmp_path)

        assert isinstance(agent_id, str) and len(agent_id) == 12
        assert result.success is True
        mock_run.assert_called_once()

    @pytest.mark.asyncio
    async def test_spawn_passes_model_kwarg(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        mock_run = AsyncMock(return_value=_make_result())
        with patch.object(
            BACKEND_CLASSES["claude-cli"], "run", mock_run
        ):
            await manager.spawn("other-agent", "do it", tmp_path)

        _, kwargs = mock_run.call_args
        assert kwargs["model"] == "opus"

    @pytest.mark.asyncio
    async def test_spawn_unknown_agent_raises(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        with pytest.raises(KeyError, match="not found"):
            await manager.spawn("no-such-agent", "prompt", tmp_path)

    @pytest.mark.asyncio
    async def test_spawn_tracks_agent(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        mock_run = AsyncMock(return_value=_make_result())
        with patch.object(
            BACKEND_CLASSES["claude-cli"], "run", mock_run
        ):
            agent_id, _ = await manager.spawn("test-agent", "go", tmp_path)

        assert agent_id in manager._agents


# ---------------------------------------------------------------------------
# stop
# ---------------------------------------------------------------------------


class TestStop:
    @pytest.mark.asyncio
    async def test_stop_calls_backend_stop(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        mock_run = AsyncMock(return_value=_make_result())
        mock_stop = AsyncMock()
        with patch.object(BACKEND_CLASSES["claude-cli"], "run", mock_run), patch.object(
            BACKEND_CLASSES["claude-cli"], "stop", mock_stop
        ):
            agent_id, _ = await manager.spawn("test-agent", "go", tmp_path)
            await manager.stop(agent_id)

        mock_stop.assert_called_once()

    @pytest.mark.asyncio
    async def test_stop_unknown_agent_raises(
        self, manager: AgentLifecycleManager
    ) -> None:
        with pytest.raises(KeyError, match="not found"):
            await manager.stop("nonexistent-id")


# ---------------------------------------------------------------------------
# stop_all
# ---------------------------------------------------------------------------


class TestStopAll:
    @pytest.mark.asyncio
    async def test_stop_all_stops_every_agent(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        mock_run = AsyncMock(return_value=_make_result())
        mock_stop = AsyncMock()
        with patch.object(BACKEND_CLASSES["claude-cli"], "run", mock_run), patch.object(
            BACKEND_CLASSES["claude-cli"], "stop", mock_stop
        ):
            await manager.spawn("test-agent", "a", tmp_path)
            await manager.spawn("other-agent", "b", tmp_path)
            await manager.stop_all()

        assert mock_stop.call_count == 2

    @pytest.mark.asyncio
    async def test_stop_all_on_empty_manager(
        self, manager: AgentLifecycleManager
    ) -> None:
        await manager.stop_all()  # should not raise


# ---------------------------------------------------------------------------
# get_status
# ---------------------------------------------------------------------------


class TestGetStatus:
    @pytest.mark.asyncio
    async def test_get_status_after_spawn(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        mock_run = AsyncMock(return_value=_make_result())
        with patch.object(BACKEND_CLASSES["claude-cli"], "run", mock_run):
            agent_id, _ = await manager.spawn("test-agent", "go", tmp_path)

        status = manager.get_status(agent_id)
        assert isinstance(status, AgentStatus)

    @pytest.mark.asyncio
    async def test_get_status_unknown_raises(
        self, manager: AgentLifecycleManager
    ) -> None:
        with pytest.raises(KeyError, match="not found"):
            manager.get_status("nope")


# ---------------------------------------------------------------------------
# list_running
# ---------------------------------------------------------------------------


class TestListRunning:
    @pytest.mark.asyncio
    async def test_list_running_returns_all_tracked(
        self, manager: AgentLifecycleManager, tmp_path: Path
    ) -> None:
        mock_run = AsyncMock(return_value=_make_result())
        with patch.object(BACKEND_CLASSES["claude-cli"], "run", mock_run):
            await manager.spawn("test-agent", "a", tmp_path)
            await manager.spawn("other-agent", "b", tmp_path)

        agents = manager.list_running()
        assert len(agents) == 2
        assert all(isinstance(a, RunningAgent) for a in agents)
        names = {a.agent_name for a in agents}
        assert names == {"test-agent", "other-agent"}

    def test_list_running_empty(self, manager: AgentLifecycleManager) -> None:
        assert manager.list_running() == []


# ---------------------------------------------------------------------------
# spawn_streaming
# ---------------------------------------------------------------------------


class TestSpawnStreaming:
    @pytest.mark.asyncio
    async def test_spawn_streaming_returns_id_and_result(
        self, tmp_path: Path
    ) -> None:
        AgentRegistry.reset()
        reg = AgentRegistry()
        reg.register(_make_definition("stream-agent", backend="claude-agent-sdk"))
        manager = AgentLifecycleManager(registry=reg)
        AgentRegistry.reset()

        mock_run_streaming = AsyncMock(return_value=_make_result())
        renderer = AsyncMock()

        with patch.object(ClaudeAgentSDKBackend, "run_streaming", mock_run_streaming):
            agent_id, result = await manager.spawn_streaming(
                "stream-agent", "do work", tmp_path, renderer
            )

        assert isinstance(agent_id, str) and len(agent_id) == 12
        assert result.success is True
        mock_run_streaming.assert_called_once()

    @pytest.mark.asyncio
    async def test_spawn_streaming_passes_model_and_system_prompt(
        self, tmp_path: Path
    ) -> None:
        AgentRegistry.reset()
        reg = AgentRegistry()
        defn = AgentDefinition(
            name="stream-agent",
            description="test",
            backend="claude-agent-sdk",
            model="x-ai/grok-4.1-fast",
            system_prompt="You are helpful",
        )
        reg.register(defn)
        manager = AgentLifecycleManager(registry=reg)
        AgentRegistry.reset()

        mock_run_streaming = AsyncMock(return_value=_make_result())
        renderer = AsyncMock()

        with patch.object(ClaudeAgentSDKBackend, "run_streaming", mock_run_streaming):
            await manager.spawn_streaming(
                "stream-agent", "do it", tmp_path, renderer
            )

        _, kwargs = mock_run_streaming.call_args
        assert kwargs["model"] == "x-ai/grok-4.1-fast"
        assert kwargs["system_prompt"] == "You are helpful"

    @pytest.mark.asyncio
    async def test_spawn_streaming_non_streaming_backend_raises(
        self, tmp_path: Path
    ) -> None:
        AgentRegistry.reset()
        reg = AgentRegistry()
        reg.register(_make_definition("cli-agent", backend="claude-cli"))
        manager = AgentLifecycleManager(registry=reg)
        AgentRegistry.reset()

        renderer = AsyncMock()
        with pytest.raises(ValueError, match="does not support streaming"):
            await manager.spawn_streaming("cli-agent", "go", tmp_path, renderer)

    @pytest.mark.asyncio
    async def test_spawn_streaming_non_streaming_backend_does_not_leak_entry(
        self, tmp_path: Path
    ) -> None:
        AgentRegistry.reset()
        reg = AgentRegistry()
        reg.register(_make_definition("cli-agent", backend="claude-cli"))
        manager = AgentLifecycleManager(registry=reg)
        AgentRegistry.reset()

        renderer = AsyncMock()
        with pytest.raises(ValueError, match="does not support streaming"):
            await manager.spawn_streaming("cli-agent", "go", tmp_path, renderer)

        assert len(manager._agents) == 0
