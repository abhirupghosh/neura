"""Tests for the Agent Orchestrator."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from neura.agents.cli.orchestrator import AgentOrchestrator, SessionMetadata
from neura.agents.cli.process_manager import OutputEvent, ProcessManager, SessionStatus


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
        meta = SessionMetadata(
            session_id="test-1",
            tool="claude",
            name="",
            status=SessionStatus.INITIALIZING,
            worktree_path="",
            branch="",
            base_commit="",
            base_branch="",
        )
        assert meta.session_id == "test-1"
        assert meta.tool == "claude"
        assert meta.name == ""
        assert meta.worktree_path == ""
        assert meta.branch == ""
        assert meta.base_commit == ""
        assert meta.base_branch == ""
        assert meta.status == SessionStatus.INITIALIZING
        assert meta.mcp_config_path is None
        assert meta.agent_session_id is None
        assert meta.exit_code is None
        assert meta.total_cost_usd is None
        assert meta.duration_ms is None

    def test_custom_values(self):
        meta = SessionMetadata(
            session_id="s1",
            tool="codex",
            name="my-session",
            worktree_path="/tmp/wt",
            branch="feat/test",
            base_commit="def456",
            base_branch="main",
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

    def test_process_manager_is_required(self, mock_worktree_manager):
        """AgentOrchestrator requires an explicit process_manager argument."""
        with pytest.raises(TypeError):
            AgentOrchestrator(worktree_manager=mock_worktree_manager)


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
        assert len(session_id) == 12
        int(session_id, 16)  # Should not raise for hex string

    @pytest.mark.asyncio
    async def test_default_tool_is_claude(self, orchestrator):
        session_id = await orchestrator.create_session(prompt="test")
        meta = orchestrator.sessions[session_id]
        assert meta.tool == "claude"

    @pytest.mark.asyncio
    async def test_mcp_config_path_defaults_to_none(self, orchestrator):
        """create_session does not set mcp_config_path; it stays None."""
        session_id = await orchestrator.create_session(prompt="test")
        meta = orchestrator.sessions[session_id]
        assert meta.mcp_config_path is None

    @pytest.mark.asyncio
    async def test_worktree_path_from_dict(self, orchestrator):
        """When worktree manager returns a dict, path is extracted."""
        session_id = await orchestrator.create_session(prompt="test")
        meta = orchestrator.sessions[session_id]
        assert meta.worktree_path == "/tmp/test-wt"

    @pytest.mark.asyncio
    async def test_name_defaults_to_session_id(self, orchestrator):
        """When no name is provided, session_id is used as the name."""
        session_id = await orchestrator.create_session(prompt="test")
        meta = orchestrator.sessions[session_id]
        assert meta.name == session_id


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
    async def test_destroy_propagates_worktree_removal_failure(
        self, orchestrator, mock_worktree_manager
    ):
        """If remove_worktree raises, the error propagates."""
        mock_worktree_manager.remove_worktree = AsyncMock(
            side_effect=RuntimeError("removal failed")
        )
        sid = await orchestrator.create_session(prompt="test")
        with pytest.raises(RuntimeError, match="removal failed"):
            await orchestrator.destroy_session(sid)


class TestSessionAccess:
    """Tests for accessing sessions via the sessions dict."""

    @pytest.mark.asyncio
    async def test_get_existing_session(self, orchestrator):
        sid = await orchestrator.create_session(prompt="test")
        meta = orchestrator.sessions.get(sid)
        assert meta is not None
        assert meta.session_id == sid

    def test_get_nonexistent_session(self, orchestrator):
        assert orchestrator.sessions.get("nope") is None

    @pytest.mark.asyncio
    async def test_get_process_via_pm(self, orchestrator, mock_process_manager):
        sid = await orchestrator.create_session(prompt="test")
        result = orchestrator._pm.get(sid)
        mock_process_manager.get.assert_called_with(sid)
        assert result is not None


class TestSessionListing:
    def test_empty_sessions(self, orchestrator):
        assert list(orchestrator.sessions.values()) == []

    @pytest.mark.asyncio
    async def test_sessions_after_create(self, orchestrator):
        await orchestrator.create_session(prompt="task1", name="s1")
        await orchestrator.create_session(prompt="task2", name="s2")
        sessions = list(orchestrator.sessions.values())
        assert len(sessions) == 2
        names = {s.name for s in sessions}
        assert names == {"s1", "s2"}


class TestMakeCallbacks:
    """Tests for the _make_callbacks helper."""

    def test_output_cb_captures_claude_session_id(self, orchestrator):
        meta = SessionMetadata(
            session_id="s1",
            tool="claude",
            name="t",
            status=SessionStatus.RUNNING,
            worktree_path="/tmp",
            branch="b",
            base_commit="c",
            base_branch="main",
        )
        output_cb, _ = orchestrator._make_callbacks(meta)
        event = OutputEvent(
            session_id="s1",
            type="json",
            timestamp=0,
            data={"type": "system", "subtype": "init", "session_id": "claude-abc"},
        )
        output_cb(event)
        assert meta.agent_session_id == "claude-abc"

    def test_output_cb_captures_codex_session_id(self, orchestrator):
        meta = SessionMetadata(
            session_id="s1",
            tool="codex",
            name="t",
            status=SessionStatus.RUNNING,
            worktree_path="/tmp",
            branch="b",
            base_commit="c",
            base_branch="main",
        )
        output_cb, _ = orchestrator._make_callbacks(meta)
        event = OutputEvent(
            session_id="s1",
            type="json",
            timestamp=0,
            data={"type": "task_started", "msg": {"session_id": "codex-xyz"}},
        )
        output_cb(event)
        assert meta.agent_session_id == "codex-xyz"

    def test_output_cb_captures_cost_and_duration(self, orchestrator):
        meta = SessionMetadata(
            session_id="s1",
            tool="claude",
            name="t",
            status=SessionStatus.RUNNING,
            worktree_path="/tmp",
            branch="b",
            base_commit="c",
            base_branch="main",
        )
        output_cb, _ = orchestrator._make_callbacks(meta)
        event = OutputEvent(
            session_id="s1",
            type="json",
            timestamp=0,
            data={"type": "result", "cost_usd": 0.05, "duration_ms": 12345},
        )
        output_cb(event)
        assert meta.total_cost_usd == 0.05
        assert meta.duration_ms == 12345

    def test_output_cb_forwards_to_caller(self, orchestrator):
        meta = SessionMetadata(
            session_id="s1",
            tool="claude",
            name="t",
            status=SessionStatus.RUNNING,
            worktree_path="/tmp",
            branch="b",
            base_commit="c",
            base_branch="main",
        )
        received = []
        output_cb, _ = orchestrator._make_callbacks(meta, output_callback=received.append)
        event = OutputEvent(session_id="s1", type="stdout", timestamp=0, data="hello")
        output_cb(event)
        assert received == [event]

    def test_status_cb_updates_meta(self, orchestrator):
        meta = SessionMetadata(
            session_id="s1",
            tool="claude",
            name="t",
            status=SessionStatus.RUNNING,
            worktree_path="/tmp",
            branch="b",
            base_commit="c",
            base_branch="main",
        )
        _, status_cb = orchestrator._make_callbacks(meta)
        status_cb("s1", SessionStatus.COMPLETED)
        assert meta.status == SessionStatus.COMPLETED

    def test_status_cb_sets_exit_code_on_terminal(
        self,
        orchestrator,
        mock_process_manager,
    ):
        meta = SessionMetadata(
            session_id="s1",
            tool="claude",
            name="t",
            status=SessionStatus.RUNNING,
            worktree_path="/tmp",
            branch="b",
            base_commit="c",
            base_branch="main",
        )
        managed = mock_process_manager.get.return_value
        managed.process.returncode = 0
        _, status_cb = orchestrator._make_callbacks(meta)
        status_cb("s1", SessionStatus.COMPLETED)
        assert meta.exit_code == 0

    def test_status_cb_forwards_to_caller(self, orchestrator):
        meta = SessionMetadata(
            session_id="s1",
            tool="claude",
            name="t",
            status=SessionStatus.RUNNING,
            worktree_path="/tmp",
            branch="b",
            base_commit="c",
            base_branch="main",
        )
        received = []
        _, status_cb = orchestrator._make_callbacks(
            meta,
            status_callback=lambda sid, st: received.append((sid, st)),
        )
        status_cb("s1", SessionStatus.ERROR)
        assert received == [("s1", SessionStatus.ERROR)]


class TestResumeSession:
    @pytest.mark.asyncio
    async def test_resume_unknown_session_raises(self, orchestrator):
        with pytest.raises(ValueError, match="not found"):
            await orchestrator.resume_session("nope", "do more")

    @pytest.mark.asyncio
    async def test_resume_claude_requires_agent_session_id(self, orchestrator):
        sid = await orchestrator.create_session(prompt="test", tool="claude")
        # agent_session_id is None by default
        with pytest.raises(ValueError, match="agent_session_id"):
            await orchestrator.resume_session(sid, "continue")

    @pytest.mark.asyncio
    async def test_resume_passes_callbacks_to_spawn(
        self,
        orchestrator,
        mock_process_manager,
    ):
        sid = await orchestrator.create_session(prompt="test", tool="claude")
        meta = orchestrator.sessions[sid]
        meta.agent_session_id = "claude-abc"
        mock_process_manager.spawn.reset_mock()

        await orchestrator.resume_session(sid, "continue")

        call_kwargs = mock_process_manager.spawn.call_args.kwargs
        assert call_kwargs["output_callback"] is not None
        assert call_kwargs["status_callback"] is not None

    @pytest.mark.asyncio
    async def test_resume_callbacks_update_meta(
        self,
        orchestrator,
        mock_process_manager,
    ):
        sid = await orchestrator.create_session(prompt="test", tool="claude")
        meta = orchestrator.sessions[sid]
        meta.agent_session_id = "claude-abc"
        mock_process_manager.spawn.reset_mock()

        await orchestrator.resume_session(sid, "continue")

        # Extract the callbacks that were passed to spawn
        call_kwargs = mock_process_manager.spawn.call_args.kwargs
        output_cb = call_kwargs["output_callback"]
        status_cb = call_kwargs["status_callback"]

        # Simulate a result event — should update meta
        result_event = OutputEvent(
            session_id=sid,
            type="json",
            timestamp=0,
            data={"type": "result", "cost_usd": 0.12, "duration_ms": 9999},
        )
        output_cb(result_event)
        assert meta.total_cost_usd == 0.12
        assert meta.duration_ms == 9999

        # Simulate status change — should update meta
        status_cb(sid, SessionStatus.COMPLETED)
        assert meta.status == SessionStatus.COMPLETED

    @pytest.mark.asyncio
    async def test_resume_resets_status_to_initializing(
        self,
        orchestrator,
        mock_process_manager,
    ):
        sid = await orchestrator.create_session(prompt="test", tool="claude")
        meta = orchestrator.sessions[sid]
        meta.agent_session_id = "claude-abc"
        meta.status = SessionStatus.STOPPED

        await orchestrator.resume_session(sid, "continue")
        assert meta.status == SessionStatus.INITIALIZING

    @pytest.mark.asyncio
    async def test_resume_forwards_caller_callbacks(
        self,
        orchestrator,
        mock_process_manager,
    ):
        sid = await orchestrator.create_session(prompt="test", tool="claude")
        meta = orchestrator.sessions[sid]
        meta.agent_session_id = "claude-abc"
        mock_process_manager.spawn.reset_mock()

        output_events: list[OutputEvent] = []
        status_changes: list[tuple[str, SessionStatus]] = []

        await orchestrator.resume_session(
            sid,
            "continue",
            output_callback=output_events.append,
            status_callback=lambda s, st: status_changes.append((s, st)),
        )

        call_kwargs = mock_process_manager.spawn.call_args.kwargs
        # Fire the callbacks
        event = OutputEvent(session_id=sid, type="stdout", timestamp=0, data="hi")
        call_kwargs["output_callback"](event)
        call_kwargs["status_callback"](sid, SessionStatus.RUNNING)

        assert output_events == [event]
        assert status_changes == [(sid, SessionStatus.RUNNING)]
