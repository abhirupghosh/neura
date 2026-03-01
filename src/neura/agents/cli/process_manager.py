"""CLI process manager — spawn, monitor, and kill CLI subprocesses."""

from __future__ import annotations

import contextlib
import enum
import json
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


class SessionStatus(enum.StrEnum):
    """Lifecycle status of a managed CLI session."""

    INITIALIZING = "initializing"
    RUNNING = "running"
    WAITING = "waiting"
    COMPLETED = "completed"
    ERROR = "error"
    STOPPED = "stopped"


@dataclass
class OutputEvent:
    """Single output event emitted by a managed process."""

    session_id: str
    type: str  # "json" | "stdout" | "stderr" | "exit"
    data: Any  # parsed JSON dict, raw string, or exit code
    timestamp: float  # time.time()


@dataclass
class ManagedProcess:
    """A tracked CLI subprocess with metadata and callbacks."""

    session_id: str
    process: subprocess.Popen
    tool: str  # "claude" | "codex"
    cwd: str
    status: SessionStatus = SessionStatus.INITIALIZING
    agent_session_id: str | None = None
    started_at: float = 0.0
    output_callback: Callable[[OutputEvent], None] | None = None
    status_callback: Callable[[str, SessionStatus], None] | None = None
    _stdout_buffer: str = field(default="", repr=False)


