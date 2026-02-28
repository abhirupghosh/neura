"""Tests for CLI Process Manager."""

from __future__ import annotations

import time
from unittest.mock import MagicMock

import pytest

from neura.agents.cli.process_manager import (
    ManagedProcess,
    OutputEvent,
    ProcessManager,
    SessionStatus,
)


@pytest.fixture
def process_manager():
    return ProcessManager()


class TestSessionStatus:
    def test_values(self):
        assert SessionStatus.INITIALIZING == "initializing"
        assert SessionStatus.RUNNING == "running"
        assert SessionStatus.WAITING == "waiting"
        assert SessionStatus.COMPLETED == "completed"
        assert SessionStatus.ERROR == "error"
        assert SessionStatus.STOPPED == "stopped"

    def test_is_str_enum(self):
        assert isinstance(SessionStatus.RUNNING, str)
        assert str(SessionStatus.RUNNING) == "running"

    def test_all_values_present(self):
        names = {s.name for s in SessionStatus}
        assert names == {
            "INITIALIZING",
            "RUNNING",
            "WAITING",
            "COMPLETED",
            "ERROR",
            "STOPPED",
        }


class TestOutputEvent:
    def test_creation(self):
        ts = time.time()
        event = OutputEvent(
            session_id="test-123",
            type="json",
            data={"key": "value"},
            timestamp=ts,
        )
        assert event.session_id == "test-123"
        assert event.type == "json"
        assert event.data == {"key": "value"}
        assert event.timestamp == ts

    def test_text_event(self):
        event = OutputEvent(
            session_id="s1",
            type="text",
            data="hello world",
            timestamp=0.0,
        )
        assert event.type == "text"
        assert event.data == "hello world"

    def test_error_event(self):
        event = OutputEvent(
            session_id="s1",
            type="error",
            data="something broke",
            timestamp=0.0,
        )
        assert event.type == "error"


class TestManagedProcess:
    def test_defaults(self):
        mock_proc = MagicMock()
        mp = ManagedProcess(session_id="abc", process=mock_proc)
        assert mp.session_id == "abc"
        assert mp.status == SessionStatus.INITIALIZING
        assert mp.tool == "claude"
        assert mp.events == []
        assert mp.cli_session_id is None

    def test_custom_tool(self):
        mock_proc = MagicMock()
        mp = ManagedProcess(session_id="abc", process=mock_proc, tool="codex")
        assert mp.tool == "codex"


class TestProcessManagerSpawn:
    def test_spawn_creates_managed_process(self, process_manager, mocker):
        mock_popen = mocker.patch("neura.agents.cli.process_manager.subprocess.Popen")
        mock_process = MagicMock()
        mock_process.pid = 12345
        mock_process.stdout = MagicMock()
        mock_process.stderr = MagicMock()
        mock_process.stdout.readline = MagicMock(return_value=b"")
        mock_process.stderr.readline = MagicMock(return_value=b"")
        mock_process.wait = MagicMock(return_value=0)
        mock_popen.return_value = mock_process

        mocker.patch("threading.Thread")

        managed = process_manager.spawn(
            session_id="test-123",
            args=["claude", "--verbose", "-p", "hello"],
            cwd="/tmp/test",
        )
        assert managed.session_id == "test-123"
        assert managed.status == SessionStatus.INITIALIZING
        assert managed.tool == "claude"

    def test_spawn_stores_in_processes_dict(self, process_manager, mocker):
        mock_popen = mocker.patch("neura.agents.cli.process_manager.subprocess.Popen")
        mock_process = MagicMock()
        mock_process.pid = 12345
        mock_process.stdout = MagicMock()
        mock_process.stderr = MagicMock()
        mock_process.stdout.readline = MagicMock(return_value=b"")
        mock_process.stderr.readline = MagicMock(return_value=b"")
        mock_process.wait = MagicMock(return_value=0)
        mock_popen.return_value = mock_process

        mocker.patch("threading.Thread")

        process_manager.spawn(
            session_id="test-456",
            args=["codex", "exec"],
            cwd="/tmp/test",
            tool="codex",
        )
        assert process_manager.get("test-456") is not None
        assert process_manager.get("nonexistent") is None

    def test_spawn_with_custom_env(self, process_manager, mocker):
        mock_popen = mocker.patch("neura.agents.cli.process_manager.subprocess.Popen")
        mock_process = MagicMock()
        mock_process.pid = 99
        mock_process.stdout = MagicMock()
        mock_process.stderr = MagicMock()
        mock_process.stdout.readline = MagicMock(return_value=b"")
        mock_process.stderr.readline = MagicMock(return_value=b"")
        mock_process.wait = MagicMock(return_value=0)
        mock_popen.return_value = mock_process
        mocker.patch("threading.Thread")

        process_manager.spawn(
            session_id="env-test",
            args=["claude"],
            cwd="/tmp",
            env={"MY_KEY": "my_val"},
        )
        call_kwargs = mock_popen.call_args[1]
        assert call_kwargs["env"]["MY_KEY"] == "my_val"

    def test_spawn_calls_popen_with_correct_args(self, process_manager, mocker):
        mock_popen = mocker.patch("neura.agents.cli.process_manager.subprocess.Popen")
        mock_process = MagicMock()
        mock_process.pid = 1
        mock_process.stdout = MagicMock()
        mock_process.stderr = MagicMock()
        mock_process.stdout.readline = MagicMock(return_value=b"")
        mock_process.stderr.readline = MagicMock(return_value=b"")
        mock_process.wait = MagicMock(return_value=0)
        mock_popen.return_value = mock_process
        mocker.patch("threading.Thread")

        process_manager.spawn(
            session_id="args-test",
            args=["claude", "--verbose", "-p", "test"],
            cwd="/my/dir",
        )
        call_args, call_kwargs = mock_popen.call_args
        assert call_args[0] == ["claude", "--verbose", "-p", "test"]
        assert call_kwargs["cwd"] == "/my/dir"
        assert call_kwargs["start_new_session"] is True


