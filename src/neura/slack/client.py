"""Slack API client wrapping AsyncWebClient for common operations."""

from __future__ import annotations

from typing import Any

import structlog
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

logger = structlog.get_logger(__name__)


class SlackClient:
    """Async wrapper around the Slack Web API for posting messages and reactions."""

    def __init__(self, token: str) -> None:
        self._client = AsyncWebClient(token=token)

    @staticmethod
    def _mrkdwn_blocks(text: str) -> list[dict[str, Any]]:
        """Build Slack Block Kit section blocks from mrkdwn text.

        Slack limits section blocks to 3000 chars, so we split if needed.
        """
        max_block = 3000
        blocks: list[dict[str, Any]] = []
        while text:
            chunk, text = text[:max_block], text[max_block:]
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": chunk}})
        return blocks

    async def post_message(
        self,
        channel: str,
        text: str,
        thread_ts: str | None = None,
    ) -> dict[str, Any]:
        """Post a message to a channel, optionally in a thread."""
        response = await self._client.chat_postMessage(
            channel=channel,
            text=text,
            blocks=self._mrkdwn_blocks(text),
            thread_ts=thread_ts,
        )
        logger.info(
            "slack.message_posted",
            channel=channel,
            thread_ts=thread_ts,
            ok=response.get("ok"),
        )
        return response.data  # type: ignore[return-value]

    async def post_blocks(
        self,
        channel: str,
        text: str,
        blocks: list[dict[str, Any]],
        thread_ts: str | None = None,
    ) -> dict[str, Any]:
        """Post a pre-built Block Kit message to a channel or DM."""
        response = await self._client.chat_postMessage(
            channel=channel,
            text=text,
            blocks=blocks,
            thread_ts=thread_ts,
        )
        logger.info(
            "slack.blocks_posted",
            channel=channel,
            thread_ts=thread_ts,
            ok=response.get("ok"),
        )
        return response.data  # type: ignore[return-value]

    async def update_message(
        self,
        channel: str,
        ts: str,
        text: str,
    ) -> dict[str, Any]:
        """Update an existing message."""
        response = await self._client.chat_update(
            channel=channel,
            ts=ts,
            text=text,
            blocks=self._mrkdwn_blocks(text),
        )
        logger.info("slack.message_updated", channel=channel, ts=ts)
        return response.data  # type: ignore[return-value]

    async def lookup_user_by_email(self, email: str) -> str | None:
        """Resolve a Slack user ID for a workspace email address."""
        try:
            response = await self._client.users_lookupByEmail(email=email)
        except SlackApiError as exc:
            logger.warning(
                "slack.user_lookup_failed",
                email=email,
                error=exc.response.get("error") if exc.response is not None else None,
            )
            return None
        user = response.get("user")
        if not isinstance(user, dict):
            return None
        user_id = user.get("id")
        return str(user_id) if user_id else None

    async def open_view(self, trigger_id: str, view: dict[str, Any]) -> dict[str, Any] | None:
        """Open a Slack modal from an interactivity ``trigger_id``."""
        try:
            response = await self._client.views_open(trigger_id=trigger_id, view=view)
        except SlackApiError as exc:
            logger.warning(
                "slack.views_open_failed",
                error=exc.response.get("error") if exc.response is not None else None,
            )
            return None
        return response.data  # type: ignore[return-value]

    async def open_dm(self, user_id: str) -> str | None:
        """Open or reuse a DM channel for a Slack user."""
        try:
            response = await self._client.conversations_open(users=user_id)
        except SlackApiError as exc:
            logger.warning(
                "slack.dm_open_failed",
                user_id=user_id,
                error=exc.response.get("error") if exc.response is not None else None,
            )
            return None
        channel = response.get("channel")
        if not isinstance(channel, dict):
            return None
        channel_id = channel.get("id")
        return str(channel_id) if channel_id else None

    async def conversations_list(self, **kwargs: Any) -> dict[str, Any]:
        """List Slack conversations visible to the bot token."""
        response = await self._client.conversations_list(**kwargs)
        return response.data  # type: ignore[return-value]

    async def add_reaction(
        self,
        channel: str,
        timestamp: str,
        name: str,
    ) -> dict[str, Any]:
        """Add an emoji reaction to a message."""
        response = await self._client.reactions_add(
            channel=channel,
            timestamp=timestamp,
            name=name,
        )
        logger.info("slack.reaction_added", channel=channel, emoji=name)
        return response.data  # type: ignore[return-value]

    async def get_thread_replies(
        self,
        channel: str,
        thread_ts: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Fetch a thread's messages, simplified and ordered oldest-first.

        Requires the bot to hold the conversation history read scope for the
        channel type: ``channels:history`` for public channels, ``groups:history``
        for private channels, ``im:history`` for DMs, and ``mpim:history`` for
        group DMs. Without the right scope Slack returns ``missing_scope`` and we
        degrade gracefully by returning an empty list.
        """
        try:
            response = await self._client.conversations_replies(
                channel=channel,
                ts=thread_ts,
                limit=limit,
            )
            raw_messages = response.get("messages") or []
        except SlackApiError as exc:
            logger.warning(
                "slack.thread_replies_failed",
                channel=channel,
                thread_ts=thread_ts,
                error=exc.response.get("error") if exc.response is not None else None,
            )
            return []
        except Exception:
            logger.warning(
                "slack.thread_replies_failed",
                channel=channel,
                thread_ts=thread_ts,
                exc_info=True,
            )
            return []

        simplified: list[dict[str, Any]] = []
        for message in raw_messages:
            if not isinstance(message, dict):
                continue
            simplified.append(
                {
                    "user": str(message.get("user") or ""),
                    "text": str(message.get("text") or ""),
                    "ts": str(message.get("ts") or ""),
                    "bot_id": message.get("bot_id"),
                }
            )
        simplified.sort(key=lambda m: m["ts"])
        return simplified

    async def get_channel_name(self, channel_id: str) -> str:
        """Fetch the human-readable channel name, falling back to the raw ID."""
        try:
            response = await self._client.conversations_info(channel=channel_id)
            return response["channel"]["name"]
        except Exception:
            logger.warning("slack.channel_name_fallback", channel_id=channel_id)
            return channel_id
