"""Streamable-HTTP keep-alive helper for long-running MCP tools.

ADR-0018 §Decision 1 + §Implementation outline. The hosted
``/mcp/agent-orchestrator`` server uses this helper to drape periodic
MCP progress notifications over an awaitable that may block
indefinitely (today: ``ask_user_question``). The notifications keep
Cloudflare and Railway from severing the idle HTTP chunked response
mid-wait; the agent's MCP client interprets them as "still working".

Cancellation
------------
On each tick, the helper polls the optional ``is_disconnected``
predicate. If it ever returns ``True``, the wrapped awaitable is
cancelled and the helper raises :class:`asyncio.CancelledError` so
callers can record the disconnect (e.g. mark the
``ticket_question`` row released with
``released_reason='client_disconnect'``) before the exception bubbles
out of the tool.

Cadence
-------
Defaults to ``MCP_KEEPALIVE_INTERVAL_SECONDS=30``. Callers read the
env var themselves and pass an explicit ``interval_seconds`` so the
helper stays test-friendly (no global state).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import TypeVar

import structlog

logger = structlog.get_logger(__name__)

T = TypeVar("T")


DEFAULT_KEEPALIVE_INTERVAL_SECONDS: float = 30.0
"""Fallback cadence when ``MCP_KEEPALIVE_INTERVAL_SECONDS`` is unset."""


async def await_with_keepalive(  # noqa: UP047 — generic over T via TypeVar
    awaitable: Awaitable[T],
    *,
    send_progress: Callable[[int], Awaitable[None]],
    interval_seconds: float,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
) -> T:
    """Run ``awaitable`` while emitting a progress tick every ``interval_seconds``.

    The helper drives two cooperative loops:

    1. The wrapped ``awaitable`` runs in a dedicated task. When it
       resolves, the helper cancels the keep-alive loop and returns
       its result (or re-raises its exception).
    2. The keep-alive loop sleeps ``interval_seconds`` between calls
       to ``send_progress(n)`` with monotonically increasing ``n``.
       On each tick, if ``is_disconnected`` is provided AND returns
       ``True``, the awaitable task is cancelled and the helper
       raises :class:`asyncio.CancelledError`.

    ``send_progress`` failures are logged but never abort the loop —
    a single missed progress notification should not kill an
    in-flight question.
    """
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be > 0")

    inner_task: asyncio.Task[T] = asyncio.ensure_future(awaitable)

    async def _keepalive_loop() -> None:
        tick = 0
        try:
            while True:
                await asyncio.sleep(interval_seconds)
                tick += 1
                if is_disconnected is not None:
                    try:
                        disconnected = await is_disconnected()
                    except Exception as exc:  # noqa: BLE001 — best-effort check
                        logger.warning(
                            "keepalive.disconnect_check_failed",
                            error=f"{type(exc).__name__}: {exc}",
                        )
                        disconnected = False
                    if disconnected:
                        logger.info("keepalive.client_disconnected", tick=tick)
                        if not inner_task.done():
                            inner_task.cancel()
                        return
                try:
                    await send_progress(tick)
                except Exception as exc:  # noqa: BLE001 — never let progress kill us
                    logger.warning(
                        "keepalive.send_progress_failed",
                        tick=tick,
                        error=f"{type(exc).__name__}: {exc}",
                    )
        except asyncio.CancelledError:
            # Normal shutdown path — the inner awaitable resolved.
            raise

    ka_task: asyncio.Task[None] = asyncio.ensure_future(_keepalive_loop())

    try:
        result = await inner_task
        return result
    except asyncio.CancelledError:
        # Either the keep-alive cancelled us (client disconnect) or the
        # caller cancelled us. Re-raise so the calling tool can record
        # the disconnect on the ticket_question row.
        raise
    finally:
        if not ka_task.done():
            ka_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await ka_task


__all__ = [
    "DEFAULT_KEEPALIVE_INTERVAL_SECONDS",
    "await_with_keepalive",
]
