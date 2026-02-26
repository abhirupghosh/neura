"""Server-Sent Events (SSE) helpers for real-time streaming.

Provides:
- SSEEvent — typed container for a single SSE frame
- format_sse_event() — serialises an SSEEvent to the wire format
- create_sse_stream() — async generator that yields SSE events
  from a Redis pub/sub channel with periodic heartbeats
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any

import structlog

logger = structlog.get_logger(__name__)

# Default heartbeat interval in seconds
HEARTBEAT_INTERVAL_SECONDS = 15


@dataclass
class SSEEvent:
    """A single Server-Sent Event frame.

    Attributes:
        event: The event type (e.g. ``agent_output``, ``heartbeat``).
        data: The event payload — will be JSON-serialised if not already a string.
        id: Optional event ID for client-side ``Last-Event-ID`` reconnection.
        retry: Optional reconnect interval hint in milliseconds.
    """

    event: str
    data: Any = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    retry: int | None = None


def format_sse_event(event: SSEEvent) -> str:
    """Format an :class:`SSEEvent` into the SSE wire protocol.

    Example output::

        id: abc123
        event: agent_output
        data: {"text": "hello"}

    The trailing double-newline that terminates the frame is included.
    """
    lines: list[str] = []
    if event.id:
        lines.append(f"id: {event.id}")
    if event.retry is not None:
        lines.append(f"retry: {event.retry}")
    lines.append(f"event: {event.event}")

    # Serialise data — if it is not already a string, JSON-encode it.
    payload = event.data if isinstance(event.data, str) else json.dumps(event.data)

    # SSE spec requires each line of a multi-line ``data`` field to be prefixed.
    for data_line in payload.split("\n"):
        lines.append(f"data: {data_line}")

    # Frame terminator: blank line
    lines.append("")
    lines.append("")
    return "\n".join(lines)


async def create_sse_stream(
    redis: Any,
    channel: str,
    *,
    heartbeat_interval: float = HEARTBEAT_INTERVAL_SECONDS,
) -> AsyncGenerator[str, None]:
    """Yield SSE-formatted strings from a Redis pub/sub channel.

    Emits a ``heartbeat`` event every *heartbeat_interval* seconds when no
    other messages arrive.  The generator terminates cleanly when a
    ``GeneratorExit`` or ``StopIteration`` is raised (client disconnect).

    Args:
        redis: An ``redis.asyncio.Redis`` instance.
        channel: The Redis pub/sub channel name (e.g. ``stream:<session_id>``).
        heartbeat_interval: Seconds between heartbeat events.

    Yields:
        SSE-formatted strings ready to be written to the HTTP response body.
    """
    pubsub = redis.pubsub()
    await pubsub.subscribe(channel)
    logger.info("sse.subscribed", channel=channel)

    last_event_time = time.monotonic()

    try:
        while True:
            message = await pubsub.get_message(
                ignore_subscribe_messages=True, timeout=1.0
            )

            if message is None:
                # Check if we need to send a heartbeat.
                if time.monotonic() - last_event_time >= heartbeat_interval:
                    heartbeat = SSEEvent(event="heartbeat", data="")
                    yield format_sse_event(heartbeat)
                    last_event_time = time.monotonic()
                continue

            if message["type"] != "message":
                continue

            # Try to parse the message data as JSON to extract event type.
            raw_data = (
                message["data"].decode()
                if isinstance(message["data"], bytes)
                else str(message["data"])
            )

            try:
                parsed = json.loads(raw_data)
                event_type = parsed.pop("_event", "agent_output")
                event_data = parsed
            except (json.JSONDecodeError, TypeError):
                event_type = "agent_output"
                event_data = raw_data

            sse = SSEEvent(event=event_type, data=event_data)
            yield format_sse_event(sse)
            last_event_time = time.monotonic()

    except GeneratorExit:
        logger.info("sse.client_disconnected", channel=channel)
    finally:
        await pubsub.unsubscribe(channel)
        await pubsub.close()
        await redis.aclose()
        logger.info("sse.unsubscribed", channel=channel)
