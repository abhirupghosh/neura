"""Tests for SlackMessageRenderer."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.slack.renderer import SlackMessageRenderer


@pytest.fixture
def mock_slack_client() -> AsyncMock:
    client = AsyncMock()
    client.post_message.return_value = {"ok": True, "ts": "1234.5678"}
    client.update_message.return_value = {"ok": True}
    return client


@pytest.fixture
def renderer(mock_slack_client: AsyncMock) -> SlackMessageRenderer:
    return SlackMessageRenderer(
        slack_client=mock_slack_client,
        channel="C001",
        thread_ts="111.222",
    )


class TestStart:
    async def test_posts_thinking_message(
        self, renderer: SlackMessageRenderer, mock_slack_client: AsyncMock
    ) -> None:
        await renderer.start()
        mock_slack_client.post_message.assert_called_once_with(
            channel="C001",
            text="\u23f3 Thinking...",
            thread_ts="111.222",
        )

    async def test_captures_message_ts(
        self, renderer: SlackMessageRenderer
    ) -> None:
        await renderer.start()
        assert renderer.message_ts == "1234.5678"


class TestOnToolCall:
    async def test_posts_tool_call_as_thread_reply(
        self, renderer: SlackMessageRenderer, mock_slack_client: AsyncMock
    ) -> None:
        await renderer.start()
        mock_slack_client.post_message.reset_mock()

        await renderer.on_tool_call("Grep", "*.py")
        mock_slack_client.post_message.assert_called_once()
        call_kwargs = mock_slack_client.post_message.call_args[1]
        assert call_kwargs["thread_ts"] == "1234.5678"
        assert "Grep" in call_kwargs["text"]
        assert "*.py" in call_kwargs["text"]

    async def test_truncates_long_input(
        self, renderer: SlackMessageRenderer, mock_slack_client: AsyncMock
    ) -> None:
        await renderer.start()
        mock_slack_client.post_message.reset_mock()

        long_input = "x" * 300
        await renderer.on_tool_call("Read", long_input)
        call_kwargs = mock_slack_client.post_message.call_args[1]
        # Input should be truncated to 200 chars
        assert len(call_kwargs["text"]) < 300


class TestOnToolResult:
    async def test_posts_result_as_thread_reply(
        self, renderer: SlackMessageRenderer, mock_slack_client: AsyncMock
    ) -> None:
        await renderer.start()
        mock_slack_client.post_message.reset_mock()

        await renderer.on_tool_result("found 3 matches")
        mock_slack_client.post_message.assert_called_once()
        call_kwargs = mock_slack_client.post_message.call_args[1]
        assert call_kwargs["thread_ts"] == "1234.5678"
        assert "found 3 matches" in call_kwargs["text"]

    async def test_truncates_long_result(
        self, renderer: SlackMessageRenderer, mock_slack_client: AsyncMock
    ) -> None:
        await renderer.start()
        mock_slack_client.post_message.reset_mock()

        long_result = "x" * 2000
        await renderer.on_tool_result(long_result)
        call_kwargs = mock_slack_client.post_message.call_args[1]
        assert call_kwargs["text"].endswith("...")
        assert len(call_kwargs["text"]) < 1600


class TestOnComplete:
    async def test_updates_main_message(
        self, renderer: SlackMessageRenderer, mock_slack_client: AsyncMock
    ) -> None:
        await renderer.start()
        await renderer.on_complete("Here is the answer")
        mock_slack_client.update_message.assert_called_once()
        call_kwargs = mock_slack_client.update_message.call_args[1]
        assert call_kwargs["channel"] == "C001"
        assert call_kwargs["ts"] == "1234.5678"
        assert "Here is the answer" in call_kwargs["text"]

    async def test_no_metadata_footer_even_with_model(
        self, renderer: SlackMessageRenderer, mock_slack_client: AsyncMock
    ) -> None:
        await renderer.start()
        await renderer.on_complete("answer", model="x-ai/grok-4.1-fast", duration=1.5)
        call_kwargs = mock_slack_client.update_message.call_args[1]
        assert call_kwargs["text"] == "answer"


class TestOnError:
    async def test_updates_main_message_with_error(
        self, renderer: SlackMessageRenderer, mock_slack_client: AsyncMock
    ) -> None:
        await renderer.start()
        await renderer.on_error("Something went wrong")
        mock_slack_client.update_message.assert_called_once()
        call_kwargs = mock_slack_client.update_message.call_args[1]
        assert "Something went wrong" in call_kwargs["text"]


class TestStartFailure:
    async def test_raises_when_ts_missing(self, mock_slack_client: AsyncMock) -> None:
        mock_slack_client.post_message.return_value = {"ok": True}
        r = SlackMessageRenderer(slack_client=mock_slack_client, channel="C001")
        with pytest.raises(RuntimeError, match="Failed to get message timestamp"):
            await r.start()


class TestInitialization:
    def test_initial_state(self, mock_slack_client: AsyncMock) -> None:
        r = SlackMessageRenderer(slack_client=mock_slack_client, channel="C123")
        assert r.channel == "C123"
        assert r.thread_ts is None
        assert r.message_ts is None

    def test_with_thread_ts(self, mock_slack_client: AsyncMock) -> None:
        r = SlackMessageRenderer(
            slack_client=mock_slack_client, channel="C123", thread_ts="999.000"
        )
        assert r.thread_ts == "999.000"
