"""Cursor provider — stub for future implementation."""

from __future__ import annotations

from typing import Any

from neura.agents.providers.base import (
    CodingAgentProvider,
    CodingTask,
    SessionHandle,
    SessionStatus,
)


class CursorProvider(CodingAgentProvider):
    """Stub provider for Cursor IDE integration. Not yet implemented."""

    @property
    def name(self) -> str:
        return "cursor"

    async def start_session(
        self,
        task: CodingTask,
        working_dir: str,
        system_prompt: str = "",
        tools: list[dict[str, Any]] | None = None,
    ) -> SessionHandle:
        raise NotImplementedError("CursorProvider is not yet implemented")

    async def send_followup(self, session: SessionHandle, message: str) -> SessionHandle:
        raise NotImplementedError("CursorProvider is not yet implemented")

    async def get_status(self, session: SessionHandle) -> SessionStatus:
        raise NotImplementedError("CursorProvider is not yet implemented")

    async def stop(self, session: SessionHandle) -> None:
        raise NotImplementedError("CursorProvider is not yet implemented")