class ProcessManager:
    """Manage CLI subprocesses with process-group isolation."""

    def __init__(self) -> None:
        self._processes: dict[str, ManagedProcess] = {}

    def spawn(
        self,
        session_id: str,
        args: list[str],
        cwd: str,
        env: dict[str, str] | None = None,
        tool: str = "claude",
        output_callback: Callable[[OutputEvent], None] | None = None,
        status_callback: Callable[[str, SessionStatus], None] | None = None,
    ) -> ManagedProcess:
        """Spawn a CLI process with process group isolation."""
        logger.info(
            "process_manager.spawn",
            session_id=session_id,
            tool=tool,
            args=args[:3],
            cwd=cwd,
        )

        # Build a clean environment: start from the caller-provided env or
        # inherit os.environ, then strip CLAUDECODE so nested Claude Code
        # sessions don't detect a parent and refuse to start.
        spawn_env = dict(env if env is not None else os.environ)
        spawn_env.pop("CLAUDECODE", None)

        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            cwd=cwd,
            env=spawn_env,
            preexec_fn=os.setsid,
        )

        managed = ManagedProcess(
            session_id=session_id,
            process=proc,
            tool=tool,
            cwd=cwd,
            status=SessionStatus.RUNNING,
            started_at=time.time(),
            output_callback=output_callback,
            status_callback=status_callback,
        )
        self._processes[session_id] = managed

        if status_callback:
            status_callback(session_id, SessionStatus.RUNNING)

        # Start daemon reader threads
        stdout_thread = threading.Thread(
            target=self._read_stdout,
            args=(managed,),
            daemon=True,
            name=f"stdout-{session_id}",
        )
        stderr_thread = threading.Thread(
            target=self._read_stderr,
            args=(managed,),
            daemon=True,
            name=f"stderr-{session_id}",
        )
        exit_thread = threading.Thread(
            target=self._handle_exit,
            args=(managed,),
            daemon=True,
            name=f"exit-{session_id}",
        )

        stdout_thread.start()
        stderr_thread.start()
        exit_thread.start()

        return managed

    def kill(self, session_id: str) -> None:
        """5-step kill: SIGTERM -> 200ms -> SIGKILL -> descendants -> pkill."""
        managed = self._processes.get(session_id)
        if not managed:
            return

        proc = managed.process
        try:
            pgid = os.getpgid(proc.pid)
        except ProcessLookupError:
            managed.status = SessionStatus.STOPPED
            return

        # Step 1: SIGTERM to process group
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pgid, signal.SIGTERM)

        # Step 2: Wait 200ms
        time.sleep(0.2)

        # Step 3: SIGKILL if still alive
        if proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(pgid, signal.SIGKILL)

        # Step 4: Kill any orphan descendants
        try:
            result = subprocess.run(
                ["ps", "-o", "pid=", "--ppid", str(proc.pid)],
                capture_output=True,
                text=True,
                timeout=2,
            )
            for pid_str in result.stdout.strip().split():
                with contextlib.suppress(ProcessLookupError, ValueError):
                    os.kill(int(pid_str), signal.SIGKILL)
        except Exception:
            pass

        # Step 5: pkill fallback by session name
        subprocess.run(
            ["pkill", "-9", "-f", session_id],
            capture_output=True,
        )

        managed.status = SessionStatus.STOPPED
        if managed.status_callback:
            managed.status_callback(managed.session_id, managed.status)

    def send_input(self, session_id: str, text: str) -> None:
        """Write to stdin for WAITING sessions."""
        managed = self._processes.get(session_id)
        if not managed:
            logger.warning(
                "process_manager.send_input.not_found",
                session_id=session_id,
            )
            return

        if managed.process.stdin is None:
            logger.warning(
                "process_manager.send_input.no_stdin",
                session_id=session_id,
            )
            return

        try:
            managed.process.stdin.write(text.encode("utf-8"))
            managed.process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            logger.error(
                "process_manager.send_input.error",
                session_id=session_id,
                error=str(exc),
            )

    def get(self, session_id: str) -> ManagedProcess | None:
        """Return ManagedProcess or None."""
        return self._processes.get(session_id)

    def _handle_claude_status(self, managed: ManagedProcess, msg: dict) -> None:
        """Status transitions from Claude stream-json events."""
        from neura.agents.cli.claude_cli import (
            ClaudeAssistantMessage,
            ClaudeInitMessage,
            ClaudeResultMessage,
            parse_claude_message,
        )

        parsed = parse_claude_message(msg)
        old_status = managed.status

        if isinstance(parsed, ClaudeInitMessage):
            managed.agent_session_id = parsed.session_id
            managed.status = SessionStatus.RUNNING

        elif isinstance(parsed, ClaudeAssistantMessage):
            if managed.status != SessionStatus.RUNNING:
                managed.status = SessionStatus.RUNNING

        elif msg.get("type") == "user":
            # Prompt/input message = agent is waiting
            managed.status = SessionStatus.WAITING

        elif isinstance(parsed, ClaudeResultMessage):
            managed.status = SessionStatus.ERROR if parsed.is_error else SessionStatus.COMPLETED

        # Only fire callback on actual status change
        if managed.status != old_status and managed.status_callback:
            managed.status_callback(managed.session_id, managed.status)

    def _handle_codex_status(self, managed: ManagedProcess, msg: dict) -> None:
        """Status transitions from Codex JSON events."""
        inner = msg.get("msg", msg)  # Unwrap msg-wrapper protocol
        old_status = managed.status

        # Capture session_id from multiple possible paths
        for path in ("session_id", "sessionId"):
            sid = inner.get(path) or inner.get("payload", {}).get(path)
            if sid and isinstance(sid, str) and len(sid) > 8:
                managed.agent_session_id = sid
                break

        msg_type = inner.get("type", "")
        if msg_type == "task_started":
            managed.status = SessionStatus.RUNNING
        elif msg_type == "task_complete":
            managed.status = SessionStatus.COMPLETED
        elif msg_type in ("error", "stream_error"):
            managed.status = SessionStatus.ERROR

        if managed.status != old_status and managed.status_callback:
            managed.status_callback(managed.session_id, managed.status)

    def _read_stdout(self, managed: ManagedProcess) -> None:
        """Line-buffered JSON parser running in a daemon thread."""
        assert managed.process.stdout is not None  # noqa: S101
        while True:
            line = managed.process.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                data = json.loads(text)
                # Drive fine-grained status transitions from JSON events.
                if managed.tool == "claude":
                    self._handle_claude_status(managed, data)
                elif managed.tool == "codex":
                    self._handle_codex_status(managed, data)
                event = OutputEvent(
                    session_id=managed.session_id,
                    type="json",
                    data=data,
                    timestamp=time.time(),
                )
                if managed.output_callback:
                    managed.output_callback(event)
            except json.JSONDecodeError:
                event = OutputEvent(
                    session_id=managed.session_id,
                    type="stdout",
                    data=text,
                    timestamp=time.time(),
                )
                if managed.output_callback:
                    managed.output_callback(event)

    def _read_stderr(self, managed: ManagedProcess) -> None:
        """Daemon thread that reads stderr and emits OutputEvent(type='stderr')."""
        assert managed.process.stderr is not None  # noqa: S101
        while True:
            line = managed.process.stderr.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            event = OutputEvent(
                session_id=managed.session_id,
                type="stderr",
                data=text,
                timestamp=time.time(),
            )
            if managed.output_callback:
                managed.output_callback(event)

    def _handle_exit(self, managed: ManagedProcess) -> None:
        """Wait for process exit, map exit code to status, emit exit event."""
        exit_code = managed.process.wait()

        if exit_code == 0:
            managed.status = SessionStatus.COMPLETED
        elif managed.status != SessionStatus.STOPPED:
            managed.status = SessionStatus.ERROR

        logger.info(
            "process_manager.exit",
            session_id=managed.session_id,
            exit_code=exit_code,
            status=managed.status,
        )

        if managed.output_callback:
            event = OutputEvent(
                session_id=managed.session_id,
                type="exit",
                data=exit_code,
                timestamp=time.time(),
            )
            managed.output_callback(event)

        if managed.status_callback:
            managed.status_callback(managed.session_id, managed.status)
