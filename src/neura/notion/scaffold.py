"""Notion page scaffolding for new projects (NEURA-338).

Creates a standard set of child pages under a Notion root page for a project.
Idempotent: existing pages are detected and skipped.
"""

from __future__ import annotations

import json
from typing import Any

import structlog

from neura.projects.context import ProjectContext
from neura.tools.executor import ToolExecutor

log = structlog.get_logger(__name__)

# Standard project pages to scaffold
SCAFFOLD_PAGES = (
    "Scratchpad",
    "Decisions (ADR)",
    "Run Journal",
    "Issue Scratchpads",
    "Repo Notes",
)


async def scaffold_notion_project(
    notion_root_page_id: str,
    project_context: ProjectContext,
    tool_executor: ToolExecutor,
) -> dict[str, str]:
    """Create child pages under the Notion root for a project.

    Creates:
    - Scratchpad -- general project notes
    - Decisions (ADR) -- architecture decision records
    - Run Journal -- index page for agent run journals
    - Issue Scratchpads -- index page for per-issue notes
    - Repo Notes -- index page for per-repo notes

    Idempotent: checks for existing pages before creating.

    Args:
        notion_root_page_id: The Notion root page ID.
        project_context: The project context.
        tool_executor: Tool executor for MCP calls.

    Returns:
        Dict mapping page names to their Notion page IDs.
    """
    page_ids: dict[str, str] = {}

    # First, check existing child pages
    existing = await _get_existing_children(
        notion_root_page_id, tool_executor
    )

    for page_name in SCAFFOLD_PAGES:
        if page_name in existing:
            page_ids[page_name] = existing[page_name]
            log.info(
                "scaffold_page_exists",
                page=page_name,
                page_id=existing[page_name],
            )
            continue

        # Create the page
        result = await tool_executor.execute(
            "create_page",
            {
                "parent": {"page_id": notion_root_page_id},
                "properties": {
                    "title": [{"text": {"content": page_name}}],
                },
            },
        )

        if result.error:
            log.error(
                "scaffold_page_failed",
                page=page_name,
                error=result.error,
            )
            continue

        # Extract page ID from result
        page_id = _extract_page_id(result.output)
        if page_id:
            page_ids[page_name] = page_id
            log.info(
                "scaffold_page_created",
                page=page_name,
                page_id=page_id,
            )
        else:
            log.warning(
                "scaffold_page_no_id",
                page=page_name,
                output=result.output,
            )

    return page_ids


async def _get_existing_children(
    parent_page_id: str,
    tool_executor: ToolExecutor,
) -> dict[str, str]:
    """Get existing child pages under a parent.

    Returns:
        Dict mapping page title to page ID.
    """
    result = await tool_executor.execute(
        "get_block_children",
        {"block_id": parent_page_id},
    )

    if result.error or not result.output:
        return {}

    return _parse_children(result.output)


def _parse_children(output: Any) -> dict[str, str]:
    """Parse child pages from Notion API response."""
    try:
        data = json.loads(output) if isinstance(output, str) else output
        if isinstance(data, dict) and "results" in data:
            children: dict[str, str] = {}
            for block in data["results"]:
                if block.get("type") == "child_page":
                    title = block.get("child_page", {}).get("title", "")
                    page_id = block.get("id", "")
                    if title and page_id:
                        children[title] = page_id
            return children
    except (json.JSONDecodeError, TypeError, AttributeError):
        pass
    return {}


def _extract_page_id(output: Any) -> str | None:
    """Extract page ID from create_page result."""
    try:
        data = json.loads(output) if isinstance(output, str) else output
        if isinstance(data, dict):
            return data.get("id") or data.get("page_id")
    except (json.JSONDecodeError, TypeError, AttributeError):
        pass
    # If output is just a string ID (e.g. "abc-def-123")
    if isinstance(output, str) and len(output) < 100 and "-" in output:
        return output
    return None
