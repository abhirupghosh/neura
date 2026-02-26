"""Tests for AgentMailbox."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from runners.agents.comms.mailbox import AgentMailbox, Message, _queue_key


class TestMessage:
    def test_defaults(self) -> None:
        msg = Message(from_agent="a", to_agent="b", content="hi")
        assert msg.id
        assert msg.from_agent == "a"
        assert msg.to_agent == "b"
        assert msg.content == "hi"
        assert msg.message_type == "text"
        assert msg.timestamp is not None

    def test_custom_type(self) -> None:
        msg = Message(from_agent="a", to_agent="b", content="{}", message_type="json")
        assert msg.message_type == "json"

    def test_roundtrip_json(self) -> None:
        msg = Message(from_agent="a", to_agent="b", content="hello")
        raw = msg.model_dump_json()
        restored = Message.model_validate_json(raw)
        assert restored.id == msg.id
        assert restored.from_agent == msg.from_agent
        assert restored.content == msg.content


class TestAgentMailbox:
    @pytest.fixture
    def redis(self) -> AsyncMock:
        return AsyncMock()

    @pytest.fixture
    def mailbox(self, redis: AsyncMock) -> AgentMailbox:
        return AgentMailbox(redis)

    async def test_send_pushes_to_queue(self, mailbox: AgentMailbox, redis: AsyncMock) -> None:
        msg_id = await mailbox.send("alice", "bob", "hello")
        assert isinstance(msg_id, str)
        assert len(msg_id) == 32  # uuid4 hex
        redis.lpush.assert_awaited_once()
        key, data = redis.lpush.call_args[0]
        assert key == _queue_key("bob")
        parsed = Message.model_validate_json(data)
        assert parsed.from_agent == "alice"
        assert parsed.to_agent == "bob"
        assert parsed.content == "hello"

    async def test_send_custom_message_type(self, mailbox: AgentMailbox, redis: AsyncMock) -> None:
        await mailbox.send("a", "b", "{}", message_type="json")
        _key, data = redis.lpush.call_args[0]
        parsed = Message.model_validate_json(data)
        assert parsed.message_type == "json"

    async def test_receive_returns_message(self, mailbox: AgentMailbox, redis: AsyncMock) -> None:
        msg = Message(from_agent="alice", to_agent="bob", content="hi")
        redis.brpop.return_value = (_queue_key("bob").encode(), msg.model_dump_json().encode())

        result = await mailbox.receive("bob", timeout=5)
        assert result is not None
        assert result.from_agent == "alice"
        assert result.content == "hi"
        redis.brpop.assert_awaited_once_with(_queue_key("bob"), timeout=5)

    async def test_receive_returns_none_on_timeout(
        self, mailbox: AgentMailbox, redis: AsyncMock
    ) -> None:
        redis.brpop.return_value = None
        result = await mailbox.receive("bob", timeout=1)
        assert result is None

    async def test_peek_returns_messages_oldest_first(
        self, mailbox: AgentMailbox, redis: AsyncMock
    ) -> None:
        msg1 = Message(from_agent="a", to_agent="bob", content="first")
        msg2 = Message(from_agent="a", to_agent="bob", content="second")
        # lrange returns newest first (LPUSH order), peek reverses
        redis.lrange.return_value = [
            msg2.model_dump_json().encode(),
            msg1.model_dump_json().encode(),
        ]

        result = await mailbox.peek("bob")
        assert len(result) == 2
        assert result[0].content == "first"
        assert result[1].content == "second"

    async def test_depth(self, mailbox: AgentMailbox, redis: AsyncMock) -> None:
        redis.llen.return_value = 3
        assert await mailbox.depth("bob") == 3
        redis.llen.assert_awaited_once_with(_queue_key("bob"))
