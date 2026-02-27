"""Slack message renderer for streaming agent output.

Maps SDK message stream to Slack updates:
1. Post initial "thinking" message -> capture ts
2. Tool calls/results -> thread replies under main message
3. Final output -> update main message with clean response
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import structlog

if TYPE_CHECKING:
    from neura.slack.client import SlackClient

logger = structlog.get_logger(__name__)


class SlackMessageRenderer:
    """Renders streaming agent output to Slack messages.

    Pattern:
    1. Post initial "thinking" message -> capture ts
    2. Tool calls/results -> thread replies under the main message
    3. Final output -> update main message with clean response
    """

    def __init__(
        self,
        slack_client: SlackClient,
        channel: str,
        thread_ts: str | None = None,
    ) -> None:
        self.slack_client = slack_client
        self.channel = channel
        self.thread_ts = thread_ts
        self.message_ts: str | None = None

    async def start(self) -> None:
        """Post initial thinking indicator, capture ts for updates."""
        resp = await self.slack_client.post_message(
            channel=self.channel,
            text="\u23f3 Thinking...",
            thread_ts=self.thread_ts,
        )
        self.message_ts = resp.get("ts")
        if not self.message_ts:
            raise RuntimeError("Failed to get message timestamp from Slack API")

    async def on_tool_call(self, tool_name: str, tool_input_summary: str) -> None:
        """Post tool invocation as a thread reply."""
        await self.slack_client.post_message(
            channel=self.channel,
            text=f"\U0001f527 *{tool_name}*: `{tool_input_summary[:200]}`",
            thread_ts=self.message_ts,
        )

    async def on_tool_result(self, result_text: str) -> None:
        """Post tool result as a thread reply (truncated)."""
        truncated = result_text[:1500] + "..." if len(result_text) > 1500 else result_text
        await self.slack_client.post_message(
            channel=self.channel,
            text=f"\U0001f4cb {truncated}",
            thread_ts=self.message_ts,
        )

    async def on_complete(self, final_text: str, *, model: str = "", duration: float = 0) -> None:
        """Update main message with final clean response."""
        from neura.slack.markdown import md_to_slack

        await self.slack_client.update_message(
            channel=self.channel,
            ts=self.message_ts,
            text=md_to_slack(final_text),
        )

    async def on_error(self, error_text: str) -> None:
        """Update main message with error."""
        await self.slack_client.update_message(
            channel=self.channel,
            ts=self.message_ts,
            text=f"\u274c {error_text}",
        )
