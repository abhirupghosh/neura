"""Bridge Slack events into the persisted Neura chat harness."""

from __future__ import annotations

import time
from typing import Any

import structlog

from neura.agents.chat_agent import ChatAgent
from neura.agents.openrouter_chat import (
    DoneEvent,
    ErrorEvent,
    MessageCreatedEvent,
    MessageDeltaEvent,
)
from neura.flows.base import FlowResult
from neura.server.api_chats import (
    DEFAULT_REASONING_EFFORT,
    SLACK_DEFAULT_CHAT_MODEL,
)

logger = structlog.get_logger(__name__)


def slack_legacy_session_id(channel: str, thread_ts: str) -> str:
    """Return the stable conversation key for a Slack thread."""
    return f"slack:{channel}:{thread_ts}"


def clean_slack_prompt(text: str, *, bot_user_id: str = "") -> str:
    """Remove a leading bot mention from Slack text."""
    cleaned = text.strip()
    if bot_user_id:
        mention = f"<@{bot_user_id}>"
        if cleaned.startswith(mention):
            cleaned = cleaned[len(mention) :].strip()
    return cleaned


class SlackChatHarness:
    """Runs Slack mentions/replies through the same agent used by Neura Chat."""

    def __init__(
        self,
        *,
        slack_client: Any,
        conversation_repo: Any,
        project_integration_repo: Any | None = None,
        artifact_repo: Any | None = None,
        mcp_manager: Any | None = None,
        llm_usage_repo: Any | None = None,
        graph_grounding_service: Any | None = None,
        user_repo: Any | None = None,
    ) -> None:
        self._slack_client = slack_client
        self._conversation_repo = conversation_repo
        self._project_integration_repo = project_integration_repo
        self._artifact_repo = artifact_repo
        self._mcp_manager = mcp_manager
        self._llm_usage_repo = llm_usage_repo
        self._graph_grounding_service = graph_grounding_service
        self._user_repo = user_repo

    async def run(self, payload: dict[str, Any]) -> FlowResult:
        """Run one Slack message through ChatAgent and render the answer."""
        start = time.monotonic()
        channel = str(payload.get("channel") or "")
        slack_user_id = str(payload.get("user") or "")
        ts = str(payload.get("ts") or "")
        thread_ts = str(payload.get("thread_ts") or ts)
        bot_user_id = str(payload.get("bot_user_id") or "")
        text = clean_slack_prompt(str(payload.get("text") or ""), bot_user_id=bot_user_id)

        if not channel or not thread_ts:
            return FlowResult(False, "", time.monotonic() - start, "Slack channel/thread missing")
        if not text:
            return FlowResult(False, "", time.monotonic() - start, "Slack message was empty")

        user_id = await self._resolve_user_id(slack_user_id)
        if user_id is None:
            await self._slack_client.post_message(
                channel=channel,
                thread_ts=thread_ts,
                text=(
                    "I can read this thread, but I cannot answer with user-specific "
                    "Neura context until this Slack user is connected to a Neura account."
                ),
            )
            return FlowResult(False, "", time.monotonic() - start, "Slack user is not connected")

        conversation = await self._ensure_conversation(
            channel=channel,
            thread_ts=thread_ts,
            slack_user_id=slack_user_id,
            user_id=user_id,
        )
        await self._backfill_thread_history(
            conversation_id=int(conversation["id"]),
            channel=channel,
            thread_ts=thread_ts,
            current_ts=ts,
            bot_user_id=bot_user_id,
        )
        model, reasoning_effort = await self._model_reasoning_for_user(user_id)
        agent = ChatAgent(
            conversation_repo=self._conversation_repo,
            project_integration_repo=self._project_integration_repo,
            artifact_repo=self._artifact_repo,
            mcp_manager=self._mcp_manager,
            llm_usage_repo=self._llm_usage_repo,
            graph_grounding_service=self._graph_grounding_service,
        )

        response_ts: str | None = None
        assistant_message_id: int | None = None
        content_parts: list[str] = []
        error: str | None = None
        async for event in agent.run_chat_turn(
            conversation_id=int(conversation["id"]),
            user_message=text,
            user_id=user_id,
            model=model,
            reasoning_effort=reasoning_effort,
        ):
            if isinstance(event, MessageCreatedEvent):
                assistant_message_id = int(event.message_id) if event.message_id.isdigit() else None
                posted = await self._slack_client.post_message(
                    channel=channel,
                    thread_ts=thread_ts,
                    text="Thinking...",
                )
                response_ts = posted.get("ts")
            elif isinstance(event, MessageDeltaEvent):
                content_parts.append(event.delta)
            elif isinstance(event, ErrorEvent):
                error = event.message
                await self._update_or_post(
                    channel,
                    thread_ts,
                    response_ts,
                    f"Error: {event.message}",
                )
            elif isinstance(event, DoneEvent):
                assistant_message_id = int(event.message_id) if event.message_id.isdigit() else None
                final = "".join(content_parts).strip() or "Done."
                await self._update_or_post(channel, thread_ts, response_ts, final)

        if assistant_message_id is not None and response_ts:
            await self._conversation_repo.update_message(
                assistant_message_id,
                slack_channel=channel,
                slack_message_ts=response_ts,
                slack_thread_ts=thread_ts,
            )

        output = "".join(content_parts).strip()
        success = error is None
        await self._record_thread(
            thread_ts=thread_ts,
            channel=channel,
            slack_user_id=slack_user_id,
            user_text=text,
            output=output or error or "",
            success=success,
        )
        return FlowResult(success, output, time.monotonic() - start, error)

    async def _resolve_user_id(self, slack_user_id: str) -> str | None:
        if not slack_user_id:
            return None
        if self._user_repo is None:
            return None
        try:
            from neura.slack.thread_store import resolve_slack_user

            email = await resolve_slack_user(slack_user_id)
            if email:
                user = await self._user_repo.get_by_email(email)
                if user:
                    return user.id if hasattr(user, "id") else user.get("id")
        except Exception:
            logger.warning("slack_chat.email_user_resolution_failed", exc_info=True)
        return None

    async def _ensure_conversation(
        self,
        *,
        channel: str,
        thread_ts: str,
        slack_user_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        legacy_session_id = slack_legacy_session_id(channel, thread_ts)
        existing = await self._conversation_repo.get_by_legacy_session_id(legacy_session_id)
        if existing:
            return existing
        channel_name = channel
        try:
            channel_name = await self._slack_client.get_channel_name(channel)
        except Exception:
            logger.debug("slack_chat.channel_name_failed", channel=channel, exc_info=True)
        return await self._conversation_repo.create(
            user_id=user_id,
            project_id=None,
            title=f"Slack {channel_name} {slack_user_id}".strip()[:255],
            legacy_session_id=legacy_session_id,
        )

    async def _backfill_thread_history(
        self,
        *,
        conversation_id: int,
        channel: str,
        thread_ts: str,
        current_ts: str,
        bot_user_id: str,
    ) -> None:
        """Backfill prior human thread messages into the conversation as context.

        Fetches the Slack thread, then appends any human messages we have not
        already persisted as ``user`` rows so the agent reads them as history.
        The current triggering message is skipped (the agent appends it itself)
        and Neura's own bot messages are never re-inserted. Idempotent: the
        ts-dedup guarantees a repeated mention does not duplicate rows. Any
        Slack/history failure is swallowed so it never blocks answering.
        """
        try:
            replies = await self._slack_client.get_thread_replies(channel, thread_ts)
            if not replies:
                return

            existing = await self._conversation_repo.list_messages(conversation_id)
            known_ts = {
                str(message.get("slack_message_ts"))
                for message in existing
                if message.get("slack_message_ts")
            }

            for reply in replies:
                reply_ts = str(reply.get("ts") or "")
                text = str(reply.get("text") or "").strip()
                if not reply_ts or not text:
                    continue
                if reply_ts == current_ts:
                    # The agent's run_chat_turn appends the triggering message.
                    continue
                if reply_ts in known_ts:
                    continue
                if self._is_neura_message(reply, bot_user_id=bot_user_id):
                    continue
                await self._conversation_repo.append_message(
                    conversation_id=conversation_id,
                    role="user",
                    content=text,
                    slack_channel=channel,
                    slack_message_ts=reply_ts,
                    slack_thread_ts=thread_ts,
                )
                known_ts.add(reply_ts)
        except Exception:
            logger.warning(
                "slack_chat.thread_backfill_failed",
                channel=channel,
                thread_ts=thread_ts,
                exc_info=True,
            )

    @staticmethod
    def _is_neura_message(reply: dict[str, Any], *, bot_user_id: str) -> bool:
        """Return True if the reply was authored by Neura (a bot message)."""
        if reply.get("bot_id"):
            return True
        return bool(bot_user_id) and str(reply.get("user") or "") == bot_user_id

    async def _model_reasoning_for_user(self, user_id: str) -> tuple[str, str]:
        if self._user_repo is None:
            return SLACK_DEFAULT_CHAT_MODEL, DEFAULT_REASONING_EFFORT
        try:
            prefs = await self._user_repo.get_model_reasoning_prefs(user_id)
        except Exception:
            logger.warning(
                "slack_chat.model_reasoning_prefs_failed",
                user_id=user_id,
                exc_info=True,
            )
            return SLACK_DEFAULT_CHAT_MODEL, DEFAULT_REASONING_EFFORT
        reasoning_by_model = prefs.get("reasoning_by_model", {})
        if not isinstance(reasoning_by_model, dict):
            reasoning_by_model = {}
        model = str(prefs.get("default_model") or SLACK_DEFAULT_CHAT_MODEL)
        return model, str(reasoning_by_model.get(model) or DEFAULT_REASONING_EFFORT)

    async def _update_or_post(
        self,
        channel: str,
        thread_ts: str,
        response_ts: str | None,
        text: str,
    ) -> None:
        from neura.slack.markdown import md_to_slack

        rendered = md_to_slack(text)
        if response_ts:
            await self._slack_client.update_message(channel=channel, ts=response_ts, text=rendered)
        else:
            await self._slack_client.post_message(
                channel=channel,
                thread_ts=thread_ts,
                text=rendered,
            )

    async def _record_thread(
        self,
        *,
        thread_ts: str,
        channel: str,
        slack_user_id: str,
        user_text: str,
        output: str,
        success: bool,
    ) -> None:
        try:
            from neura.slack.thread_store import record_interaction, resolve_slack_user

            record_interaction(
                thread_ts=thread_ts,
                channel_id=channel,
                channel_name=await self._slack_client.get_channel_name(channel),
                slack_user_id=slack_user_id,
                user_text=user_text,
                neura_response=output,
                success=success,
                neura_user_email=await resolve_slack_user(slack_user_id),
            )
        except Exception:
            logger.warning("slack_chat.thread_record_failed", thread_ts=thread_ts, exc_info=True)
