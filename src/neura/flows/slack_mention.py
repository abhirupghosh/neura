"""Slack Mention flow — handles @Neura mentions in Slack channels.

Routes mentions through intent parsing and dispatches to the appropriate
agent or responds directly for simple intents.
"""

from __future__ import annotations

import re
import time
from typing import Any

import structlog

from neura.flows.base import FlowDefinition, FlowResult, NormalizedEvent

logger = structlog.get_logger(__name__)


# Intent patterns: (compiled_regex, intent_name)
_INTENT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\breview\b.*(?:pr|pull\s*request|#\d+)", re.IGNORECASE), "review"),
    (re.compile(r"\breview\b", re.IGNORECASE), "review"),
    (re.compile(r"^(hi|hello|hey|greetings)\b", re.IGNORECASE), "greeting"),
    (re.compile(r"\bhelp\b", re.IGNORECASE), "help"),
    (re.compile(r"\bstatus\b", re.IGNORECASE), "status"),
]


def parse_intent(text: str) -> str:
    """Parse user intent from the mention text.

    Returns one of: "review", "greeting", "help", "status", or "question"
    (the default fallback for unrecognised messages).
    """
    text = text.strip()
    if not text:
        return "greeting"

    for pattern, intent in _INTENT_PATTERNS:
        if pattern.search(text):
            return intent

    return "question"


class SlackMentionFlow(FlowDefinition):
    """Flow that handles @Neura mentions in Slack."""

    @property
    def name(self) -> str:
        return "slack-mention"

    @property
    def description(self) -> str:
        return "Handles @Neura mentions in Slack channels"

    def matches(self, event: NormalizedEvent) -> bool:
        """Match Slack app_mention events."""
        return event.source == "slack" and event.event_type == "app_mention"

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        """Execute the Slack mention flow."""
        start = time.monotonic()
        payload = event.payload
        text = payload.get("text", "")
        channel = payload.get("channel", "")
        thread_ts = payload.get("thread_ts") or None

        intent = parse_intent(text)
        logger.info(
            "slack_mention.start",
            intent=intent,
            channel=channel,
            text=text[:100],
        )

        slack_client = context.get("slack_client")

        response_text = self._build_response(intent, text)

        if slack_client:
            try:
                await slack_client.post_message(
                    channel=channel,
                    text=response_text,
                    thread_ts=thread_ts,
                )
            except Exception as exc:
                elapsed = time.monotonic() - start
                logger.error("slack_mention.post_failed", error=str(exc))
                return FlowResult(
                    success=False,
                    output="",
                    duration_seconds=elapsed,
                    error=f"Failed to post Slack reply: {exc}",
                )

        elapsed = time.monotonic() - start
        logger.info("slack_mention.complete", intent=intent, duration=elapsed)
        return FlowResult(
            success=True,
            output=response_text,
            duration_seconds=elapsed,
        )

    @staticmethod
    def _build_response(intent: str, text: str) -> str:
        """Build a response string based on the parsed intent."""
        if intent == "greeting":
            return "Hello! I'm Neura, your AI assistant. How can I help you today?"

        if intent == "help":
            return (
                "Here's what I can do:\n"
                "- *Review PRs*: `@Neura review PR #123`\n"
                "- *Answer questions*: Just ask me anything\n"
                "- *Check status*: `@Neura status`"
            )

        if intent == "status":
            return "All systems operational. I'm ready to help!"

        if intent == "review":
            return (
                f"I'll look into that review request. "
                f"Processing: _{text[:200]}_"
            )

        # Default: question
        return (
            f"Let me think about that...\n"
            f"You asked: _{text[:200]}_\n\n"
            "I'll get back to you with an answer."
        )
