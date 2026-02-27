"""Slack API client wrapping AsyncWebClient for common operations."""

from __future__ import annotations

from typing import Any

import structlog
from slack_sdk.web.async_client import AsyncWebClient

logger = structlog.get_logger(__name__)


class SlackClient:
    """Async wrapper around the Slack Web API for posting messages and reactions."""

    def __init__(self, token: str) -> None:
        self._client = AsyncWebClient(token=token)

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
            thread_ts=thread_ts,
        )
        logger.info(
            "slack.message_posted",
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
        )
        logger.info("slack.message_updated", channel=channel, ts=ts)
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

    async def get_channel_name(self, channel_id: str) -> str:
        """Fetch the human-readable channel name, falling back to the raw ID."""
        try:
            response = await self._client.conversations_info(channel=channel_id)
            return response["channel"]["name"]
        except Exception:
            logger.warning("slack.channel_name_fallback", channel_id=channel_id)
            return channel_id
