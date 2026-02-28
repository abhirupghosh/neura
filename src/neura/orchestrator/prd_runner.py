"""PRD runner — spawns Claude Code with stream-json and tracks session state."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import structlog

from neura.agents.base import AgentStatus
from neura.config import get_settings

logger = structlog.get_logger(__name__)

GRACEFUL_SHUTDOWN_SECONDS = 0.2


@dataclass
class PRDResult:
    """Outcome of a PRD orchestration run."""

    session_id: str | None
    success: bool
    cost_usd: float
    duration_ms: int
    num_turns: int
    error: str | None
    log_path: Path


class PRDRunner:
    """Manage a Claude Code subprocess with ``--output-format stream-json``.

    Parses NDJSON from stdout, tracks session state, logs every event to a
    ``.prd-session.jsonl`` file, and supports graceful stop / resume.
    """

    def __init__(
        self,
        worktree_path: Path,
        prd_path: Path,
        *,
        cli_path: str | None = None,
        model: str | None = None,
        max_budget_usd: float | None = None,
        log_path: Path | None = None,
    ) -> None:
        self._worktree_path = worktree_path
        self._prd_path = prd_path
        self._cli_path = cli_path or get_settings().CLAUDE_CLI_PATH
        self._model = model
        self._max_budget_usd = max_budget_usd
        self._log_path = log_path or (worktree_path / ".prd-session.jsonl")

        # Runtime state
        self._process: asyncio.subprocess.Process | None = None
        self._status = AgentStatus.IDLE
        self._session_id: str | None = None
        self._cost: float = 0.0
        self._duration_ms: int = 0
        self._num_turns: int = 0
        self._is_error: bool = False
        self._error_text: str | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def run(self, prompt: str) -> PRDResult:
        """Spawn ``claude -p`` with stream-json and read stdout line-by-line."""
        return await self._execute(prompt, resume_session_id=None)

    async def resume(self, prompt: str, session_id: str) -> PRDResult:
        """Resume a previous session via ``--resume <session_id>``."""
        return await self._execute(prompt, resume_session_id=session_id)

    async def stop(self) -> None:
        """SIGTERM the process group, wait briefly, then SIGKILL."""
        if self._process is None:
            return
        try:
            pgid = os.getpgid(self._process.pid)
            os.killpg(pgid, signal.SIGTERM)
            await asyncio.sleep(GRACEFUL_SHUTDOWN_SECONDS)
            with contextlib.suppress(ProcessLookupError):
                os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self._status = AgentStatus.STOPPED

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _build_cmd(self, prompt: str, resume_session_id: str | None) -> list[str]:
        cmd = [
            self._cli_path,
            "--verbose",
            "--output-format",
            "stream-json",
            "--dangerously-skip-permissions",
        ]
        if self._model:
            cmd.extend(["--model", self._model])
        if self._max_budget_usd:
            cmd.extend(["--max-budget-usd", str(self._max_budget_usd)])
        if resume_session_id:
            cmd.extend(["--resume", resume_session_id])
        cmd.extend(["-p", prompt])
        return cmd

    async def _execute(self, prompt: str, *, resume_session_id: str | None) -> PRDResult:
        self._status = AgentStatus.RUNNING
        start = time.monotonic()
        cmd = self._build_cmd(prompt, resume_session_id)

        logger.info(
            "prd_runner.start",
            worktree=str(self._worktree_path),
            resume=resume_session_id,
        )

        try:
            # Strip CLAUDECODE env var so the CLI doesn't refuse to launch
            # inside an existing session (e.g. when invoked from a parent agent).
            env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}

            self._process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self._worktree_path,
                start_new_session=True,
                env=env,
            )

            assert self._process.stdout is not None  # noqa: S101
            async for raw_line in self._process.stdout:
                line = raw_line.decode(errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    self._on_raw(line)
                    continue

                self._log_event(msg)
                self._process_message(msg)

            await self._process.wait()
            exit_code = self._process.returncode or 0

            if exit_code == 0 and not self._is_error:
                self._status = AgentStatus.COMPLETED
            else:
                self._status = AgentStatus.FAILED
                if not self._error_text:
                    self._error_text = f"Process exited with code {exit_code}"

        except FileNotFoundError:
            self._status = AgentStatus.FAILED
            self._error_text = f"CLI not found: {self._cli_path}"

        finally:
            self._process = None

        elapsed_ms = int((time.monotonic() - start) * 1000)
        if not self._duration_ms:
            self._duration_ms = elapsed_ms

        result = PRDResult(
            session_id=self._session_id,
            success=self._status == AgentStatus.COMPLETED,
            cost_usd=self._cost,
            duration_ms=self._duration_ms,
            num_turns=self._num_turns,
            error=self._error_text,
            log_path=self._log_path,
        )
        logger.info("prd_runner.done", result=result)
        return result

    def _process_message(self, msg: dict) -> None:
        """Handle a parsed stream-json message."""
        msg_type = msg.get("type")
        subtype = msg.get("subtype")

        if msg_type == "system" and subtype == "init":
            self._session_id = msg.get("session_id")
            logger.info("prd_runner.session_init", session_id=self._session_id)

        elif msg_type == "assistant":
            for block in msg.get("message", {}).get("content", []):
                block_type = block.get("type")
                if block_type == "text":
                    self._on_text(block["text"])
                elif block_type == "tool_use":
                    self._on_tool_call(block["name"], block.get("input", {}))

        elif msg_type == "result":
            self._cost = msg.get("total_cost_usd", 0)
            self._is_error = msg.get("is_error", False)
            self._duration_ms = msg.get("duration_ms", 0)
            self._num_turns = msg.get("num_turns", 0)
            if self._is_error:
                self._error_text = msg.get("result", "Unknown error")

    def _on_text(self, text: str) -> None:
        logger.debug("prd_runner.text", text=text[:200])

    def _on_tool_call(self, name: str, input_data: dict) -> None:
        logger.info("prd_runner.tool_call", tool=name)

    def _on_raw(self, line: str) -> None:
        logger.debug("prd_runner.raw", line=line[:200])

    def _log_event(self, msg: dict) -> None:
        """Append a JSON event to the session log file."""
        try:
            with self._log_path.open("a") as f:
                json.dump(msg, f, default=str)
                f.write("\n")
        except OSError:
            logger.warning("prd_runner.log_write_failed", path=str(self._log_path))


# ----------------------------------------------------------------------
# CLI entry point: python -m neura.orchestrator.prd_runner
# ----------------------------------------------------------------------


def _parse_args(argv: list[str]) -> dict:
    """Minimal argument parser (no external deps required)."""
    if len(argv) < 2:
        print(
            "Usage: python -m neura.orchestrator.prd_runner "
            "<worktree_path> <prd_path> "
            "[--model MODEL] [--max-budget USD] [--resume SESSION_ID]",
            file=sys.stderr,
        )
        sys.exit(1)

    args: dict = {
        "worktree_path": Path(argv[0]),
        "prd_path": Path(argv[1]),
        "model": None,
        "max_budget_usd": None,
        "resume_session_id": None,
    }

    i = 2
    while i < len(argv):
        if argv[i] == "--model" and i + 1 < len(argv):
            args["model"] = argv[i + 1]
            i += 2
        elif argv[i] == "--max-budget" and i + 1 < len(argv):
            args["max_budget_usd"] = float(argv[i + 1])
            i += 2
        elif argv[i] == "--resume" and i + 1 < len(argv):
            args["resume_session_id"] = argv[i + 1]
            i += 2
        else:
            print(f"Unknown argument: {argv[i]}", file=sys.stderr)
            sys.exit(1)
    return args


def _build_orchestrator_prompt(worktree_path: Path, prd_path: Path) -> str:
    """Combine the orchestration instructions with the PRD content.

    Looks for ``.claude/commands/run-prd.md`` relative to the worktree root.
    If found, it's used as the base prompt with the PRD appended.
    If not found, falls back to the raw PRD content.
    """
    prd_content = prd_path.read_text()
    instructions_path = worktree_path / ".claude" / "commands" / "run-prd.md"
    if instructions_path.exists():
        instructions = instructions_path.read_text()
        return f"{instructions}\n\n---\n\n## PRD Content (prompted_plan.md)\n\n{prd_content}"
    # Fallback: use PRD directly (instructions file not present in worktree)
    return prd_content


async def _async_main(args: dict) -> None:
    prd_path: Path = args["prd_path"]
    worktree_path: Path = args["worktree_path"]
    prompt = _build_orchestrator_prompt(worktree_path, prd_path)

    runner = PRDRunner(
        worktree_path=args["worktree_path"],
        prd_path=prd_path,
        model=args["model"],
        max_budget_usd=args["max_budget_usd"],
    )

    # Handle Ctrl+C gracefully
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, lambda: asyncio.ensure_future(runner.stop()))

    resume_id = args["resume_session_id"]
    if resume_id:
        result = await runner.resume(prompt, session_id=resume_id)
    else:
        result = await runner.run(prompt)

    print(
        json.dumps(
            {
                "session_id": result.session_id,
                "success": result.success,
                "cost_usd": result.cost_usd,
                "duration_ms": result.duration_ms,
                "num_turns": result.num_turns,
                "error": result.error,
                "log_path": str(result.log_path),
            }
        )
    )

    sys.exit(0 if result.success else 1)


def main() -> None:
    args = _parse_args(sys.argv[1:])
    asyncio.run(_async_main(args))


if __name__ == "__main__":
    main()
