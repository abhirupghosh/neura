"""Project scratchpad read/write operations in Notion (NEURA-337).

Provides a focused interface for appending to and reading from
a project's scratchpad page.
"""

from __future__ import annotations

import structlog

from neura.tools.executor import ToolExecutor, ToolResult

log = structlog.get_logger(__name__)


class ProjectScratchpad:
    """Manages project scratchpad read/write operations."""

    def __init__(
        self,
        tool_executor: ToolExecutor,
        scratchpad_page_id: str,
    ) -> None:
        self._executor = tool_executor
        self._page_id = scratchpad_page_id

    async def append(
        self,
        text: str,
        tags: list[str] | None = None,
        severity: str | None = None,
    ) -> ToolResult:
        """Append text to the project scratchpad."""
        content = text
        if tags:
            content = f"[{', '.join(tags)}] {content}"
        if severity:
            content = f"**{severity.upper()}**: {content}"

        return await self._executor.execute(
            "append_block_children",
            {
                "block_id": self._page_id,
                "children": [{"paragraph": {"text": content}}],
            },
        )

    async def read(self) -> str:
        """Read the project scratchpad content."""
        result = await self._executor.execute(
            "get_block_children",
            {"block_id": self._page_id},
        )
        return result.output if result.output else ""
