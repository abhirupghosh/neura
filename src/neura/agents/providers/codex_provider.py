"""Codex SDK provider — spawns Node.js bridge for OpenAI Codex."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import structlog

from neura.agents.providers.base import (
    CodingAgentProvider,
    CodingTask,
    SessionHandle,
    SessionStatus,
)
from neura.errors import ProviderError

logger = structlog.get_logger(__name__)

_BRIDGE_SCRIPT = (
    Path(__file__).resolve().parent.parent.parent.parent / "scripts" / "codex_bridge.js"
)


class CodexProvider(CodingAgentProvider):
    """Coding agent provider using OpenAI Codex via Node.js bridge."""

    def __init__(self, api_key: str = "") -> None:
        self._api_key = api_key
        self._processes: dict[str, asyncio.subprocess.Process] = {}

    @property
    def name(self) -> str:
        return "codex"

    async def start_session(
        self,
        task: CodingTask,
        working_dir: str,
        system_prompt: str = "",
        tools: list[dict[str, Any]] | None = None,
    ) -> SessionHandle:
        handle = SessionHandle(
            session_id=task.task_id,
            provider=self.name,
            status=SessionStatus.RUNNING,
            worktree_path=working_dir,
            branch_name=task.branch_name,
        )

        process = await asyncio.create_subprocess_exec(
            "node",
            str(_BRIDGE_SCRIPT),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=working_dir,
            env={**os.environ, "CODEX_API_KEY": self._api_key} if self._api_key else None,
        )
        self._processes[handle.session_id] = process

        # Send start command
        start_msg = (
            json.dumps(
                {
                    "type": "start",
                    "session_id": handle.session_id,
                    "task": task.title,
                    "description": task.description,
                    "system_prompt": system_prompt,
                }
            )
            + "\n"
        )

        if process.stdin:
            process.stdin.write(start_msg.encode())
            await process.stdin.drain()

        # Read response
        if process.stdout:
            line = await asyncio.wait_for(process.stdout.readline(), timeout=60.0)
            if line:
                response = json.loads(line.decode())
                logger.info(
                    "codex.session_started",
                    session_id=handle.session_id,
                    response_type=response.get("type"),
                )

        return handle

    async def send_followup(self, session: SessionHandle, message: str) -> SessionHandle:
        process = self._processes.get(session.session_id)
        if not process or process.returncode is not None:
            raise ProviderError("Codex session not running")

        msg = (
            json.dumps(
                {
                    "type": "followup",
                    "session_id": session.session_id,
                    "message": message,
                }
            )
            + "\n"
        )

        if process.stdin:
            process.stdin.write(msg.encode())
            await process.stdin.drain()

        if process.stdout:
            line = await asyncio.wait_for(process.stdout.readline(), timeout=60.0)
            if line:
                json.loads(line.decode())  # Validate JSON

        return session

    async def get_status(self, session: SessionHandle) -> SessionStatus:
        process = self._processes.get(session.session_id)
        if not process:
            return SessionStatus.STOPPED
        if process.returncode is not None:
            return SessionStatus.COMPLETED if process.returncode == 0 else SessionStatus.FAILED
        return SessionStatus.RUNNING

    async def stop(self, session: SessionHandle) -> None:
        process = self._processes.get(session.session_id)
        if process and process.returncode is None:
            if process.stdin:
                stop_msg = (
                    json.dumps({"type": "stop", "session_id": session.session_id}) + "\n"
                )
                process.stdin.write(stop_msg.encode())
                await process.stdin.drain()
            try:
                await asyncio.wait_for(process.wait(), timeout=5.0)
            except TimeoutError:
                process.kill()
        self._processes.pop(session.session_id, None)
