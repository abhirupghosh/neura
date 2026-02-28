"""Tests for CLI Process Manager."""

from __future__ import annotations

import os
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
        mp = ManagedProcess(session_id="abc", process=mock_proc, tool="claude", cwd="/tmp")
        assert mp.session_id == "abc"
        assert mp.status == SessionStatus.INITIALIZING
        assert mp.tool == "claude"
        assert mp.cwd == "/tmp"
        assert mp.agent_session_id is None

    def test_custom_tool(self):
        mock_proc = MagicMock()
        mp = ManagedProcess(session_id="abc", process=mock_proc, tool="codex", cwd="/tmp")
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
        assert managed.status == SessionStatus.RUNNING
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
        assert call_kwargs["preexec_fn"] is os.setsid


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
        mocker.patch("os.getpgid", return_value=999)
        mocker.patch("os.killpg")
        mocker.patch("neura.agents.cli.process_manager.subprocess.run")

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


class TestProcessManagerProcessesDict:
    def test_empty_processes(self, process_manager):
        assert len(process_manager._processes) == 0
        assert process_manager.get("nonexistent") is None

    def test_processes_after_spawn(self, process_manager, mocker):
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
        assert len(process_manager._processes) == 2
        ids = set(process_manager._processes.keys())
        assert ids == {"list-1", "list-2"}
        assert process_manager.get("list-1") is not None
        assert process_manager.get("list-2") is not None


class TestProcessManagerReadStdout:
    def test_read_stdout_json_event(self, process_manager):
        """Verify _read_stdout parses JSON lines and calls output_callback."""
        import io

        events: list[OutputEvent] = []
        mock_proc = MagicMock()
        json_line = b'{"type": "system", "subtype": "init", "session_id": "s1"}\n'
        mock_proc.stdout = io.BytesIO(json_line)

        managed = ManagedProcess(
            session_id="stdout-test",
            process=mock_proc,
            tool="claude",
            cwd="/tmp",
            output_callback=events.append,
        )
        process_manager._read_stdout(managed)

        assert len(events) == 1
        assert events[0].type == "json"
        assert events[0].data["type"] == "system"
        assert events[0].session_id == "stdout-test"

    def test_read_stdout_text_event(self, process_manager):
        """Verify _read_stdout handles non-JSON lines as stdout events."""
        import io

        events: list[OutputEvent] = []
        mock_proc = MagicMock()
        mock_proc.stdout = io.BytesIO(b"plain text output\n")

        managed = ManagedProcess(
            session_id="text-test",
            process=mock_proc,
            tool="claude",
            cwd="/tmp",
            output_callback=events.append,
        )
        process_manager._read_stdout(managed)

        assert len(events) == 1
        assert events[0].type == "stdout"
        assert events[0].data == "plain text output"

    def test_read_stdout_json_no_callback(self, process_manager):
        """Verify _read_stdout works without output_callback (no crash)."""
        import io

        mock_proc = MagicMock()
        json_line = b'{"type": "result", "is_error": true}\n'
        mock_proc.stdout = io.BytesIO(json_line)

        managed = ManagedProcess(
            session_id="err-test",
            process=mock_proc,
            tool="claude",
            cwd="/tmp",
        )
        # Should not raise even with no callback
        process_manager._read_stdout(managed)

    def test_read_stdout_multiple_lines(self, process_manager):
        """Verify _read_stdout processes multiple lines."""
        import io

        events: list[OutputEvent] = []
        mock_proc = MagicMock()
        lines = b'{"type": "init"}\nplain text\n{"type": "result"}\n'
        mock_proc.stdout = io.BytesIO(lines)

        managed = ManagedProcess(
            session_id="multi-test",
            process=mock_proc,
            tool="claude",
            cwd="/tmp",
            output_callback=events.append,
        )
        process_manager._read_stdout(managed)

        assert len(events) == 3
        assert events[0].type == "json"
        assert events[1].type == "stdout"
        assert events[2].type == "json"

    def test_read_stderr(self, process_manager):
        """Verify _read_stderr creates stderr events via output_callback."""
        import io

        events: list[OutputEvent] = []
        mock_proc = MagicMock()
        mock_proc.stderr = io.BytesIO(b"warning: something\n")

        managed = ManagedProcess(
            session_id="stderr-test",
            process=mock_proc,
            tool="claude",
            cwd="/tmp",
            output_callback=events.append,
        )
        process_manager._read_stderr(managed)

        assert len(events) == 1
        assert events[0].type == "stderr"
        assert events[0].data == "warning: something"
