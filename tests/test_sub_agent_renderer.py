"""Tests for SubAgentRenderer and SubAgentStreamRouter (NEURA-287)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.slack.sub_agent_renderer import (
    SubAgentRenderer,
    SubAgentStreamRouter,
    ThreadMapping,
)

# -----------------------------------------------------------------
# Tests: SubAgentStreamRouter
# -----------------------------------------------------------------


class TestSubAgentStreamRouter:
    def test_register_and_get(self) -> None:
        router = SubAgentStreamRouter()
        mapping = router.register("s1", "coder", "C123", "ts1")

        assert isinstance(mapping, ThreadMapping)
        assert mapping.agent_name == "coder"
        assert router.get_mapping("s1") is mapping

    def test_get_missing(self) -> None:
        router = SubAgentStreamRouter()
        assert router.get_mapping("missing") is None

    def test_unregister(self) -> None:
        router = SubAgentStreamRouter()
        router.register("s1", "coder", "C123", "ts1")
        assert router.unregister("s1") is True
        assert router.get_mapping("s1") is None

    def test_unregister_missing(self) -> None:
        router = SubAgentStreamRouter()
        assert router.unregister("missing") is False

    def test_list_mappings(self) -> None:
        router = SubAgentStreamRouter()
        router.register("s1", "coder", "C1", "ts1")
        router.register("s2", "reviewer", "C2", "ts2")

        mappings = router.list_mappings()
        assert len(mappings) == 2
        names = {m.agent_name for m in mappings}
        assert names == {"coder", "reviewer"}


# -----------------------------------------------------------------
# Tests: SubAgentRenderer
# -----------------------------------------------------------------


class TestSubAgentRenderer:
    @pytest.fixture()
    def slack_mock(self) -> AsyncMock:
        return AsyncMock()

    @pytest.fixture()
    def renderer(self, slack_mock: AsyncMock) -> SubAgentRenderer:
        return SubAgentRenderer(slack_client=slack_mock)

    async def test_send_posts_with_prefix(
        self, renderer: SubAgentRenderer, slack_mock: AsyncMock
    ) -> None:
        renderer.router.register("s1", "MyCoder", "C123", "ts1")
        await renderer.send("s1", "Working on feature X")

        slack_mock.post_message.assert_awaited_once()
        call_kwargs = slack_mock.post_message.call_args
        assert "[MyCoder]" in call_kwargs.kwargs.get("text", call_kwargs[1].get("text", ""))

    async def test_send_ignores_unmapped_session(
        self, renderer: SubAgentRenderer, slack_mock: AsyncMock
    ) -> None:
        await renderer.send("unknown-session", "Hello")
        slack_mock.post_message.assert_not_awaited()

    async def test_flush_sends_accumulated(
        self, renderer: SubAgentRenderer, slack_mock: AsyncMock
    ) -> None:
        renderer.router.register("s1", "Agent", "C1", "ts1")

        # First send flushes immediately (no previous flush time)
        await renderer.send("s1", "Line 1")
        assert slack_mock.post_message.call_count == 1

        # Explicit flush should be safe even when empty
        await renderer.flush("s1")

    async def test_flush_all(
        self, renderer: SubAgentRenderer, slack_mock: AsyncMock
    ) -> None:
        renderer.router.register("s1", "Agent1", "C1", "ts1")
        renderer.router.register("s2", "Agent2", "C2", "ts2")

        await renderer.send("s1", "Msg 1")
        await renderer.send("s2", "Msg 2")

        # Reset mock and flush
        slack_mock.post_message.reset_mock()
        await renderer.flush_all()
        # flush_all only sends if there are pending lines
        # Since throttle already flushed, no new posts
        # This just verifies no error is raised

    async def test_handles_slack_error(
        self, renderer: SubAgentRenderer, slack_mock: AsyncMock
    ) -> None:
        slack_mock.post_message.side_effect = RuntimeError("Rate limited")
        renderer.router.register("s1", "Agent", "C1", "ts1")

        # Should not raise
        await renderer.send("s1", "Hello")

    async def test_router_property(self, renderer: SubAgentRenderer) -> None:
        assert isinstance(renderer.router, SubAgentStreamRouter)
