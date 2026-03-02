"""Run journal write-back and issue scratchpad update (NEURA-342).

Fire-and-forget helpers that write run context and issue notes to Notion
via the ToolExecutor.  Both functions retry with exponential backoff and
**never raise** -- failures are logged so callers can treat them as
best-effort background work.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import structlog

from neura.tools.executor import ToolExecutor, ToolResult

log = structlog.get_logger(__name__)

DEFAULT_MAX_RETRIES = 3
DEFAULT_BACKOFF_BASE = 1.0


def _build_journal_body(run_context: dict[str, Any]) -> str:
    """Assemble a markdown body from *run_context* fields."""
    parts: list[str] = []
    if run_context.get("branch"):
        parts.append(f"**Branch:** {run_context['branch']}")
    if run_context.get("issue_ids"):
        parts.append(f"**Issues:** {', '.join(run_context['issue_ids'])}")
    if run_context.get("test_results"):
        parts.append(f"**Test Results:** {run_context['test_results']}")
    if run_context.get("log_tail"):
        parts.append(f"**Log Tail:**\n```\n{run_context['log_tail']}\n```")
    if run_context.get("commands"):
        cmds = run_context["commands"]
        if isinstance(cmds, list):
            cmds = "\n".join(cmds)
        parts.append(f"**Commands:**\n```\n{cmds}\n```")
    return "\n\n".join(parts) if parts else "No details provided."


async def write_run_journal(
    run_context: dict[str, Any],
    tool_executor: ToolExecutor,
    journal_page_id: str,
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_base: float = DEFAULT_BACKOFF_BASE,
) -> None:
    """Write a run journal entry to Notion.  Fire-and-forget with retry.

    Args:
        run_context: Dict with run_id, issue_ids, branch, commands,
                     test_results, log_tail, etc.
        tool_executor: Tool executor for Notion API calls.
        journal_page_id: Notion page ID of the journal index.
        max_retries: Number of retry attempts.
        backoff_base: Base seconds for exponential backoff.

    Never raises -- logs on final failure.
    """
    run_id = run_context.get("run_id", "unknown")
    title = f"Run {run_id}"
    body = _build_journal_body(run_context)

    for attempt in range(1, max_retries + 1):
        try:
            result: ToolResult = await tool_executor.execute(
                "create_page",
                {
                    "parent": {"page_id": journal_page_id},
                    "properties": {
                        "title": [{"text": {"content": title}}],
                    },
                },
            )

            if result.error:
                raise RuntimeError(f"create_page failed: {result.error}")

            # Extract the new page ID from create_page result
            new_page_id = _extract_page_id(result.output)
            if not new_page_id:
                raise RuntimeError("create_page did not return a page ID")

            await tool_executor.execute(
                "append_block_children",
                {
                    "block_id": new_page_id,
                    "children": [
                        {
                            "object": "block",
                            "type": "paragraph",
                            "paragraph": {
                                "rich_text": [{"type": "text", "text": {"content": body}}],
                            },
                        },
                    ],
                },
            )

            log.info("run_journal_written", run_id=run_id, attempt=attempt)
            return

        except Exception as exc:
            if attempt < max_retries:
                wait = backoff_base * (2 ** (attempt - 1))
                log.warning(
                    "run_journal_retry",
                    run_id=run_id,
                    attempt=attempt,
                    error=str(exc),
                    wait=wait,
                )
                await asyncio.sleep(wait)
            else:
                log.error(
                    "run_journal_failed",
                    run_id=run_id,
                    attempts=max_retries,
                    error=str(exc),
                )
                # Fire-and-forget: never raise


async def update_issue_scratchpad(
    issue_id: str,
    notes: str,
    tool_executor: ToolExecutor,
    scratchpad_page_id: str,
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_base: float = DEFAULT_BACKOFF_BASE,
) -> None:
    """Append high-signal notes to an issue scratchpad.  Fire-and-forget.

    Args:
        issue_id: The Linear issue ID.
        notes: Text to append.
        tool_executor: Tool executor for Notion API calls.
        scratchpad_page_id: Notion page ID of the issue scratchpad.
        max_retries: Number of retry attempts.
        backoff_base: Base seconds for exponential backoff.

    Never raises -- logs on final failure.
    """
    for attempt in range(1, max_retries + 1):
        try:
            result: ToolResult = await tool_executor.execute(
                "append_block_children",
                {
                    "block_id": scratchpad_page_id,
                    "children": [
                        {
                            "object": "block",
                            "type": "paragraph",
                            "paragraph": {
                                "rich_text": [
                                    {
                                        "type": "text",
                                        "text": {"content": f"[{issue_id}] {notes}"},
                                    },
                                ],
                            },
                        },
                    ],
                },
            )

            if result.error:
                raise RuntimeError(f"append failed: {result.error}")

            log.info("issue_scratchpad_updated", issue_id=issue_id)
            return

        except Exception as exc:
            if attempt < max_retries:
                wait = backoff_base * (2 ** (attempt - 1))
                log.warning(
                    "issue_scratchpad_retry",
                    issue_id=issue_id,
                    attempt=attempt,
                    error=str(exc),
                )
                await asyncio.sleep(wait)
            else:
                log.error(
                    "issue_scratchpad_failed",
                    issue_id=issue_id,
                    attempts=max_retries,
                    error=str(exc),
                )
                # Fire-and-forget: never raise


def _extract_page_id(output: Any) -> str | None:
    """Extract page ID from create_page result output."""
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
