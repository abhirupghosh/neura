"""Tests for the Slack Thread Reply flow (OpenRouter ChatAgent delegation)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.flows.base import FlowResult, NormalizedEvent
from neura.flows.slack_thread_reply import SlackThreadReplyFlow


class RecordingLogger:
    def __init__(self) -> None:
        self.info_calls: list[tuple[str, dict[str, Any]]] = []

    def info(self, event_name: str, **fields: Any) -> None:
        self.info_calls.append((event_name, fields))


class TestSlackThreadReplyFlowMatches:
    def test_matches_thread_reply(self) -> None:
        flow = SlackThreadReplyFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="message",
            action="thread_reply",
            payload={"text": "follow-up question", "thread_ts": "100.100"},
        )
        assert flow.matches(event) is True

    def test_does_not_match_app_mention(self) -> None:
        flow = SlackThreadReplyFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="app_mention",
            action="mention",
            payload={"text": "hello"},
        )
        assert flow.matches(event) is False

    def test_does_not_match_non_thread_message(self) -> None:
        flow = SlackThreadReplyFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="message",
            action="mention",
            payload={"text": "top-level message"},
        )
        assert flow.matches(event) is False

    def test_does_not_match_github(self) -> None:
        flow = SlackThreadReplyFlow()
        event = NormalizedEvent(
            source="github",
            event_type="message",
            action="thread_reply",
        )
        assert flow.matches(event) is False


class TestSlackThreadReplyFlowExecute:
    @pytest.fixture
    def flow(self) -> SlackThreadReplyFlow:
        return SlackThreadReplyFlow()

    @pytest.fixture
    def thread_reply_event(self) -> NormalizedEvent:
        return NormalizedEvent(
            source="slack",
            event_type="message",
            action="thread_reply",
            payload={
                "channel": "C001",
                "user": "U999",
                "text": "follow-up question",
                "ts": "222.333",
                "thread_ts": "111.222",
            },
        )

    async def test_execute_delegates_to_chat_harness(
        self,
        flow: SlackThreadReplyFlow,
        thread_reply_event: NormalizedEvent,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        captured: dict[str, Any] = {}
        sentinel = FlowResult(success=True, output="answered", duration_seconds=0.1)

        class FakeHarness:
            def __init__(self, **kwargs: Any) -> None:
                captured["init"] = kwargs

            async def run(self, payload: dict[str, Any]) -> FlowResult:
                captured["payload"] = payload
                return sentinel

        monkeypatch.setattr("neura.slack.chat_harness.SlackChatHarness", FakeHarness)

        context = {
            "slack_client": AsyncMock(),
            "conversation_repo": AsyncMock(),
            "user_repo": AsyncMock(),
        }
        result = await flow.execute(thread_reply_event, context)

        assert result is sentinel
        assert captured["payload"] == thread_reply_event.payload
        assert captured["init"]["conversation_repo"] is context["conversation_repo"]

    async def test_execute_without_conversation_repo(
        self,
        flow: SlackThreadReplyFlow,
        thread_reply_event: NormalizedEvent,
    ) -> None:
        context = {"slack_client": AsyncMock()}
        result = await flow.execute(thread_reply_event, context)

        assert result.success is False
        assert "not available" in (result.error or "")

    async def test_execute_start_log_omits_raw_message_text(
        self,
        flow: SlackThreadReplyFlow,
        thread_reply_event: NormalizedEvent,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        logger = RecordingLogger()
        monkeypatch.setattr("neura.flows.slack_thread_reply.logger", logger)
        secret_text = "private customer escalation: pricing exception"
        thread_reply_event.payload["text"] = secret_text

        await flow.execute(thread_reply_event, {"slack_client": AsyncMock()})

        _, fields = logger.info_calls[0]
        assert "text" not in fields
        assert fields["thread_ts"] == "111.222"
        assert fields["message_length"] == len(secret_text)
        assert isinstance(fields["message_sha256"], str)
        assert len(fields["message_sha256"]) == 64
        assert secret_text not in repr(logger.info_calls)

    async def test_flow_properties(self, flow: SlackThreadReplyFlow) -> None:
        assert flow.name == "slack-thread-reply"
        assert "Slack" in flow.description
