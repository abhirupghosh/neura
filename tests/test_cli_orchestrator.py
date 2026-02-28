"""Tests for the Agent Orchestrator."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from neura.agents.cli.orchestrator import AgentOrchestrator, SessionMetadata
from neura.agents.cli.process_manager import ProcessManager, SessionStatus


@pytest.fixture
def mock_worktree_manager():
    wm = AsyncMock()
    wm.create_worktree = AsyncMock(
        return_value={
            "worktree_path": "/tmp/test-wt",
            "branch": "cli/test",
            "base_commit": "abc123",
            "base_branch": "main",
        }
    )
    wm.remove_worktree = AsyncMock()
    return wm


@pytest.fixture
def mock_process_manager():
    pm = MagicMock(spec=ProcessManager)
    managed = MagicMock()
    managed.session_id = "test-123"
    managed.status = SessionStatus.INITIALIZING
    managed.process = MagicMock()
    managed.process.returncode = None
    pm.spawn = MagicMock(return_value=managed)
    pm.get = MagicMock(return_value=managed)
    pm.kill = MagicMock()
    return pm


@pytest.fixture
def orchestrator(mock_worktree_manager, mock_process_manager):
    return AgentOrchestrator(
        worktree_manager=mock_worktree_manager,
        process_manager=mock_process_manager,
    )


class TestSessionMetadata:
    def test_defaults(self):
        meta = SessionMetadata(session_id="test-1")
        assert meta.session_id == "test-1"
        assert meta.tool == "claude"
        assert meta.name == ""
        assert meta.prompt == ""
        assert meta.worktree_path == ""
        assert meta.branch == ""
        assert meta.base_commit == ""
        assert meta.base_branch == ""
        assert meta.status == SessionStatus.INITIALIZING
        assert meta.mcp_config_path is None
        assert meta.extra == {}

    def test_custom_values(self):
        meta = SessionMetadata(
            session_id="s1",
            tool="codex",
            name="my-session",
            worktree_path="/tmp/wt",
            branch="feat/test",
            status=SessionStatus.RUNNING,
        )
        assert meta.tool == "codex"
        assert meta.name == "my-session"
        assert meta.status == SessionStatus.RUNNING


class TestAgentOrchestratorInit:
    def test_creates_with_provided_pm(self, mock_worktree_manager, mock_process_manager):
        orch = AgentOrchestrator(
            worktree_manager=mock_worktree_manager,
            process_manager=mock_process_manager,
        )
        assert orch.sessions == {}
        assert orch._pm is mock_process_manager

    def test_creates_default_pm(self, mock_worktree_manager):
        orch = AgentOrchestrator(worktree_manager=mock_worktree_manager)
        assert isinstance(orch._pm, ProcessManager)


class TestCreateSession:
    @pytest.mark.asyncio
    async def test_creates_claude_session(
        self, orchestrator, mock_worktree_manager, mock_process_manager
    ):
        session_id = await orchestrator.create_session(
            prompt="Fix the bug",
            tool="claude",
            name="fix-bug",
        )
        assert session_id is not None
        assert session_id in orchestrator.sessions
        meta = orchestrator.sessions[session_id]
        assert meta.tool == "claude"
        assert meta.name == "fix-bug"
        assert meta.worktree_path == "/tmp/test-wt"
        mock_worktree_manager.create_worktree.assert_called_once()
        mock_process_manager.spawn.assert_called_once()

    @pytest.mark.asyncio
    async def test_creates_codex_session(self, orchestrator):
        session_id = await orchestrator.create_session(
            prompt="Build feature",
            tool="codex",
        )
        assert session_id in orchestrator.sessions
        meta = orchestrator.sessions[session_id]
        assert meta.tool == "codex"

    @pytest.mark.asyncio
    async def test_session_metadata_fields(self, orchestrator):
        session_id = await orchestrator.create_session(
            prompt="Test",
            name="test-session",
        )
        meta = orchestrator.sessions[session_id]
        assert meta.branch == "cli/test"
        assert meta.base_commit == "abc123"
        assert meta.base_branch == "main"
        assert meta.status == SessionStatus.INITIALIZING

    @pytest.mark.asyncio
    async def test_session_id_is_hex_string(self, orchestrator):
        session_id = await orchestrator.create_session(prompt="test")
        assert len(session_id) == 16
        int(session_id, 16)  # Should not raise for hex string

    @pytest.mark.asyncio
    async def test_default_tool_is_claude(self, orchestrator):
        session_id = await orchestrator.create_session(prompt="test")
        meta = orchestrator.sessions[session_id]
        assert meta.tool == "claude"

    @pytest.mark.asyncio
    async def test_prompt_stored_in_metadata(self, orchestrator):
        session_id = await orchestrator.create_session(prompt="my task")
        meta = orchestrator.sessions[session_id]
        assert meta.prompt == "my task"

    @pytest.mark.asyncio
    async def test_mcp_config_created(self, orchestrator):
        session_id = await orchestrator.create_session(prompt="test")
        meta = orchestrator.sessions[session_id]
        assert meta.mcp_config_path is not None

    @pytest.mark.asyncio
    async def test_worktree_path_from_dict(self, orchestrator):
        """When worktree manager returns a dict, path is extracted."""
        session_id = await orchestrator.create_session(prompt="test")
        meta = orchestrator.sessions[session_id]
        assert meta.worktree_path == "/tmp/test-wt"

    @pytest.mark.asyncio
    async def test_worktree_path_from_string(self, mock_process_manager):
        """When worktree manager returns a non-dict, str() is used."""
        wm = AsyncMock()
        wm.create_worktree = AsyncMock(return_value="/tmp/string-wt")
        wm.remove_worktree = AsyncMock()
        orch = AgentOrchestrator(
            worktree_manager=wm,
            process_manager=mock_process_manager,
        )
        session_id = await orch.create_session(prompt="test")
        meta = orch.sessions[session_id]
        assert meta.worktree_path == "/tmp/string-wt"


class TestStopSession:
    @pytest.mark.asyncio
    async def test_stop_existing_session(self, orchestrator, mock_process_manager):
        sid = await orchestrator.create_session(prompt="test")
        await orchestrator.stop_session(sid)
        mock_process_manager.kill.assert_called_with(sid)

    @pytest.mark.asyncio
    async def test_stop_updates_metadata_status(self, orchestrator):
        sid = await orchestrator.create_session(prompt="test")
        await orchestrator.stop_session(sid)
        meta = orchestrator.sessions[sid]
        assert meta.status == SessionStatus.STOPPED

    @pytest.mark.asyncio
    async def test_stop_nonexistent_session(self, orchestrator):
        # Should not raise
        await orchestrator.stop_session("nonexistent")


class TestDestroySession:
    @pytest.mark.asyncio
    async def test_destroy_removes_session(
        self, orchestrator, mock_process_manager, mock_worktree_manager
    ):
        sid = await orchestrator.create_session(prompt="test")
        await orchestrator.destroy_session(sid)
        assert sid not in orchestrator.sessions
        mock_process_manager.kill.assert_called_with(sid)
        mock_worktree_manager.remove_worktree.assert_called_once()

    @pytest.mark.asyncio
    async def test_destroy_nonexistent_session(self, orchestrator):
        # Should not raise
        await orchestrator.destroy_session("nonexistent")

    @pytest.mark.asyncio
    async def test_destroy_handles_worktree_removal_failure(
        self, orchestrator, mock_worktree_manager
    ):
        mock_worktree_manager.remove_worktree = AsyncMock(
            side_effect=RuntimeError("removal failed")
        )
        sid = await orchestrator.create_session(prompt="test")
        # Should not raise, just logs warning
        await orchestrator.destroy_session(sid)
        assert sid not in orchestrator.sessions


class TestGetSession:
    @pytest.mark.asyncio
    async def test_get_existing(self, orchestrator):
        sid = await orchestrator.create_session(prompt="test")
        meta = orchestrator.get_session(sid)
        assert meta is not None
        assert meta.session_id == sid

    def test_get_nonexistent(self, orchestrator):
        assert orchestrator.get_session("nope") is None


class TestGetProcess:
    @pytest.mark.asyncio
    async def test_get_process_delegates(self, orchestrator, mock_process_manager):
        sid = await orchestrator.create_session(prompt="test")
        result = orchestrator.get_process(sid)
        mock_process_manager.get.assert_called_with(sid)
        assert result is not None


class TestListSessions:
    def test_list_empty(self, orchestrator):
        assert orchestrator.list_sessions() == []

    @pytest.mark.asyncio
    async def test_list_after_create(self, orchestrator):
        await orchestrator.create_session(prompt="task1", name="s1")
        await orchestrator.create_session(prompt="task2", name="s2")
        sessions = orchestrator.list_sessions()
        assert len(sessions) == 2
        names = {s.name for s in sessions}
        assert names == {"s1", "s2"}
