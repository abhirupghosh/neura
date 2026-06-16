"""Slack Mention flow — answers @Neura mentions via the OpenRouter ChatAgent.

A second, gated branch (project 016, capture flow) runs *before* the answer:
when ``TODO_CAPTURE_ENABLED`` is set and the mention text carries the configured
trigger keyword, the mention's thread is extracted into suggested to-dos. The
branch is best-effort and isolated — any failure is swallowed so the @mention
still gets answered. See ``docs/projects/016-neura-todo-layer/spec.md``
§Capture flow (@mention).
"""

from __future__ import annotations

import time
from typing import Any

import structlog

from neura.config import Settings, get_settings
from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition, FlowResult
from neura.slack.logging import content_log_fields

logger = structlog.get_logger(__name__)


class SlackMentionFlow(FlowDefinition):
    """Flow that handles @Neura mentions in Slack via the OpenRouter chat path."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    def _resolve_settings(self) -> Settings:
        return self._settings or get_settings()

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

    def _capture_requested(self, text: str, settings: Settings) -> bool:
        """True when capture is enabled AND the mention carries the trigger word.

        Conservative by design: with ``TODO_CAPTURE_ENABLED`` off (default) or
        the trigger keyword absent, an ordinary @Neura question never spawns
        suggested to-dos.
        """
        if not settings.TODO_CAPTURE_ENABLED:
            return False
        trigger = settings.TODO_CAPTURE_TRIGGER.strip().lower()
        return bool(trigger) and trigger in text.lower()

    async def _maybe_capture(
        self,
        event: NormalizedEvent,
        context: dict[str, Any],
        settings: Settings,
    ) -> None:
        """Run the to-do capture branch when triggered (best-effort, isolated).

        Requires ``todo_repo`` + ``user_identity_link_repo`` in context. Any
        exception is logged and swallowed — capture must never break the answer
        path. The thread root ts (``thread_ts``, falling back to the message
        ``ts``) and the mention author (``user``) seed the capture.
        """
        payload = event.payload
        text = str(payload.get("text") or "")
        if not self._capture_requested(text, settings):
            return

        slack_client = context.get("slack_client")
        todo_repo = context.get("todo_repo")
        identity_repo = context.get("user_identity_link_repo")
        channel = str(payload.get("channel") or "")
        thread_ts = str(payload.get("thread_ts") or payload.get("ts") or "")
        if not (slack_client and todo_repo and identity_repo and channel and thread_ts):
            logger.info("slack_mention.capture_skipped_missing_deps", channel=channel)
            return

        from neura.slack.todo_capture import TodoCaptureService

        try:
            outcome = await TodoCaptureService(
                slack_client=slack_client,
                todo_repo=todo_repo,
                identity_repo=identity_repo,
            ).capture_from_thread(
                channel=channel,
                thread_ts=thread_ts,
                fallback_slack_user=str(payload.get("user") or ""),
            )
            logger.info("slack_mention.capture_done", channel=channel, summary=outcome.summary)
        except Exception:
            logger.warning("slack_mention.capture_failed", channel=channel, exc_info=True)

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        """Delegate the mention to the OpenRouter-backed Slack chat harness."""
        start = time.monotonic()
        payload = event.payload
        channel = payload.get("channel", "")

        logger.info(
            "slack_mention.start",
            channel=channel,
            **content_log_fields(payload.get("text")),
        )

        await self._maybe_capture(event, context, self._resolve_settings())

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
