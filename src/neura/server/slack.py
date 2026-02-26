"""Slack Bolt app creation, FastAPI mount, and Socket Mode support.

Creates a Slack Bolt async app that handles events. Supports two modes:
- **HTTP mode**: Mounts a POST /slack/events endpoint on the FastAPI app.
  Requires a public HTTPS URL that Slack can reach.
- **Socket Mode**: Connects outbound to Slack via WebSocket.
  No public URL needed — just an App-Level Token (xapp-...).
"""

from __future__ import annotations

import asyncio

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from slack_bolt.adapter.fastapi.async_handler import AsyncSlackRequestHandler
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp

import structlog

from neura.flows.base import NormalizedEvent
from neura.server.adapters.slack import parse_slack_event

logger = structlog.get_logger(__name__)

# Module-level reference so tests can inspect/mock
_bolt_app: AsyncApp | None = None
_socket_handler: AsyncSocketModeHandler | None = None


def create_slack_bolt_app(
    bot_token: str,
    signing_secret: str,
    event_callback: object | None = None,
) -> AsyncApp:
    """Create and configure a Slack Bolt async app.

    Args:
        bot_token: The Slack bot token (xoxb-...).
        signing_secret: The Slack signing secret for request verification.
        event_callback: Optional async callable invoked with (NormalizedEvent, dict)
                        for each app_mention event. If None, events are logged only.

    Returns:
        A configured AsyncApp instance.
    """
    global _bolt_app

    bolt = AsyncApp(
        token=bot_token,
        signing_secret=signing_secret,
    )

    @bolt.event("app_mention")
    async def handle_app_mention(event: dict, say: object) -> None:
        """Handle @Neura mentions."""
        normalized: NormalizedEvent = parse_slack_event(event)
        logger.info(
            "slack.app_mention",
            channel=normalized.payload.get("channel"),
            user=normalized.payload.get("user"),
            text=normalized.payload.get("text", "")[:100],
        )
        if event_callback is not None:
            await event_callback(normalized, {"say": say})  # type: ignore[misc]

    _bolt_app = bolt
    return bolt


def mount_slack(app: FastAPI, bolt: AsyncApp) -> None:
    """Mount Slack Bolt endpoints onto the FastAPI application (HTTP mode).

    Adds a POST /slack/events endpoint that delegates to Bolt's
    request handler for signature verification, URL challenges, and
    event dispatch.

    Args:
        app: The FastAPI application to mount onto.
        bolt: The configured Slack Bolt async app.
    """
    handler = AsyncSlackRequestHandler(bolt)

    @app.post("/slack/events")
    async def slack_events(request: Request) -> JSONResponse:
        """Slack Events API endpoint — handled by Bolt."""
        return await handler.handle(request)

    logger.info("slack.mounted", path="/slack/events")


async def start_socket_mode(bolt: AsyncApp, app_token: str) -> AsyncSocketModeHandler:
    """Start Socket Mode as a background task.

    Connects to Slack via WebSocket — no public URL required.

    Args:
        bolt: The configured Slack Bolt async app.
        app_token: The Slack App-Level Token (xapp-...).

    Returns:
        The running AsyncSocketModeHandler.
    """
    global _socket_handler

    handler = AsyncSocketModeHandler(bolt, app_token)
    asyncio.create_task(handler.start_async())  # noqa: RUF006
    _socket_handler = handler
    logger.info("slack.socket_mode_started")
    return handler
