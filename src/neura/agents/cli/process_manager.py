"""Process manager — spawn, track, and kill CLI subprocesses."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


class SessionStatus(StrEnum):
    """Status of a CLI agent session."""

    INITIALIZING = "initializing"
    RUNNING = "running"
    WAITING = "waiting"
    COMPLETED = "completed"
    ERROR = "error"
    STOPPED = "stopped"


@dataclass
class OutputEvent:
    """A single output event from a CLI process."""

    session_id: str
    type: str  # "json", "text", "error"
    data: Any
    timestamp: float


@dataclass
class ManagedProcess:
    """Bookkeeping for a spawned CLI process."""

    session_id: str
    process: subprocess.Popen[bytes]
    status: SessionStatus = SessionStatus.INITIALIZING
    tool: str = "claude"
    events: list[OutputEvent] = field(default_factory=list)
    started_at: float = field(default_factory=time.time)
    cli_session_id: str | None = None


class ProcessManager:
    """Manages spawning and lifecycle of CLI subprocesses."""

    def __init__(self) -> None:
        self._processes: dict[str, ManagedProcess] = {}
        self._lock = threading.Lock()

    def spawn(
        self,
        session_id: str,
        args: list[str],
        cwd: str,
        env: dict[str, str] | None = None,
        tool: str = "claude",
    ) -> ManagedProcess:
        """Spawn a new CLI subprocess.

        Args:
            session_id: Unique identifier for this session.
            args: Command-line arguments (e.g. ["claude", "--verbose", ...]).
            cwd: Working directory for the subprocess.
            env: Optional environment variable overrides.
            tool: CLI tool name ("claude" or "codex").

        Returns:
            ManagedProcess tracking the spawned process.
        """
        spawn_env = {**os.environ, **(env or {})}

        process = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=spawn_env,
            start_new_session=True,
        )

        managed = ManagedProcess(
            session_id=session_id,
            process=process,
            tool=tool,
        )

        with self._lock:
            self._processes[session_id] = managed

        # Start output reader threads
        stdout_thread = threading.Thread(
            target=self._read_stdout,
            args=(managed,),
            daemon=True,
        )
        stderr_thread = threading.Thread(
            target=self._read_stderr,
            args=(managed,),
            daemon=True,
        )
        stdout_thread.start()
        stderr_thread.start()

        logger.info(
            "process.spawned",
            session_id=session_id,
            pid=process.pid,
            tool=tool,
        )
        return managed

    def get(self, session_id: str) -> ManagedProcess | None:
        """Return the ManagedProcess for *session_id*, or None."""
        with self._lock:
            return self._processes.get(session_id)

    def kill(self, session_id: str) -> None:
        """Kill the process for *session_id*."""
        managed = self.get(session_id)
        if managed is None:
            return

        if managed.process.poll() is None:
            try:
                pgid = os.getpgid(managed.process.pid)
                os.killpg(pgid, 9)
            except (OSError, ProcessLookupError):
                with contextlib.suppress(OSError):
                    managed.process.kill()

            # Also try subprocess.run to clean up
            with contextlib.suppress(subprocess.TimeoutExpired, FileNotFoundError):
                subprocess.run(
                    ["kill", "-9", str(managed.process.pid)],
                    capture_output=True,
                    timeout=5,
                )

        managed.status = SessionStatus.STOPPED
        logger.info("process.killed", session_id=session_id)

    def send_input(self, session_id: str, text: str) -> None:
        """Write text to the stdin of the process for *session_id*."""
        managed = self.get(session_id)
        if managed is None:
            return

        if managed.process.stdin is not None:
            try:
                managed.process.stdin.write(text.encode() + b"\n")
                managed.process.stdin.flush()
            except (BrokenPipeError, OSError):
                logger.warning("process.stdin_write_failed", session_id=session_id)

    def list_sessions(self) -> list[ManagedProcess]:
        """Return all managed processes."""
        with self._lock:
            return list(self._processes.values())

    def _read_stdout(self, managed: ManagedProcess) -> None:
        """Background reader for process stdout."""
        try:
            for line in iter(managed.process.stdout.readline, b""):
                line_str = line.decode(errors="replace").strip()
                if not line_str:
                    continue

                try:
                    data = json.loads(line_str)
                    event = OutputEvent(
                        session_id=managed.session_id,
                        type="json",
                        data=data,
                        timestamp=time.time(),
                    )
                except json.JSONDecodeError:
                    event = OutputEvent(
                        session_id=managed.session_id,
                        type="text",
                        data=line_str,
                        timestamp=time.time(),
                    )

                managed.events.append(event)

                # Update status based on event type
                if isinstance(event.data, dict):
                    msg_type = event.data.get("type", "")
                    if msg_type == "system" and event.data.get("subtype") == "init":
                        managed.status = SessionStatus.RUNNING
                        managed.cli_session_id = event.data.get("session_id")
                    elif msg_type == "result":
                        if event.data.get("is_error"):
                            managed.status = SessionStatus.ERROR
                        else:
                            managed.status = SessionStatus.COMPLETED
        except (ValueError, OSError):
            pass
        finally:
            # Process ended — update status if still running
            rc = managed.process.wait()
            if managed.status in (SessionStatus.INITIALIZING, SessionStatus.RUNNING):
                managed.status = SessionStatus.COMPLETED if rc == 0 else SessionStatus.ERROR

    def _read_stderr(self, managed: ManagedProcess) -> None:
        """Background reader for process stderr."""
        try:
            for line in iter(managed.process.stderr.readline, b""):
                line_str = line.decode(errors="replace").strip()
                if not line_str:
                    continue
                event = OutputEvent(
                    session_id=managed.session_id,
                    type="error",
                    data=line_str,
                    timestamp=time.time(),
                )
                managed.events.append(event)
        except (ValueError, OSError):
            pass
