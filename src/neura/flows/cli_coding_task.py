"""CLI Coding Task Flow — Slack mention -> worktree -> CLI agent -> stream -> PR."""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any

import structlog

from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition, FlowResult

logger = structlog.get_logger(__name__)

# Keywords that trigger CLI agent coding tasks
_CODING_KEYWORDS = ("implement", "build", "fix", "code", "write", "create", "refactor")


class CLICodingTaskFlow(FlowDefinition):
    """End-to-end: Slack mention -> worktree -> CLI agent -> stream back."""

    def __init__(
        self,
        orchestrator: Any,
        slack_client: Any | None = None,
    ) -> None:
        self._orch = orchestrator
        self._slack = slack_client

    @property
    def name(self) -> str:
        return "cli-coding-task"

    @property
    def description(self) -> str:
        return "Spawns a CLI agent (Claude/Codex) for coding tasks mentioned in Slack"

    def matches(self, event: NormalizedEvent) -> bool:
        """Match Slack app_mentions with coding keywords, or Linear issue events."""
        if event.source == "slack" and event.event_type == "app_mention":
            text = event.payload.get("text", "").lower()
            return any(kw in text for kw in _CODING_KEYWORDS)
        if event.source == "linear" and event.event_type == "issue":
            return event.action in ("created", "updated")
        return False

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        """Execute the CLI coding task flow."""
        start = time.monotonic()
        channel = event.payload.get("channel", "")
        thread_ts = event.payload.get("thread_ts") or event.payload.get("ts", "")
        task_desc = event.payload.get("text", "")
        tool = context.get("tool", "claude")

        slack_client = context.get("slack_client") or self._slack

        try:
            # 1. Post starting message
            if slack_client:
                await slack_client.post_message(
                    channel=channel,
                    text="Starting CLI agent session...",
                    thread_ts=thread_ts,
                )

            # 2. Create renderer for streaming output
            renderer = None
            output_cb = None
            status_cb = None
            if slack_client:
                from neura.slack.cli_renderer import CLIOutputRenderer

                renderer = CLIOutputRenderer(slack_client, channel, thread_ts)
                loop = asyncio.get_running_loop()

                def _log_future_error(fut: Any) -> None:
                    try:
                        fut.result()
                    except Exception:
                        logger.warning("cli_coding_task.callback_error", exc_info=True)

                def output_cb(event: Any) -> None:
                    fut = asyncio.run_coroutine_threadsafe(
                        renderer.on_json_event(event), loop
                    )
                    fut.add_done_callback(_log_future_error)

                def status_cb(sid: str, status: Any) -> None:
                    fut = asyncio.run_coroutine_threadsafe(
                        renderer.on_status_change(sid, status), loop
                    )
                    fut.add_done_callback(_log_future_error)

            # 3. Create session (worktree + spawn)
            session_id = await self._orch.create_session(
                prompt=task_desc,
                tool=tool,
                name=task_desc[:40],
                output_callback=output_cb,
                status_callback=status_cb,
            )

            if renderer:
                await renderer.start(session_id, tool)

            elapsed = time.monotonic() - start
            logger.info(
                "cli_coding_task.session_created",
                session_id=session_id,
                tool=tool,
                duration=elapsed,
            )

            return FlowResult(
                success=True,
                output=f"CLI agent session {session_id} started",
                duration_seconds=elapsed,
            )

        except Exception as exc:
            elapsed = time.monotonic() - start
            logger.error("cli_coding_task.failed", error=str(exc))
            if slack_client:
                with contextlib.suppress(Exception):
                    await slack_client.post_message(
                        channel=channel,
                        text=f"Failed to start CLI agent: {exc}",
                        thread_ts=thread_ts,
                    )
            return FlowResult(
                success=False,
                output="",
                duration_seconds=elapsed,
                error=str(exc),
            )
