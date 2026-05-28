"""Slack Mention flow — answers @Neura mentions via the OpenRouter ChatAgent."""

from __future__ import annotations

import time
from typing import Any

import structlog

from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition, FlowResult

logger = structlog.get_logger(__name__)


class SlackMentionFlow(FlowDefinition):
    """Flow that handles @Neura mentions in Slack via the OpenRouter chat path."""

    @property
    def name(self) -> str:
        return "slack-mention"

    @property
    def description(self) -> str:
        return "Handles @Neura mentions, DMs, and group chats in Slack"

    def matches(self, event: NormalizedEvent) -> bool:
        """Match Slack app mentions, DMs normalized as mentions, and group chats."""
        return event.source == "slack" and (
            event.event_type == "app_mention" or event.action == "group_message"
        )

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        """Delegate the mention to the OpenRouter-backed Slack chat harness."""
        start = time.monotonic()
        payload = event.payload
        channel = payload.get("channel", "")

        logger.info("slack_mention.start", channel=channel, text=payload.get("text", "")[:100])

        slack_client = context.get("slack_client")
        conversation_repo = context.get("conversation_repo")

        if not (slack_client and conversation_repo):
            return FlowResult(
                success=False,
                output="",
                duration_seconds=time.monotonic() - start,
                error="Slack client or conversation repository not available",
            )

        from neura.slack.chat_harness import SlackChatHarness

        return await SlackChatHarness(
            slack_client=slack_client,
            conversation_repo=conversation_repo,
            project_integration_repo=context.get("project_integration_repo"),
            artifact_repo=context.get("artifact_repo"),
            mcp_manager=context.get("mcp_manager"),
            llm_usage_repo=context.get("llm_usage_repo"),
            graph_grounding_service=context.get("graph_grounding_service"),
            user_repo=context.get("user_repo"),
        ).run(payload)