class TestProcessManagerKill:
    def test_kill_nonexistent_session(self, process_manager):
        # Should not raise
        process_manager.kill("nonexistent")

    def test_kill_sets_stopped_status(self, process_manager, mocker):
        mock_popen = mocker.patch("neura.agents.cli.process_manager.subprocess.Popen")
        mock_process = MagicMock()
        mock_process.pid = 12345
        mock_process.stdout = MagicMock()
        mock_process.stderr = MagicMock()
        mock_process.stdout.readline = MagicMock(return_value=b"")
        mock_process.stderr.readline = MagicMock(return_value=b"")
        mock_process.wait = MagicMock(return_value=0)
        mock_process.poll = MagicMock(return_value=None)
        mock_popen.return_value = mock_process

        mocker.patch("threading.Thread")
        mocker.patch("os.getpgid", return_value=12345)
        mocker.patch("os.killpg")
        mocker.patch("neura.agents.cli.process_manager.subprocess.run")

        process_manager.spawn(
            session_id="kill-test",
            args=["claude"],
            cwd="/tmp",
        )
        process_manager.kill("kill-test")
        managed = process_manager.get("kill-test")
        assert managed.status == SessionStatus.STOPPED

    def test_kill_already_exited_process(self, process_manager, mocker):
        mock_popen = mocker.patch("neura.agents.cli.process_manager.subprocess.Popen")
        mock_process = MagicMock()
        mock_process.pid = 999
        mock_process.stdout = MagicMock()
        mock_process.stderr = MagicMock()
        mock_process.stdout.readline = MagicMock(return_value=b"")
        mock_process.stderr.readline = MagicMock(return_value=b"")
        mock_process.wait = MagicMock(return_value=0)
        # poll returns non-None meaning process already exited
        mock_process.poll = MagicMock(return_value=0)
        mock_popen.return_value = mock_process
        mocker.patch("threading.Thread")

        process_manager.spawn(
            session_id="exited-test",
            args=["claude"],
            cwd="/tmp",
        )
        # Should not raise even though process already exited
        process_manager.kill("exited-test")
        managed = process_manager.get("exited-test")
        assert managed.status == SessionStatus.STOPPED


class TestProcessManagerSendInput:
    def test_send_input_writes_to_stdin(self, process_manager, mocker):
        mock_popen = mocker.patch("neura.agents.cli.process_manager.subprocess.Popen")
        mock_process = MagicMock()
        mock_process.pid = 12345
        mock_process.stdout = MagicMock()
        mock_process.stderr = MagicMock()
        mock_process.stdin = MagicMock()
        mock_process.stdout.readline = MagicMock(return_value=b"")
        mock_process.stderr.readline = MagicMock(return_value=b"")
        mock_process.wait = MagicMock(return_value=0)
        mock_popen.return_value = mock_process

        mocker.patch("threading.Thread")

        process_manager.spawn(
            session_id="input-test",
            args=["claude"],
            cwd="/tmp",
        )
        process_manager.send_input("input-test", "hello world")
        mock_process.stdin.write.assert_called()
        mock_process.stdin.flush.assert_called()

    def test_send_input_nonexistent_session(self, process_manager):
        # Should not raise
        process_manager.send_input("nonexistent", "hello")

    def test_send_input_broken_pipe(self, process_manager, mocker):
        mock_popen = mocker.patch("neura.agents.cli.process_manager.subprocess.Popen")
        mock_process = MagicMock()
        mock_process.pid = 1
        mock_process.stdout = MagicMock()
        mock_process.stderr = MagicMock()
        mock_process.stdin = MagicMock()
        mock_process.stdin.write = MagicMock(side_effect=BrokenPipeError)
        mock_process.stdout.readline = MagicMock(return_value=b"")
        mock_process.stderr.readline = MagicMock(return_value=b"")
        mock_process.wait = MagicMock(return_value=0)
        mock_popen.return_value = mock_process
        mocker.patch("threading.Thread")

        process_manager.spawn(
            session_id="broken-pipe",
            args=["claude"],
            cwd="/tmp",
        )
        # Should not raise, just logs a warning
        process_manager.send_input("broken-pipe", "test")


