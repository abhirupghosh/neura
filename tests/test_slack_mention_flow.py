"""Tests for the Slack Mention flow (OpenRouter ChatAgent delegation)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.flows.base import FlowResult, NormalizedEvent
from neura.flows.slack_mention import SlackMentionFlow


class RecordingLogger:
    def __init__(self) -> None:
        self.info_calls: list[tuple[str, dict[str, Any]]] = []

    def info(self, event_name: str, **fields: Any) -> None:
        self.info_calls.append((event_name, fields))

    def warning(self, event_name: str, **fields: Any) -> None:
        self.info_calls.append((event_name, fields))


class TestSlackMentionFlowMatches:
    def test_matches_slack_app_mention(self) -> None:
        flow = SlackMentionFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="app_mention",
            action="mention",
            payload={"text": "hello"},
        )
        assert flow.matches(event) is True

    def test_matches_slack_group_message(self) -> None:
        flow = SlackMentionFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="message",
            action="group_message",
            payload={"text": "hello"},
        )
        assert flow.matches(event) is True

    def test_does_not_match_github(self) -> None:
        flow = SlackMentionFlow()
        event = NormalizedEvent(
            source="github",
            event_type="app_mention",
            action="mention",
        )
        assert flow.matches(event) is False

    def test_does_not_match_slack_message(self) -> None:
        flow = SlackMentionFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="message",
            action="sent",
        )
        assert flow.matches(event) is False


class TestSlackMentionFlowExecute:
    @pytest.fixture
    def flow(self) -> SlackMentionFlow:
        return SlackMentionFlow()

    @pytest.fixture
    def mention_event(self) -> NormalizedEvent:
        return NormalizedEvent(
            source="slack",
            event_type="app_mention",
            action="mention",
            payload={
                "channel": "C001",
                "user": "U999",
                "text": "hello Neura",
                "ts": "111.222",
                "thread_ts": "111.222",
            },
        )

    async def test_execute_delegates_to_chat_harness(
        self,
        flow: SlackMentionFlow,
        mention_event: NormalizedEvent,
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
        result = await flow.execute(mention_event, context)

        assert result is sentinel
        assert captured["payload"] == mention_event.payload
        assert captured["init"]["slack_client"] is context["slack_client"]
        assert captured["init"]["conversation_repo"] is context["conversation_repo"]

    async def test_execute_without_conversation_repo(
        self,
        flow: SlackMentionFlow,
        mention_event: NormalizedEvent,
    ) -> None:
        context = {"slack_client": AsyncMock()}
        result = await flow.execute(mention_event, context)

        assert result.success is False
        assert "not available" in (result.error or "")

    async def test_execute_without_slack_client(
        self,
        flow: SlackMentionFlow,
        mention_event: NormalizedEvent,
    ) -> None:
        context = {"conversation_repo": AsyncMock()}
        result = await flow.execute(mention_event, context)

        assert result.success is False

    async def test_execute_start_log_omits_raw_message_text(
        self,
        flow: SlackMentionFlow,
        mention_event: NormalizedEvent,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        logger = RecordingLogger()
        monkeypatch.setattr("neura.flows.slack_mention.logger", logger)
        secret_text = "private customer escalation: pricing exception"
        mention_event.payload["text"] = secret_text

        await flow.execute(mention_event, {"slack_client": AsyncMock()})

        _, fields = logger.info_calls[0]
        assert "text" not in fields
        assert fields["message_length"] == len(secret_text)
        assert isinstance(fields["message_sha256"], str)
        assert len(fields["message_sha256"]) == 64
        assert secret_text not in repr(logger.info_calls)

    async def test_flow_properties(self, flow: SlackMentionFlow) -> None:
        assert flow.name == "slack-mention"
        assert "Slack" in flow.description
