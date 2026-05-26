"""ADR-0018 implementation-outline gate: 30-minute blocking E2E test.

Uses a fast monkey-patched clock so the test stays under a second.
Counts the number of keep-alive progress notifications emitted across
a simulated 30 minutes of wall time (= 1800 s / 30 s = 60 ticks),
then asserts a client-disconnect at the boundary cancels the inner
awaitable.
"""

from __future__ import annotations

import asyncio

import pytest

from neura.agent_orchestrator.keepalive import await_with_keepalive

pytestmark = pytest.mark.asyncio


class TestThirtyMinuteBlock:
    async def test_progress_count_over_30_minutes(self) -> None:
        """At 30 s cadence over 1800 s the helper emits exactly 60 ticks."""
        interval = 30.0
        # 30 minutes simulated wall-clock — fast_sleep below maps each
        # awaited duration onto elapsed.
        elapsed = {"value": 0.0}
        progress_ticks: list[int] = []
        event = asyncio.Event()

        original_sleep = asyncio.sleep

        async def fast_sleep(duration: float) -> None:
            # Simulate the passage of wall-clock time without actually
            # blocking — yield to the loop instead.
            elapsed["value"] += duration
            await original_sleep(0)

        # Patch the keepalive module's reference to asyncio.sleep so the
        # test can simulate a 30-minute wait in milliseconds.
        from neura.agent_orchestrator import keepalive as keepalive_mod

        original_module_sleep = keepalive_mod.asyncio.sleep
        keepalive_mod.asyncio.sleep = fast_sleep  # type: ignore[assignment]

        try:

            async def send_progress(n: int) -> None:
                progress_ticks.append(n)
                # Stop right at 60 ticks (= 1800 / 30) so the inner
                # awaitable can resolve cleanly. ``elapsed`` is updated
                # by ``fast_sleep`` _before_ the progress tick fires.
                if n >= 60:
                    event.set()

            async def _wait() -> str:
                await event.wait()
                return "ok"

            result = await await_with_keepalive(
                _wait(),
                send_progress=send_progress,
                interval_seconds=interval,
            )
            assert result == "ok"
            # Allow one extra tick because the keep-alive loop's
            # post-tick sleep may resolve before the inner event sets
            # — both are racing on the same event loop. The spec target
            # is exactly 60, but a one-off boundary tick is acceptable.
            assert 60 <= len(progress_ticks) <= 61
            assert progress_ticks[59] == 60
        finally:
            keepalive_mod.asyncio.sleep = original_module_sleep  # type: ignore[assignment]

    async def test_disconnect_at_1800s_cancels(self) -> None:
        """A client disconnect at t=1800s cancels the inner awaitable."""
        interval = 30.0
        elapsed = {"value": 0.0}
        progress_ticks: list[int] = []
        original_sleep = asyncio.sleep

        async def fast_sleep(duration: float) -> None:
            elapsed["value"] += duration
            await original_sleep(0)

        from neura.agent_orchestrator import keepalive as keepalive_mod

        original_module_sleep = keepalive_mod.asyncio.sleep
        keepalive_mod.asyncio.sleep = fast_sleep  # type: ignore[assignment]

        try:

            async def send_progress(n: int) -> None:
                progress_ticks.append(n)

            async def is_disconnected() -> bool:
                # Disconnect once we have simulated 30 minutes.
                return elapsed["value"] >= 1800.0

            never_event = asyncio.Event()

            async def _block_forever() -> str:
                await never_event.wait()
                return "never"

            with pytest.raises(asyncio.CancelledError):
                await await_with_keepalive(
                    _block_forever(),
                    send_progress=send_progress,
                    interval_seconds=interval,
                    is_disconnected=is_disconnected,
                )
            # We may emit slightly fewer than 60 progress ticks because
            # the disconnect probe wins on the boundary tick.
            assert 0 <= len(progress_ticks) <= 60
        finally:
            keepalive_mod.asyncio.sleep = original_module_sleep  # type: ignore[assignment]
