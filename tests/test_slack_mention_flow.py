"""Tests for the Slack Mention flow and intent parsing."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.flows.base import NormalizedEvent
from neura.flows.slack_mention import SlackMentionFlow, parse_intent


class TestParseIntent:
    def test_greeting_hi(self) -> None:
        assert parse_intent("hi") == "greeting"

    def test_greeting_hello(self) -> None:
        assert parse_intent("hello there") == "greeting"

    def test_greeting_hey(self) -> None:
        assert parse_intent("hey") == "greeting"

    def test_empty_is_greeting(self) -> None:
        assert parse_intent("") == "greeting"

    def test_help(self) -> None:
        assert parse_intent("help me with something") == "help"

    def test_status(self) -> None:
        assert parse_intent("what's the status") == "status"

    def test_review_pr(self) -> None:
        assert parse_intent("review PR #42") == "review"

    def test_review_pull_request(self) -> None:
        assert parse_intent("please review pull request #10") == "review"

    def test_review_bare(self) -> None:
        assert parse_intent("review this code") == "review"

    def test_question_fallback(self) -> None:
        assert parse_intent("what is the meaning of life") == "question"

    def test_question_for_unknown(self) -> None:
        assert parse_intent("explain how async works in Python") == "question"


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
                "text": "hello",
                "ts": "111.222",
                "thread_ts": "111.222",
            },
        )

    async def test_execute_greeting(
        self, flow: SlackMentionFlow, mention_event: NormalizedEvent
    ) -> None:
        mock_client = AsyncMock()
        result = await flow.execute(mention_event, {"slack_client": mock_client})
        assert result.success is True
        assert "Hello" in result.output
        mock_client.post_message.assert_called_once()

    async def test_execute_help(self, flow: SlackMentionFlow) -> None:
        event = NormalizedEvent(
            source="slack",
            event_type="app_mention",
            action="mention",
            payload={
                "channel": "C001",
                "user": "U999",
                "text": "help",
                "ts": "111.222",
                "thread_ts": "111.222",
            },
        )
        mock_client = AsyncMock()
        result = await flow.execute(event, {"slack_client": mock_client})
        assert result.success is True
        assert "Review PRs" in result.output

    async def test_execute_without_client(
        self, flow: SlackMentionFlow, mention_event: NormalizedEvent
    ) -> None:
        result = await flow.execute(mention_event, {})
        assert result.success is True
        assert "Hello" in result.output

    async def test_execute_post_failure(
        self, flow: SlackMentionFlow, mention_event: NormalizedEvent
    ) -> None:
        mock_client = AsyncMock()
        mock_client.post_message.side_effect = RuntimeError("network error")
        result = await flow.execute(mention_event, {"slack_client": mock_client})
        assert result.success is False
        assert "network error" in (result.error or "")

    async def test_flow_properties(self, flow: SlackMentionFlow) -> None:
        assert flow.name == "slack-mention"
        assert "Slack" in flow.description
