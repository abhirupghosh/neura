"""Project-scoped Notion tool wrappers (NEURA-337).

All tools resolve pages from ProjectContext (never accept raw page IDs
from agents) and enforce scope boundaries.
"""

from __future__ import annotations

import structlog

from neura.projects.context import ProjectContext
from neura.tools.executor import ToolExecutor, ToolResult

log = structlog.get_logger(__name__)


class NotionScopedTools:
    """Project-scoped wrappers for Notion MCP tools.

    All tools resolve pages from ProjectContext (never accept raw page IDs from agents)
    and enforce scope boundaries.
    """

    def __init__(
        self,
        project_context: ProjectContext,
        tool_executor: ToolExecutor,
        page_registry: dict[str, str] | None = None,
    ) -> None:
        self._ctx = project_context
        self._executor = tool_executor
        # Maps logical page names to Notion page IDs
        self._pages: dict[str, str] = page_registry or {}

    def register_page(self, name: str, page_id: str) -> None:
        """Register a named page (e.g., 'scratchpad', 'decisions')."""
        self._pages[name] = page_id

    async def project_append_scratchpad(
        self,
        text: str,
        tags: list[str] | None = None,
        severity: str | None = None,
    ) -> ToolResult:
        """Append to the project scratchpad page."""
        page_id = self._pages.get("scratchpad")
        if not page_id:
            return ToolResult(
                error="Scratchpad page not registered in project context"
            )

        content = text
        if tags:
            content = f"[{', '.join(tags)}] {content}"
        if severity:
            content = f"**{severity.upper()}**: {content}"

        return await self._executor.execute(
            "append_block_children",
            {
                "block_id": page_id,
                "children": [{"paragraph": {"text": content}}],
            },
        )

    async def issue_append(self, issue_id: str, text: str) -> ToolResult:
        """Append notes to an issue scratchpad page."""
        page_id = self._pages.get(f"issue:{issue_id}")
        if not page_id:
            # Try to find or create under issue scratchpads index
            index_id = self._pages.get("issue_scratchpads")
            if not index_id:
                return ToolResult(
                    error="Issue scratchpads index not registered"
                )

            # Create a new page for this issue
            result = await self._executor.execute(
                "create_page",
                {
                    "parent": {"page_id": index_id},
                    "properties": {
                        "title": [
                            {"text": {"content": f"Issue {issue_id}"}}
                        ]
                    },
                },
            )
            if result.error:
                return result
            # For now, just append to the index page
            page_id = index_id

        return await self._executor.execute(
            "append_block_children",
            {
                "block_id": page_id,
                "children": [{"paragraph": {"text": text}}],
            },
        )

    async def project_add_decision(
        self,
        title: str,
        body: str,
        rationale: str,
    ) -> ToolResult:
        """Add a decision/ADR entry to the decisions page."""
        page_id = self._pages.get("decisions")
        if not page_id:
            return ToolResult(
                error="Decisions page not registered in project context"
            )

        content = (
            f"## {title}\n\n{body}\n\n**Rationale:** {rationale}"
        )
        return await self._executor.execute(
            "append_block_children",
            {
                "block_id": page_id,
                "children": [{"paragraph": {"text": content}}],
            },
        )

    async def read_project_memory(
        self,
        layers: list[str] | None = None,
    ) -> ToolResult:
        """Read cascading memory from Notion pages."""
        layers = layers or ["scratchpad", "decisions"]
        results: list[str] = []

        for layer in layers:
            page_id = self._pages.get(layer)
            if page_id:
                result = await self._executor.execute(
                    "get_block_children",
                    {"block_id": page_id},
                )
                if result.output:
                    results.append(f"=== {layer} ===\n{result.output}")

        return ToolResult(
            output="\n\n".join(results) if results else "No memory found"
        )
