"""Slack Bolt app creation, FastAPI mount, and Socket Mode support.

Creates a Slack Bolt async app that handles events. Supports two modes:
- **HTTP mode**: Mounts a POST /slack/events endpoint on the FastAPI app.
  Requires a public HTTPS URL that Slack can reach.
- **Socket Mode**: Connects outbound to Slack via WebSocket.
  No public URL needed — just an App-Level Token (xapp-...).
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from slack_bolt.adapter.fastapi.async_handler import AsyncSlackRequestHandler
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp

from neura.flows.base import NormalizedEvent
from neura.server.adapters.slack import parse_neura_slash_command, parse_slack_event

logger = structlog.get_logger(__name__)

# Module-level reference so tests can inspect/mock
_bolt_app: AsyncApp | None = None
_socket_handler: AsyncSocketModeHandler | None = None
_socket_task: asyncio.Task[None] | None = None
_socket_watchdog_task: asyncio.Task[None] | None = None
_SOCKET_MODE_WATCHDOG_INTERVAL_SECONDS = 30.0


def create_slack_bolt_app(
    bot_token: str,
    signing_secret: str,
    event_callback: object | None = None,
    reaction_callback: object | None = None,
    command_callback: object | None = None,
) -> AsyncApp:
    """Create and configure a Slack Bolt async app.

    Args:
        bot_token: The Slack bot token (xoxb-...).
        signing_secret: The Slack signing secret for request verification.
        event_callback: Optional async callable invoked with (NormalizedEvent, dict)
                        for each app_mention event. If None, events are logged only.
        reaction_callback: Optional async callable invoked with raw Slack reaction events.
        command_callback: Optional async callable invoked with (NormalizedEvent, dict)
                          for each /neura slash command.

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

    @bolt.event("message")
    async def handle_message(event: dict, say: object) -> None:
        """Handle DMs and thread replies where Neura previously participated."""
        # Skip bot messages and system subtypes to prevent infinite loops.
        # Only block known bot/system subtypes — user subtypes like file_share
        # and thread_broadcast are allowed through.
        skip_subtypes = {"bot_message", "message_deleted", "channel_join", "channel_leave"}
        if event.get("bot_id") or event.get("subtype") in skip_subtypes:
            return

        channel_type = event.get("channel_type", "")
        thread_ts = event.get("thread_ts")
        ts = event.get("ts", "")

        # DMs (im channel) — treat like a mention
        if channel_type == "im":
            normalized = parse_slack_event(event, is_dm=True)
            logger.info(
                "slack.direct_message",
                channel=normalized.payload.get("channel"),
                user=normalized.payload.get("user"),
                text=normalized.payload.get("text", "")[:100],
            )
            if event_callback is not None:
                await event_callback(normalized, {"say": say})  # type: ignore[misc]
            return

        # Group DMs include Neura by definition when delivered to the bot.
        # Ingest them, but do not force a response unless a flow chooses to match.
        if channel_type == "mpim":
            normalized = parse_slack_event(event, is_group_chat=True)
            logger.info(
                "slack.group_message",
                channel=normalized.payload.get("channel"),
                user=normalized.payload.get("user"),
                text=normalized.payload.get("text", "")[:100],
            )
            if event_callback is not None:
                await event_callback(normalized, {"say": say})  # type: ignore[misc]
            return

        # Only handle thread replies (not top-level channel messages)
        if not thread_ts or thread_ts == ts:
            return

        # Only respond in threads Neura has participated in
        from neura.slack.thread_store import get_thread

        if get_thread(thread_ts) is None:
            return

        normalized = parse_slack_event(event)
        logger.info(
            "slack.thread_reply",
            channel=normalized.payload.get("channel"),
            user=normalized.payload.get("user"),
            thread_ts=thread_ts,
        )
        if event_callback is not None:
            await event_callback(normalized, {"say": say})  # type: ignore[misc]

    @bolt.event("reaction_added")
    async def handle_reaction_added(event: dict) -> None:
        """Handle thumbs feedback reactions on Neura Slack responses."""
        reaction = str(event.get("reaction") or "")
        item = event.get("item") if isinstance(event.get("item"), dict) else {}
        logger.info(
            "slack.reaction_added_event",
            reaction=reaction,
            channel=item.get("channel") if isinstance(item, dict) else None,
            ts=item.get("ts") if isinstance(item, dict) else None,
        )
        if reaction_callback is not None:
            await reaction_callback(event, {"action": "reaction_added"})  # type: ignore[misc]

    @bolt.command("/neura")
    async def handle_neura_slash_command(
        ack: Any,
        command: dict[str, Any],
        respond: Any,
    ) -> None:
        """Handle /neura commands through the unified control flow."""
        await ack()
        normalized = parse_neura_slash_command(command)
        logger.info(
            "slack.neura_slash_command",
            channel=normalized.payload.get("channel"),
            user=normalized.payload.get("user"),
            command=normalized.payload.get("command"),
        )
        callback = command_callback or event_callback
        if callback is not None:
            await callback(normalized, {"respond": respond})  # type: ignore[misc]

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