class TestProcessManagerListSessions:
    def test_list_empty(self, process_manager):
        assert process_manager.list_sessions() == []

    def test_list_after_spawn(self, process_manager, mocker):
        mock_popen = mocker.patch("neura.agents.cli.process_manager.subprocess.Popen")
        mock_process = MagicMock()
        mock_process.pid = 1
        mock_process.stdout = MagicMock()
        mock_process.stderr = MagicMock()
        mock_process.stdout.readline = MagicMock(return_value=b"")
        mock_process.stderr.readline = MagicMock(return_value=b"")
        mock_process.wait = MagicMock(return_value=0)
        mock_popen.return_value = mock_process
        mocker.patch("threading.Thread")

        process_manager.spawn(
            session_id="list-1",
            args=["claude"],
            cwd="/tmp",
        )
        process_manager.spawn(
            session_id="list-2",
            args=["codex"],
            cwd="/tmp",
            tool="codex",
        )
        sessions = process_manager.list_sessions()
        assert len(sessions) == 2
        ids = {s.session_id for s in sessions}
        assert ids == {"list-1", "list-2"}


class TestProcessManagerReadStdout:
    def test_read_stdout_json_event(self, process_manager):
        """Verify _read_stdout parses JSON lines into OutputEvents."""
        import io

        mock_proc = MagicMock()
        json_line = b'{"type": "system", "subtype": "init", "session_id": "s1"}\n'
        mock_proc.stdout = io.BytesIO(json_line)
        mock_proc.wait = MagicMock(return_value=0)

        managed = ManagedProcess(session_id="stdout-test", process=mock_proc)
        process_manager._read_stdout(managed)

        assert len(managed.events) == 1
        assert managed.events[0].type == "json"
        assert managed.events[0].data["type"] == "system"
        assert managed.status == SessionStatus.COMPLETED
        assert managed.cli_session_id == "s1"

    def test_read_stdout_text_event(self, process_manager):
        """Verify _read_stdout handles non-JSON lines."""
        import io

        mock_proc = MagicMock()
        mock_proc.stdout = io.BytesIO(b"plain text output\n")
        mock_proc.wait = MagicMock(return_value=0)

        managed = ManagedProcess(session_id="text-test", process=mock_proc)
        process_manager._read_stdout(managed)

        assert len(managed.events) == 1
        assert managed.events[0].type == "text"
        assert managed.events[0].data == "plain text output"

    def test_read_stdout_result_error(self, process_manager):
        """Verify _read_stdout marks ERROR on is_error result."""
        import io

        json_line = b'{"type": "result", "is_error": true}\n'
        mock_proc = MagicMock()
        mock_proc.stdout = io.BytesIO(json_line)
        mock_proc.wait = MagicMock(return_value=1)

        managed = ManagedProcess(session_id="err-test", process=mock_proc)
        process_manager._read_stdout(managed)

        assert managed.status == SessionStatus.ERROR

    def test_read_stdout_result_success(self, process_manager):
        """Verify _read_stdout marks COMPLETED on success result."""
        import io

        json_line = b'{"type": "result", "is_error": false}\n'
        mock_proc = MagicMock()
        mock_proc.stdout = io.BytesIO(json_line)
        mock_proc.wait = MagicMock(return_value=0)

        managed = ManagedProcess(session_id="ok-test", process=mock_proc)
        process_manager._read_stdout(managed)

        assert managed.status == SessionStatus.COMPLETED

    def test_read_stderr(self, process_manager):
        """Verify _read_stderr creates error events."""
        import io

        mock_proc = MagicMock()
        mock_proc.stderr = io.BytesIO(b"warning: something\n")

        managed = ManagedProcess(session_id="stderr-test", process=mock_proc)
        process_manager._read_stderr(managed)

        assert len(managed.events) == 1
        assert managed.events[0].type == "error"
        assert managed.events[0].data == "warning: something"
