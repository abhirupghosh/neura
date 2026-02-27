"""Claude Agent SDK provider — wraps existing ClaudeAgentSDKBackend."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import structlog

from neura.agents.providers.base import (
    CodingAgentProvider,
    CodingTask,
    SessionHandle,
    SessionStatus,
)

logger = structlog.get_logger(__name__)


class ClaudeSDKProvider(CodingAgentProvider):
    """Coding agent provider wrapping the Claude Agent SDK backend."""

    def __init__(self, api_key: str = "", model: str = "") -> None:
        self._api_key = api_key
        self._model = model
        self._sessions: dict[str, dict[str, Any]] = {}

    @property
    def name(self) -> str:
        return "claude-sdk"

    async def start_session(
        self,
        task: CodingTask,
        working_dir: str,
        system_prompt: str = "",
        tools: list[dict[str, Any]] | None = None,
    ) -> SessionHandle:
        from neura.agents.claude_cli import ClaudeCLIAgent

        backend = ClaudeCLIAgent()
        session_id = task.task_id or uuid.uuid4().hex[:12]

        handle = SessionHandle(
            session_id=session_id,
            provider=self.name,
            status=SessionStatus.RUNNING,
            worktree_path=working_dir,
            branch_name=task.branch_name,
        )

        # Run the agent
        kwargs: dict[str, object] = {}
        if self._model:
            kwargs["model"] = self._model
        if system_prompt:
            kwargs["system_prompt"] = system_prompt

        result = await backend.run(
            prompt=f"{task.title}\n\n{task.description}",
            working_dir=Path(working_dir),
            **kwargs,
        )

        self._sessions[session_id] = {
            "backend": backend,
            "result": result,
            "handle": handle,
        }

        handle.status = SessionStatus.COMPLETED if result.success else SessionStatus.FAILED
        return handle

    async def send_followup(self, session: SessionHandle, message: str) -> SessionHandle:
        session_data = self._sessions.get(session.session_id)
        if not session_data:
            from neura.errors import ProviderError

            raise ProviderError("Claude SDK session not found")

        backend = session_data["backend"]
        result = await backend.run(
            prompt=message,
            working_dir=Path(session.worktree_path),
        )
        session_data["result"] = result
        session.status = SessionStatus.COMPLETED if result.success else SessionStatus.FAILED
        return session

    async def get_status(self, session: SessionHandle) -> SessionStatus:
        return session.status

    async def stop(self, session: SessionHandle) -> None:
        session_data = self._sessions.get(session.session_id)
        if session_data:
            backend = session_data["backend"]
            await backend.stop()
            session.status = SessionStatus.STOPPED
        self._sessions.pop(session.session_id, None)