async def start_socket_mode(
    bolt: AsyncApp,
    app_token: str,
    *,
    watchdog_interval_seconds: float = _SOCKET_MODE_WATCHDOG_INTERVAL_SECONDS,
) -> AsyncSocketModeHandler:
    """Start Socket Mode as a background task.

    Connects to Slack via WebSocket — no public URL required.

    Args:
        bolt: The configured Slack Bolt async app.
        app_token: The Slack App-Level Token (xapp-...).

    Returns:
        The running AsyncSocketModeHandler.
    """
    global _socket_handler, _socket_task, _socket_watchdog_task

    handler = AsyncSocketModeHandler(bolt, app_token)
    handler.client.on_close_listeners.append(_log_socket_close)
    handler.client.on_error_listeners.append(_log_socket_error)

    _socket_task = asyncio.create_task(
        _run_socket_mode(handler),
        name="slack-socket-mode",
    )
    _socket_task.add_done_callback(_log_socket_task_result)

    _socket_watchdog_task = asyncio.create_task(
        _watch_socket_mode(handler, watchdog_interval_seconds),
        name="slack-socket-watchdog",
    )
    _socket_watchdog_task.add_done_callback(_log_socket_task_result)

    _socket_handler = handler
    logger.info("slack.socket_mode_task_started")
    return handler


async def stop_socket_mode() -> None:
    """Stop the Socket Mode handler and supervisor tasks."""
    global _socket_handler, _socket_task, _socket_watchdog_task

    tasks = [task for task in (_socket_watchdog_task, _socket_task) if task is not None]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)

    if _socket_handler is not None:
        with contextlib.suppress(Exception):
            await _socket_handler.close_async()

    _socket_handler = None
    _socket_task = None
    _socket_watchdog_task = None
    logger.info("slack.socket_mode_stopped")


async def _run_socket_mode(handler: AsyncSocketModeHandler) -> None:
    logger.info("slack.socket_mode_connecting")
    await handler.start_async()
    logger.warning("slack.socket_mode_start_returned")


async def _watch_socket_mode(
    handler: AsyncSocketModeHandler,
    interval_seconds: float,
) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            connected = await handler.client.is_connected()
        except Exception:
            logger.warning("slack.socket_mode_health_check_failed", exc_info=True)
            continue

        logger.info("slack.socket_mode_health", connected=connected)
        if connected:
            continue

        try:
            logger.warning("slack.socket_mode_reconnecting", reason="watchdog_not_connected")
            await handler.client.connect_to_new_endpoint(force=True)
        except Exception:
            logger.warning("slack.socket_mode_reconnect_failed", exc_info=True)


async def _log_socket_close(message: Any) -> None:
    logger.warning(
        "slack.socket_mode_closed",
        message_type=str(getattr(message, "type", "")),
        extra=str(getattr(message, "extra", ""))[:200],
    )


async def _log_socket_error(message: Any) -> None:
    logger.error(
        "slack.socket_mode_error",
        message_type=str(getattr(message, "type", "")),
        extra=str(getattr(message, "extra", ""))[:200],
    )


def _log_socket_task_result(task: asyncio.Task[None]) -> None:
    if task.cancelled():
        logger.info("slack.socket_mode_task_cancelled", task=task.get_name())
        return

    exc = task.exception()
    if exc is not None:
        logger.error(
            "slack.socket_mode_task_failed",
            task=task.get_name(),
            error=str(exc),
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        return

    logger.warning("slack.socket_mode_task_completed", task=task.get_name())
