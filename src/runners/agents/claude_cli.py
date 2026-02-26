"""Claude CLI agent backend — spawns the claude CLI as an async subprocess."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import structlog

from runners.agents.base import AgentBackend, AgentResult, AgentStatus
from runners.config import get_settings

logger = structlog.get_logger(__name__)

DEFAULT_TIMEOUT_SECONDS = 300  # 5 minutes


class ClaudeCLIAgent(AgentBackend):
    """Agent backend that shells out to the ``claude`` CLI."""

    def __init__(
        self,
        *,
        cli_path: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._cli_path = cli_path or get_settings().CLAUDE_CLI_PATH
        self._timeout = timeout
        self._process: asyncio.subprocess.Process | None = None
        self._status = AgentStatus.IDLE

    @property
    def name(self) -> str:
        return "claude-cli"

    @property
    def status(self) -> AgentStatus:
        return self._status

    async def run(self, prompt: str, working_dir: Path, **kwargs: object) -> AgentResult:
        """Spawn the claude CLI with ``--print`` and capture its output."""
        self._status = AgentStatus.RUNNING
        start = time.monotonic()

        cmd = [self._cli_path, "--print"]
        model = kwargs.get("model")
        if model:
            cmd.extend(["--model", str(model)])

        try:
            self._process = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=working_dir,
            )

            try:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    self._process.communicate(input=prompt.encode()),
                    timeout=self._timeout,
                )
            except asyncio.TimeoutError:
                self._process.kill()
                await self._process.wait()
                elapsed = time.monotonic() - start
                self._status = AgentStatus.FAILED
                return AgentResult(
                    output="",
                    exit_code=-1,
                    duration_seconds=elapsed,
                    backend=self.name,
                    error=f"Process timed out after {self._timeout}s",
                )

            elapsed = time.monotonic() - start
            exit_code = self._process.returncode or 0
            stdout = stdout_bytes.decode(errors="replace")
            stderr = stderr_bytes.decode(errors="replace")

            if exit_code == 0:
                self._status = AgentStatus.COMPLETED
                return AgentResult(
                    output=stdout,
                    exit_code=exit_code,
                    duration_seconds=elapsed,
                    backend=self.name,
                )
            else:
                self._status = AgentStatus.FAILED
                return AgentResult(
                    output=stdout,
                    exit_code=exit_code,
                    duration_seconds=elapsed,
                    backend=self.name,
                    error=stderr or f"Process exited with code {exit_code}",
                )

        except FileNotFoundError:
            elapsed = time.monotonic() - start
            self._status = AgentStatus.FAILED
            return AgentResult(
                output="",
                exit_code=-1,
                duration_seconds=elapsed,
                backend=self.name,
                error=f"CLI not found: {self._cli_path}",
            )
        finally:
            self._process = None

    async def stop(self) -> None:
        """Kill the running CLI process if active."""
        if self._process is not None:
            try:
                self._process.kill()
                await self._process.wait()
            except ProcessLookupError:
                pass
            self._process = None
        self._status = AgentStatus.STOPPED
