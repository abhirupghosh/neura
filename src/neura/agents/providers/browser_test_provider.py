"""Browser test provider — drives headless browser sessions via agent-browser CLI."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog

from neura.agents.providers.base import (
    CodingAgentProvider,
    CodingTask,
    SessionHandle,
    SessionStatus,
)
from neura.errors import BrowserTestError

logger = structlog.get_logger(__name__)

# ---------------------------------------------------------------------------
# Command alias map for user-written test instructions.
#
# Users write instructions in natural language (e.g. "Navigate to https://..."),
# but agent-browser uses terse CLI command names (e.g. "open").  This map
# translates common synonyms so instructions don't need to match the exact CLI
# vocabulary.  Keys MUST be lowercase — incoming commands are lowercased before
# lookup (see _normalize_command).
# ---------------------------------------------------------------------------
_COMMAND_ALIASES: dict[str, str] = {
    "navigate": "open",
    "goto": "open",
    "go": "open",
    "visit": "open",
    "browse": "open",
    "enter": "fill",
    "input": "fill",
    "tap": "click",
    "submit": "press",
    "pause": "wait",
    "sleep": "wait",
    "capture": "screenshot",
    "snap": "screenshot",
    "refresh": "reload",
    "evaluate": "eval",
    "run": "eval",
}


def _normalize_command(raw: str) -> str:
    """Normalize a user-supplied command name to an agent-browser CLI command.

    Two-step normalization:
    1. Lowercase — agent-browser commands are all lowercase, so "Navigate" → "navigate".
    2. Alias lookup — common synonyms mapped to canonical names, e.g. "navigate" → "open".
    """
    lowered = raw.lower()
    return _COMMAND_ALIASES.get(lowered, lowered)


class BrowserTestProvider(CodingAgentProvider):
    """Coding agent provider that executes browser tests via ``agent-browser`` CLI.

    Each test run follows this lifecycle:
    1. Open a browser session targeting the URL
    2. Start video recording
    3. Optionally authenticate with provided credentials
    4. Execute natural-language instructions step by step
    5. Evaluate assertions against page content
    6. Stop recording, capture final screenshot
    7. Close the session and return results
    """

    def __init__(
        self,
        browser_path: str = "agent-browser",
        artifacts_dir: str = "/tmp/neura-work/browser-artifacts",
    ) -> None:
        self._browser_path = browser_path
        self._artifacts_dir = Path(artifacts_dir)
        self._sessions: dict[str, dict[str, Any]] = {}

    @property
    def name(self) -> str:
        return "browser-test"

    async def _run_cmd(
        self,
        session_name: str,
        *args: str,
        timeout: float = 30.0,
    ) -> str:
        """Execute an agent-browser CLI command and return stdout."""
        cmd = [self._browser_path, "--session", session_name, *args]
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError as exc:
            if proc is not None:
                proc.kill()
                await proc.wait()
            raise BrowserTestError(f"Command timed out after {timeout}s: {' '.join(cmd)}") from exc
        except FileNotFoundError as exc:
            raise BrowserTestError(
                f"agent-browser binary not found at {self._browser_path}"
            ) from exc

        if proc.returncode != 0:
            err = stderr.decode().strip() if stderr else "unknown error"
            raise BrowserTestError(f"agent-browser failed (rc={proc.returncode}): {err}")

        return stdout.decode().strip() if stdout else ""

    async def start_session(
        self,
        task: CodingTask,
        working_dir: str,
        system_prompt: str = "",
        tools: list[dict[str, Any]] | None = None,
    ) -> SessionHandle:
        """Start a browser test session.

        The task description should be a JSON string with keys:
        - target_url: URL to open
        - instructions: Natural language steps
        - assertions: List of assertion strings (optional)
        - credentials: {username, password} dict (optional, pre-decrypted)
        - timeout_seconds: Overall timeout (optional)
        - viewport_width, viewport_height: Viewport dimensions (optional)
        """
        session_id = task.task_id or uuid.uuid4().hex
        session_name = f"neura-bt-{session_id}"
        run_dir = self._artifacts_dir / session_id
        run_dir.mkdir(parents=True, exist_ok=True)

        try:
            config = json.loads(task.description) if task.description else {}
        except json.JSONDecodeError:
            config = {"instructions": task.description}

        target_url = config.get("target_url", "about:blank")
        instructions = config.get("instructions", "")
        assertions = config.get("assertions", [])
        credentials = config.get("credentials")
        total_timeout = config.get("timeout_seconds", 120)
        viewport_w = config.get("viewport_width", 1280)
        viewport_h = config.get("viewport_height", 720)

        # Use a shared deadline so total execution never exceeds timeout_seconds.
        deadline = time.monotonic() + total_timeout

        def _remaining() -> float:
            return max(deadline - time.monotonic(), 1.0)

        video_path = str(run_dir / "recording.webm")
        screenshots: list[str] = []
        report: dict[str, Any] = {
            "target_url": target_url,
            "started_at": datetime.now(UTC).isoformat(),
            "steps": [],
            "assertions": [],
        }

        self._sessions[session_id] = {
            "session_name": session_name,
            "status": SessionStatus.RUNNING,
            "run_dir": str(run_dir),
            "video_path": video_path,
        }

        try:
            # 1. Open browser
            await self._run_cmd(
                session_name,
                "open",
                target_url,
                f"--viewport={viewport_w}x{viewport_h}",
                timeout=_remaining(),
            )

            # 2. Start recording
            await self._run_cmd(session_name, "record", "start", video_path, timeout=_remaining())

            # 3. Authenticate if credentials provided
            if credentials:
                await self._authenticate(session_name, credentials, _remaining)
                report["steps"].append({"action": "authenticate", "status": "done"})

            # 4. Execute instructions (each line is an agent-browser command, e.g.
            #    "click @e1", "fill @e2 hello", "wait 2000", "snapshot")
            for i, instruction in enumerate(
                instructions.split("\n") if isinstance(instructions, str) else [instructions]
            ):
                instruction = instruction.strip()
                if not instruction:
                    continue
                parts = instruction.split(None, 1)
                cmd_name = _normalize_command(parts[0])
                cmd_args = tuple(parts[1:]) if len(parts) > 1 else ()
                await self._run_cmd(
                    session_name, cmd_name, *cmd_args, timeout=_remaining()
                )

                # Per-step screenshot
                screenshot_path = str(run_dir / f"step_{i:03d}.png")
                await self._run_cmd(
                    session_name, "screenshot", screenshot_path, timeout=_remaining()
                )
                screenshots.append(screenshot_path)
                report["steps"].append(
                    {"index": i, "instruction": instruction, "status": "executed"}
                )

            # 5. Evaluate assertions
            assertion_results = await self._evaluate_assertions(
                session_name, assertions, _remaining
            )
            report["assertions"] = assertion_results

            # 6. Final screenshot
            final_path = str(run_dir / "final.png")
            await self._run_cmd(session_name, "screenshot", final_path, timeout=_remaining())
            screenshots.append(final_path)

            # 7. Stop recording
            await self._run_cmd(session_name, "record", "stop", timeout=_remaining())

            all_passed = all(a["passed"] for a in assertion_results)
            report["completed_at"] = datetime.now(UTC).isoformat()
            report["result"] = "passed" if all_passed else "failed"

            status = SessionStatus.COMPLETED
            self._sessions[session_id]["status"] = status

        except BrowserTestError:
            status = SessionStatus.FAILED
            self._sessions[session_id]["status"] = status
            raise
        finally:
            # Always try to close the session
            try:
                await self._run_cmd(session_name, "close", timeout=10.0)
            except BrowserTestError:
                logger.warning("browser_test.close_failed", session_id=session_id)

        return SessionHandle(
            session_id=session_id,
            provider=self.name,
            status=status,
            worktree_path=str(run_dir),
            metadata={
                "video_path": video_path,
                "screenshots": screenshots,
                "report": report,
            },
        )

    async def _authenticate(
        self,
        session_name: str,
        credentials: dict[str, str],
        remaining: Callable[[], float],
    ) -> None:
        """Fill login form and submit."""
        username = credentials.get("username", "")
        password = credentials.get("password", "")
        if username:
            await self._run_cmd(
                session_name,
                "fill",
                "[name=username],[name=email],[type=email]",
                username,
                timeout=remaining(),
            )
        if password:
            await self._run_cmd(
                session_name,
                "fill",
                "[name=password],[type=password]",
                password,
                timeout=remaining(),
            )
        await self._run_cmd(
            session_name,
            "click",
            "[type=submit],button:has-text('Log in'),button:has-text('Sign in')",
            timeout=remaining(),
        )
        # Wait for navigation
        await self._run_cmd(session_name, "wait", "2000", timeout=remaining())

    async def _evaluate_assertions(
        self,
        session_name: str,
        assertions: list[str],
        remaining: Callable[[], float],
    ) -> list[dict[str, Any]]:
        """Evaluate assertions against current page content."""
        if not assertions:
            return []

        # Get page text content for assertion checking
        page_text = await self._run_cmd(session_name, "snapshot", timeout=remaining())
        page_url = await self._run_cmd(session_name, "get", "url", timeout=remaining())

        results: list[dict[str, Any]] = []
        for assertion in assertions:
            passed = self._check_assertion(assertion, page_text, page_url)
            results.append({"assertion": assertion, "passed": passed})

        return results

    @staticmethod
    def _check_assertion(assertion: str, page_text: str, page_url: str) -> bool:
        """Evaluate a single assertion string against page content.

        Supported formats (colon or space as separator):
        - ``contains:text`` / ``contains text``
        - ``not contains:text`` / ``not contains text``
        - ``url contains:text`` / ``url contains text``
        """
        assertion = assertion.strip()
        assertion_lower = assertion.lower()

        for prefix in ("not contains:", "not contains "):
            if assertion_lower.startswith(prefix):
                expected = assertion[len(prefix) :].strip().strip('"').strip("'")
                return expected not in page_text

        for prefix in ("contains:", "contains "):
            if assertion_lower.startswith(prefix):
                expected = assertion[len(prefix) :].strip().strip('"').strip("'")
                return expected in page_text

        for prefix in ("url contains:", "url contains "):
            if assertion_lower.startswith(prefix):
                expected = assertion[len(prefix) :].strip().strip('"').strip("'")
                return expected in page_url

        # Default: treat as substring check
        return assertion in page_text

    async def send_followup(self, session: SessionHandle, message: str) -> SessionHandle:
        info = self._sessions.get(session.session_id)
        if not info:
            raise BrowserTestError("Browser test session not found")
        session_name = info["session_name"]
        await self._run_cmd(session_name, "execute", message)
        return session

    async def get_status(self, session: SessionHandle) -> SessionStatus:
        info = self._sessions.get(session.session_id)
        if not info:
            return SessionStatus.STOPPED
        return info["status"]

    async def stop(self, session: SessionHandle) -> None:
        info = self._sessions.pop(session.session_id, None)
        if info:
            with contextlib.suppress(BrowserTestError):
                await self._run_cmd(info["session_name"], "close", timeout=10.0)
