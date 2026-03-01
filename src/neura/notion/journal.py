"""Run journal management in Notion (NEURA-337).

Manages run journal pages that track coding runs, linking them
to issues, branches, and metadata.
"""

from __future__ import annotations

import json
from typing import Any

import structlog

from neura.tools.executor import ToolExecutor, ToolResult

log = structlog.get_logger(__name__)


class RunJournal:
    """Manages run journal pages in Notion."""

    def __init__(
        self,
        tool_executor: ToolExecutor,
        journal_index_page_id: str,
    ) -> None:
        self._executor = tool_executor
        self._index_page_id = journal_index_page_id
        self._run_pages: dict[str, str] = {}  # run_id -> page_id

    async def run_create(
        self,
        run_id: str,
        issue_ids: list[str],
        branch: str,
        **metadata: Any,
    ) -> ToolResult:
        """Create a new run journal page under the journal index."""
        title = f"Run {run_id}"
        body_parts = [
            f"**Branch:** {branch}",
            f"**Issues:** {', '.join(issue_ids)}",
        ]
        for key, value in metadata.items():
            body_parts.append(f"**{key}:** {value}")

        result = await self._executor.execute(
            "create_page",
            {
                "parent": {"page_id": self._index_page_id},
                "properties": {"title": [{"text": {"content": title}}]},
            },
        )

        if not result.error:
            # Extract created page ID and store mapping
            page_id = _extract_page_id(result.output)
            if page_id:
                self._run_pages[run_id] = page_id
            else:
                self._run_pages[run_id] = result.output
            log.info("run_journal_created", run_id=run_id, branch=branch)

            # Append body content to the newly created page (not the index)
            await self._executor.execute(
                "append_block_children",
                {
                    "block_id": self._run_pages[run_id],
                    "children": [{"paragraph": {"text": "\n".join(body_parts)}}],
                },
            )

        return result

    async def run_append(self, run_id: str, text: str) -> ToolResult:
        """Append to an existing run journal page."""
        page_id = self._run_pages.get(run_id)
        if not page_id:
            return ToolResult(error=f"Run journal page not found for run '{run_id}'")

        return await self._executor.execute(
            "append_block_children",
            {
                "block_id": page_id,
                "children": [{"paragraph": {"text": text}}],
            },
        )


def _extract_page_id(output: Any) -> str | None:
    """Extract page ID from Notion API create_page response."""
    try:
        data = json.loads(output) if isinstance(output, str) else output
        if isinstance(data, dict):
            return data.get("id") or data.get("page_id")
    except (json.JSONDecodeError, TypeError, AttributeError):
        pass
    return None
