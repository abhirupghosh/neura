"""Slack Mention flow — handles @Neura mentions via streaming agent."""

from __future__ import annotations

import contextlib
import time
from typing import Any

import structlog

from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition, FlowResult

logger = structlog.get_logger(__name__)

# Default agent and working directory
_DEFAULT_AGENT = "neura"
_DEFAULT_WORK_DIR = "/tmp/neura-work"


class SlackMentionFlow(FlowDefinition):
    """Flow that handles @Neura mentions in Slack via streaming agent."""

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
        """Execute the Slack mention flow with streaming agent output."""
        from pathlib import Path

        from neura.slack.renderer import SlackMessageRenderer

        start = time.monotonic()
        payload = event.payload
        text = payload.get("text", "")
        channel = payload.get("channel", "")
        slack_user_id = payload.get("user", "")
        ts = payload.get("ts", "")
        thread_ts = payload.get("thread_ts") or ts

        logger.info(
            "slack_mention.start",
            channel=channel,
            text=text[:100],
        )

        slack_client = context.get("slack_client")
        lifecycle_manager = context.get("lifecycle_manager")
        conversation_repo = context.get("conversation_repo")

        if slack_client and conversation_repo:
            from neura.slack.chat_harness import SlackChatHarness

            return await SlackChatHarness(
                slack_client=slack_client,
                conversation_repo=conversation_repo,
                project_integration_repo=context.get("project_integration_repo"),
                artifact_repo=context.get("artifact_repo"),
                mcp_manager=context.get("mcp_manager"),
                llm_usage_repo=context.get("llm_usage_repo"),
                graph_grounding_service=context.get("graph_grounding_service"),
                user_slack_tokens_repo=context.get("user_slack_tokens_repo"),
                user_repo=context.get("user_repo"),
            ).run(payload)

        # Fallback: if no lifecycle manager, post a simple message
        if not lifecycle_manager or not slack_client:
            elapsed = time.monotonic() - start
            if slack_client:
                try:
                    await slack_client.post_message(
                        channel=channel,
                        text="Agent system not available. Please try again later.",
                        thread_ts=thread_ts,
                    )
                except Exception as exc:
                    logger.error("slack_mention.fallback_failed", error=str(exc))
            return FlowResult(
                success=False,
                output="",
                duration_seconds=elapsed,
                error="Lifecycle manager or Slack client not available",
            )

        # Resolve human-readable channel name for persistence
        channel_name = await slack_client.get_channel_name(channel)

        # Create renderer for streaming output
        renderer = SlackMessageRenderer(
            slack_client=slack_client,
            channel=channel,
            thread_ts=thread_ts,
        )

        work_dir = Path(context.get("work_dir", _DEFAULT_WORK_DIR))
        work_dir.mkdir(parents=True, exist_ok=True)

        # Resolve Slack user to Neura email once (used in both success/error paths)
        neura_email = None
        try:
            from neura.slack.thread_store import resolve_slack_user

            neura_email = await resolve_slack_user(slack_user_id)
        except Exception:
            pass

        # Resolve the triggering user's Linear OAuth token for MCP injection
        linear_token: str | None = None
        try:
            from neura.auth.resolve_user import resolve_neura_user_id

            user_id = await resolve_neura_user_id(
                slack_user_id=slack_user_id,
                user_slack_tokens_repo=context.get("user_slack_tokens_repo"),
            )
            token_mgr = context.get("linear_token_manager")
            if user_id and token_mgr:
                linear_token = await token_mgr.get_valid_token(user_id)
        except Exception:
            pass  # Fall back to workspace/env token

        try:
            agent_id, result = await lifecycle_manager.spawn_streaming(
                _DEFAULT_AGENT, text, work_dir, renderer, linear_token=linear_token
            )

            elapsed = time.monotonic() - start
            logger.info(
                "slack_mention.complete",
                agent_id=agent_id,
                duration=elapsed,
                success=result.success,
            )

            # Persist interaction to thread store
            try:
                from neura.slack.thread_store import record_interaction

                record_interaction(
                    thread_ts=thread_ts,
                    channel_id=channel,
                    channel_name=channel_name,
                    slack_user_id=slack_user_id,
                    user_text=text,
                    neura_response=result.output,
                    success=result.success,
                    neura_user_email=neura_email,
                )
            except Exception as persist_exc:
                logger.error("slack_mention.persist_failed", error=str(persist_exc))

            return FlowResult(
                success=result.success,
                output=result.output,
                duration_seconds=elapsed,
                error=result.error,
            )

        except Exception as exc:
            elapsed = time.monotonic() - start
            logger.error("slack_mention.agent_failed", error=str(exc))
            with contextlib.suppress(Exception):
                await renderer.on_error(f"Agent error: {exc}")

            # Persist failed interaction to thread store
            try:
                from neura.slack.thread_store import record_interaction

                record_interaction(
                    thread_ts=thread_ts,
                    channel_id=channel,
                    channel_name=channel_name,
                    slack_user_id=slack_user_id,
                    user_text=text,
                    neura_response=str(exc),
                    success=False,
                    neura_user_email=neura_email,
                )
            except Exception as persist_exc:
                logger.error("slack_mention.persist_failed", error=str(persist_exc))

            return FlowResult(
                success=False,
                output="",
                duration_seconds=elapsed,
                error=str(exc),
            )
