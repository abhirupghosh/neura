"""Slack read-only API router.

After the per-user OAuth surface was retired in favor of the org-wide
``SLACK_BOT_TOKEN`` (Infisical-sourced), the only remaining HTTP surface
is a thin ``/api/slack/channels`` endpoint backed by the workspace bot
identity. The frontend ``Available Channels`` block in settings is the
sole caller.
"""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from neura.config import get_settings
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

logger = structlog.get_logger(__name__)

slack_router = APIRouter(
    prefix="/api/slack",
    tags=["slack"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


class SlackChannelResponse(BaseModel):
    """A Slack channel returned by the channels list endpoint."""

    id: str
    name: str
    is_private: bool = False
    num_members: int = 0


@slack_router.get("/channels", response_model=list[SlackChannelResponse])
async def list_slack_channels() -> list[SlackChannelResponse]:
    """List available Slack channels using the workspace bot token."""
    settings = get_settings()
    bot_token = settings.SLACK_BOT_TOKEN
    if not bot_token:
        raise HTTPException(503, "Slack is not configured (SLACK_BOT_TOKEN missing)")

    from slack_sdk.web.async_client import AsyncWebClient

    client = AsyncWebClient(token=bot_token)

    channels: list[SlackChannelResponse] = []
    cursor: str | None = None

    try:
        while True:
            kwargs: dict[str, Any] = {
                "types": "public_channel,private_channel",
                "exclude_archived": True,
                "limit": 1000,
            }
            if cursor:
                kwargs["cursor"] = cursor

            response = await client.conversations_list(**kwargs)

            for ch in response.get("channels", []):
                channels.append(
                    SlackChannelResponse(
                        id=ch.get("id", ""),
                        name=ch.get("name", ""),
                        is_private=ch.get("is_private", False),
                        num_members=ch.get("num_members", 0),
                    )
                )

            next_cursor = response.get("response_metadata", {}).get("next_cursor", "")
            if not next_cursor:
                break
            cursor = next_cursor

    except Exception as exc:
        logger.error("slack.channels_list_failed", exc_info=True)
        raise HTTPException(502, "Failed to fetch channels from Slack") from exc

    channels.sort(key=lambda c: c.name)

    logger.info("slack.channels_listed", count=len(channels))
    return channels


__all__ = ["slack_router"]
