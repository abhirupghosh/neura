"""Tests for Server-Sent Events helpers (NEURA-309)."""

from __future__ import annotations

import json
import time
from unittest.mock import AsyncMock

import pytest

from neura.server.sse import SSEEvent, create_sse_stream, format_sse_event


class TestSSEEvent:
    def test_default_fields(self) -> None:
        """SSEEvent has sensible defaults."""
        event = SSEEvent(event="test")
        assert event.event == "test"
        assert event.data == ""
        assert event.id  # auto-generated
        assert event.retry is None

    def test_custom_fields(self) -> None:
        """SSEEvent accepts custom values."""
        event = SSEEvent(event="agent_output", data={"key": "val"}, id="abc", retry=3000)
        assert event.event == "agent_output"
        assert event.data == {"key": "val"}
        assert event.id == "abc"
        assert event.retry == 3000


class TestFormatSSEEvent:
    def test_basic_format(self) -> None:
        """Formats a simple event with string data."""
        event = SSEEvent(event="heartbeat", data="", id="001")
        result = format_sse_event(event)
        assert "id: 001" in result
        assert "event: heartbeat" in result
        assert "data: " in result
        assert result.endswith("\n\n")

    def test_json_data_serialisation(self) -> None:
        """Dict data is JSON-serialised."""
        event = SSEEvent(event="agent_output", data={"text": "hello"}, id="002")
        result = format_sse_event(event)
        assert 'data: {"text": "hello"}' in result

    def test_retry_field(self) -> None:
        """Retry field is included when set."""
        event = SSEEvent(event="test", data="", id="003", retry=5000)
        result = format_sse_event(event)
        assert "retry: 5000" in result

    def test_multiline_data(self) -> None:
        """Multi-line data gets each line prefixed with 'data: '."""
        event = SSEEvent(event="test", data="line1\nline2\nline3", id="004")
        result = format_sse_event(event)
        assert "data: line1" in result
        assert "data: line2" in result
        assert "data: line3" in result

    def test_no_retry_when_none(self) -> None:
        """retry line is absent when retry is None."""
        event = SSEEvent(event="test", data="", id="005", retry=None)
        result = format_sse_event(event)
        assert "retry:" not in result


