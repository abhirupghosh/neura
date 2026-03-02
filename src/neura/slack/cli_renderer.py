"""CLI output renderer for Slack -- streams agent events to Slack threads."""

from __future__ import annotations

import asyncio
import json
import time
from typing import TYPE_CHECKING

import structlog

from neura.agents.cli.process_manager import OutputEvent, SessionStatus

if TYPE_CHECKING:
    from neura.slack.client import SlackClient

logger = structlog.get_logger(__name__)

# Throttle: 2 seconds between updates (matches SubAgentRenderer pattern)
_THROTTLE_SECONDS = 2.0


class CLIOutputRenderer:
    """Renders CLI agent output events to Slack threads.

    Follows the same pattern as SlackMessageRenderer:
    start -> tool calls -> complete

    Uses 2-second throttle batching from SubAgentRenderer pattern.
    """

    def __init__(
        self,
        slack_client: SlackClient,
        channel: str,
        thread_ts: str,
    ) -> None:
        self._slack = slack_client
        self._channel = channel
        self._thread_ts = thread_ts
        self._message_ts: str | None = None
        self._text_buffer: list[str] = []
        self._last_flush: float = 0.0
        self._lock = asyncio.Lock()

    async def start(self, session_id: str, tool: str) -> None:
        """Post initial status message."""
        resp = await self._slack.post_message(
            channel=self._channel,
            text=f"Starting {tool} agent session `{session_id}`...",
            thread_ts=self._thread_ts,
        )
        self._message_ts = resp.get("ts")

    async def on_json_event(self, event: OutputEvent) -> None:
        """Route JSON events by type to appropriate Slack rendering."""
        data = event.data
        if not isinstance(data, dict):
            return

        msg_type = data.get("type", "")

        # Claude assistant text -> update main message
        if msg_type == "assistant":
            content = data.get("message", {}).get("content", [])
            for block in content:
                if block.get("type") == "text":
                    self._text_buffer.append(block["text"])
                elif block.get("type") == "tool_use":
                    tool_input = json.dumps(block.get("input", {}))[:200]
                    await self._post_thread_reply(f"*{block['name']}*: `{tool_input}`")

        # Claude tool result -> thread reply
        elif msg_type == "user":
            content = data.get("message", {}).get("content", [])
            for block in content:
                if block.get("type") == "tool_result":
                    text = str(block.get("content", ""))[:1500]
                    await self._post_thread_reply(text)

        # Codex exec_command -> thread reply
        elif msg_type in ("exec_command_begin", "exec_command_end"):
            cmd = data.get("command", "")
            output = (data.get("output") or "")[:1000]
            await self._post_thread_reply(f"`{cmd}`\n{output}")

        # Codex patch_apply -> thread reply
        elif msg_type == "patch_apply":
            files = data.get("files", [])
            summary = ", ".join(f"`{f}`" for f in files[:5])
            await self._post_thread_reply(f"Modified: {summary}")

        # Throttled flush of text buffer
        await self._maybe_flush_text()

    async def on_status_change(self, session_id: str, status: SessionStatus) -> None:
        """Update main message header with status."""
        if self._message_ts:
            status_label = {
                SessionStatus.RUNNING: "Running",
                SessionStatus.WAITING: "Waiting for input",
                SessionStatus.COMPLETED: "Completed",
                SessionStatus.ERROR: "Error",
                SessionStatus.STOPPED: "Stopped",
            }.get(status, str(status))
            await self._slack.update_message(
                channel=self._channel,
                ts=self._message_ts,
                text=f"Agent session `{session_id}` — {status_label}",
            )

    async def _post_thread_reply(self, text: str) -> None:
        """Post a reply in the thread."""
        await self._slack.post_message(
            channel=self._channel,
            text=text,
            thread_ts=self._thread_ts,
        )

    async def _maybe_flush_text(self) -> None:
        """Flush text buffer if throttle period has elapsed."""
        now = time.time()
        if not self._text_buffer or now - self._last_flush < _THROTTLE_SECONDS:
            return
        async with self._lock:
            if not self._text_buffer:
                return
            text = "\n".join(self._text_buffer)
            self._text_buffer.clear()
            self._last_flush = now
            if self._message_ts:
                await self._slack.update_message(
                    channel=self._channel,
                    ts=self._message_ts,
                    text=text[:3000],
                )

    async def flush(self) -> None:
        """Force-flush any remaining text buffer."""
        async with self._lock:
            if not self._text_buffer:
                return
            text = "\n".join(self._text_buffer)
            self._text_buffer.clear()
            self._last_flush = time.time()
            if self._message_ts:
                await self._slack.update_message(
                    channel=self._channel,
                    ts=self._message_ts,
                    text=text[:3000],
                )
