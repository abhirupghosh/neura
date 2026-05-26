"""Tests for ``neura.agent_orchestrator.keepalive.await_with_keepalive``.

These tests run without a Postgres pool — they exercise the helper's
cooperative-cancel + progress-tick loop directly with monkeypatched
``asyncio.sleep`` so the suite stays under a second.
"""

from __future__ import annotations

import asyncio

import pytest

from neura.agent_orchestrator.keepalive import await_with_keepalive

pytestmark = pytest.mark.asyncio


async def _wait_event(event: asyncio.Event, value: str) -> str:
    await event.wait()
    return value


class TestAwaitWithKeepalive:
    async def test_progress_emitted_until_resolved(self) -> None:
        """``send_progress`` fires monotonically while the awaitable blocks."""
        event = asyncio.Event()
        ticks: list[int] = []

        async def send_progress(n: int) -> None:
            ticks.append(n)
            if n >= 3:
                # Resolve the awaitable after 3 ticks so the test
                # finishes deterministically.
                event.set()

        result = await await_with_keepalive(
            _wait_event(event, "ok"),
            send_progress=send_progress,
            interval_seconds=0.01,
        )
        assert result == "ok"
        assert ticks[:3] == [1, 2, 3]

    async def test_zero_or_negative_interval_rejected(self) -> None:
        async def noop_progress(_: int) -> None:
            return None

        async def _trivial() -> str:
            return "x"

        coro = _trivial()
        try:
            with pytest.raises(ValueError):
                await await_with_keepalive(
                    coro,
                    send_progress=noop_progress,
                    interval_seconds=0,
                )
        finally:
            coro.close()

    async def test_is_disconnected_cancels_inner(self) -> None:
        """Returning True from is_disconnected cancels the inner awaitable."""
        event = asyncio.Event()
        disconnect_after = 2
        ticks: list[int] = []

        async def send_progress(n: int) -> None:
            ticks.append(n)

        async def is_disconnected() -> bool:
            return len(ticks) >= disconnect_after

        with pytest.raises(asyncio.CancelledError):
            await await_with_keepalive(
                _wait_event(event, "never"),
                send_progress=send_progress,
                interval_seconds=0.01,
                is_disconnected=is_disconnected,
            )

    async def test_send_progress_failure_is_swallowed(self) -> None:
        """A throwing ``send_progress`` does not abort the loop."""
        event = asyncio.Event()
        calls: list[int] = []

        async def send_progress(n: int) -> None:
            calls.append(n)
            if n == 1:
                raise RuntimeError("boom")
            if n >= 2:
                event.set()

        result = await await_with_keepalive(
            _wait_event(event, "ok"),
            send_progress=send_progress,
            interval_seconds=0.01,
        )
        assert result == "ok"
        assert calls[:2] == [1, 2]

    async def test_inner_resolves_before_first_tick(self) -> None:
        """An immediately-resolving awaitable bypasses the keep-alive loop."""

        async def immediate() -> str:
            return "fast"

        ticks: list[int] = []

        async def send_progress(n: int) -> None:
            ticks.append(n)

        result = await await_with_keepalive(
            immediate(),
            send_progress=send_progress,
            interval_seconds=10,
        )
        assert result == "fast"
        assert ticks == []