class TestCreateSSEStream:
    """Tests for the Redis pub/sub SSE stream generator."""

    @pytest.fixture
    def mock_pubsub(self) -> AsyncMock:
        """Create a mock pub/sub object."""
        pubsub = AsyncMock()
        pubsub.subscribe = AsyncMock()
        pubsub.unsubscribe = AsyncMock()
        pubsub.close = AsyncMock()
        return pubsub

    @pytest.fixture
    def mock_redis(self, mock_pubsub: AsyncMock) -> AsyncMock:
        """Create a mock Redis client with pub/sub support.

        redis.pubsub() is a synchronous method in redis-py, so we use
        a regular MagicMock for the pubsub() call while keeping everything
        else as AsyncMock.
        """
        from unittest.mock import MagicMock

        redis = MagicMock()
        redis.pubsub.return_value = mock_pubsub
        redis.aclose = AsyncMock()
        return redis

    async def test_emits_agent_output_from_message(
        self, mock_redis: AsyncMock, mock_pubsub: AsyncMock
    ) -> None:
        """A Redis message is forwarded as an SSE agent_output event."""
        message_data = json.dumps({"text": "hello from agent"}).encode()

        call_count = 0

        async def get_message_fn(
            ignore_subscribe_messages: bool = True, timeout: float = 1.0
        ) -> dict | None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return {"type": "message", "data": message_data}
            return None  # Will loop; we break below

        mock_pubsub.get_message = get_message_fn

        frames: list[str] = []
        gen = create_sse_stream(mock_redis, "stream:sess-1", heartbeat_interval=30)
        async for frame in gen:
            frames.append(frame)
            if len(frames) >= 1:
                await gen.aclose()
                break

        assert len(frames) >= 1
        assert "event: agent_output" in frames[0]
        assert "hello from agent" in frames[0]

    async def test_custom_event_type_from_payload(
        self, mock_redis: AsyncMock, mock_pubsub: AsyncMock
    ) -> None:
        """A message with _event field uses that as the SSE event type."""
        message_data = json.dumps(
            {"_event": "agent_status", "status": "running"}
        ).encode()

        call_count = 0

        async def get_message_fn(
            ignore_subscribe_messages: bool = True, timeout: float = 1.0
        ) -> dict | None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return {"type": "message", "data": message_data}
            return None

        mock_pubsub.get_message = get_message_fn

        frames: list[str] = []
        gen = create_sse_stream(mock_redis, "stream:sess-2", heartbeat_interval=30)
        async for frame in gen:
            frames.append(frame)
            if len(frames) >= 1:
                await gen.aclose()
                break

        assert "event: agent_status" in frames[0]
        assert "running" in frames[0]

    async def test_non_json_data_treated_as_string(
        self, mock_redis: AsyncMock, mock_pubsub: AsyncMock
    ) -> None:
        """Non-JSON message data is treated as a plain string."""
        call_count = 0

        async def get_message_fn(
            ignore_subscribe_messages: bool = True, timeout: float = 1.0
        ) -> dict | None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return {"type": "message", "data": b"plain text output"}
            return None

        mock_pubsub.get_message = get_message_fn

        frames: list[str] = []
        gen = create_sse_stream(mock_redis, "stream:sess-3", heartbeat_interval=30)
        async for frame in gen:
            frames.append(frame)
            if len(frames) >= 1:
                await gen.aclose()
                break

        assert "event: agent_output" in frames[0]
        assert "plain text output" in frames[0]

    async def test_cleanup_on_disconnect(
        self, mock_redis: AsyncMock, mock_pubsub: AsyncMock
    ) -> None:
        """Pub/sub is cleaned up when the generator is closed."""
        call_count = 0

        async def get_message_fn(
            ignore_subscribe_messages: bool = True, timeout: float = 1.0
        ) -> dict | None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return {"type": "message", "data": b'{"text": "data"}'}
            return None

        mock_pubsub.get_message = get_message_fn

        gen = create_sse_stream(mock_redis, "stream:sess-4", heartbeat_interval=30)
        async for _frame in gen:
            await gen.aclose()
            break

        mock_pubsub.unsubscribe.assert_called_once_with("stream:sess-4")
        mock_pubsub.close.assert_called_once()

    async def test_ignores_non_message_types(
        self, mock_redis: AsyncMock, mock_pubsub: AsyncMock
    ) -> None:
        """Subscribe/unsubscribe messages from pubsub are ignored."""
        call_count = 0

        async def get_message_fn(
            ignore_subscribe_messages: bool = True, timeout: float = 1.0
        ) -> dict | None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return {"type": "subscribe", "data": 1}
            if call_count == 2:
                return {"type": "message", "data": b'{"text": "real"}'}
            return None

        mock_pubsub.get_message = get_message_fn

        frames: list[str] = []
        gen = create_sse_stream(mock_redis, "stream:sess-5", heartbeat_interval=30)
        async for frame in gen:
            frames.append(frame)
            if len(frames) >= 1:
                await gen.aclose()
                break

        # Only the real message should produce a frame
        assert len(frames) == 1
        assert "real" in frames[0]

    async def test_emits_heartbeat_when_idle(
        self, mock_redis: AsyncMock, mock_pubsub: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When no messages arrive within the heartbeat window, a heartbeat is emitted."""
        # Make time.monotonic() advance past the heartbeat interval
        real_monotonic = time.monotonic
        mono_value = real_monotonic()

        async def get_message_fn(
            ignore_subscribe_messages: bool = True, timeout: float = 1.0
        ) -> None:
            nonlocal mono_value
            # Each call advances monotonic by more than the heartbeat interval
            mono_value += 20.0
            return None

        mock_pubsub.get_message = get_message_fn

        monotonic_calls = 0

        def fake_monotonic() -> float:
            nonlocal monotonic_calls
            monotonic_calls += 1
            return mono_value

        monkeypatch.setattr(time, "monotonic", fake_monotonic)

        frames: list[str] = []
        gen = create_sse_stream(
            mock_redis, "stream:test-hb", heartbeat_interval=15.0
        )
        async for frame in gen:
            frames.append(frame)
            if len(frames) >= 1:
                await gen.aclose()
                break

        assert any("event: heartbeat" in f for f in frames)
