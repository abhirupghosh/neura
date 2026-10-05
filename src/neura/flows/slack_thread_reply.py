"""Slack Thread Reply flow — answers thread replies via the gateway-backed ChatAgent."""

from __future__ import annotations

import time
from typing import Any

import structlog

from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition, FlowResult
from neura.slack.logging import content_log_fields

logger = structlog.get_logger(__name__)


class SlackThreadReplyFlow(FlowDefinition):
    """Flow that handles replies in Slack threads where Neura previously participated."""

    @property
    def name(self) -> str:
        return "slack-thread-reply"

    @property
    def description(self) -> str:
        return "Handles replies in Slack threads where Neura participated"

    def matches(self, event: NormalizedEvent) -> bool:
        """Match Slack message events that are thread replies."""
        return (
            event.source == "slack"
            and event.event_type == "message"
            and event.action == "thread_reply"
        )

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        """Delegate the thread reply to the gateway-backed Slack chat harness."""
        start = time.monotonic()
        payload = event.payload
        channel = payload.get("channel", "")

        logger.info(
            "slack_thread_reply.start",
            channel=channel,
            thread_ts=payload.get("thread_ts") or payload.get("ts", ""),
            **content_log_fields(payload.get("text")),
        )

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
