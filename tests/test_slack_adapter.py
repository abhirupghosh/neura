"""Tests for the Slack event adapter."""

from __future__ import annotations

from neura.server.adapters.slack import parse_slack_event


class TestParseSlackEvent:
    def test_app_mention_basic(self) -> None:
        event = {
            "type": "app_mention",
            "text": "<@U12345> hello there",
            "channel": "C001",
            "user": "U999",
            "ts": "1234567890.123456",
            "team": "T001",
        }
        result = parse_slack_event(event)
        assert result.source == "slack"
        assert result.event_type == "app_mention"
        assert result.action == "mention"
        assert result.payload["channel"] == "C001"
        assert result.payload["user"] == "U999"
        assert result.payload["text"] == "hello there"
        assert result.payload["ts"] == "1234567890.123456"
        assert result.payload["team"] == "T001"
        assert result.payload["raw_text"] == "<@U12345> hello there"

    def test_strips_mention_tag(self) -> None:
        event = {
            "type": "app_mention",
            "text": "<@UBOT123>   review PR #42",
            "channel": "C001",
            "user": "U999",
            "ts": "111.222",
        }
        result = parse_slack_event(event)
        assert result.payload["text"] == "review PR #42"

    def test_multiple_mention_tags(self) -> None:
        event = {
            "type": "app_mention",
            "text": "<@UBOT123> <@UOTHER> check this",
            "channel": "C001",
            "user": "U999",
            "ts": "111.222",
        }
        result = parse_slack_event(event)
        assert result.payload["text"] == "check this"

    def test_thread_ts_preserved(self) -> None:
        event = {
            "type": "app_mention",
            "text": "<@U123> hi",
            "channel": "C001",
            "user": "U999",
            "ts": "111.222",
            "thread_ts": "100.100",
        }
        result = parse_slack_event(event)
        assert result.payload["thread_ts"] == "100.100"

    def test_thread_ts_defaults_to_ts(self) -> None:
        event = {
            "type": "app_mention",
            "text": "<@U123> hi",
            "channel": "C001",
            "user": "U999",
            "ts": "111.222",
        }
        result = parse_slack_event(event)
        assert result.payload["thread_ts"] == "111.222"

    def test_empty_event(self) -> None:
        result = parse_slack_event({})
        assert result.source == "slack"
        assert result.event_type == "unknown"
        assert result.payload["text"] == ""
        assert result.payload["channel"] == ""
