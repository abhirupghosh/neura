"""Tests for the Slack event adapter."""

from __future__ import annotations

from neura.server.adapters.slack import parse_neura_slash_command, parse_slack_event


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

    def test_message_thread_reply_action(self) -> None:
        """A message event with thread_ts != ts should get action='thread_reply'."""
        event = {
            "type": "message",
            "text": "follow-up question",
            "channel": "C001",
            "user": "U999",
            "ts": "222.333",
            "thread_ts": "111.222",
            "team": "T001",
        }
        result = parse_slack_event(event)
        assert result.source == "slack"
        assert result.event_type == "message"
        assert result.action == "thread_reply"
        assert result.payload["text"] == "follow-up question"
        assert result.payload["thread_ts"] == "111.222"
        assert result.payload["ts"] == "222.333"

    def test_message_top_level_action(self) -> None:
        """A top-level message (no thread_ts) should get action='mention'."""
        event = {
            "type": "message",
            "text": "just a message",
            "channel": "C001",
            "user": "U999",
            "ts": "111.222",
        }
        result = parse_slack_event(event)
        assert result.action == "mention"

    def test_message_parent_same_ts(self) -> None:
        """A thread parent (thread_ts == ts) should get action='mention'."""
        event = {
            "type": "message",
            "text": "thread parent",
            "channel": "C001",
            "user": "U999",
            "ts": "111.222",
            "thread_ts": "111.222",
        }
        result = parse_slack_event(event)
        assert result.action == "mention"

    def test_app_mention_in_thread_stays_mention(self) -> None:
        """An app_mention event in a thread should still be action='mention'."""
        event = {
            "type": "app_mention",
            "text": "<@UBOT123> help me",
            "channel": "C001",
            "user": "U999",
            "ts": "222.333",
            "thread_ts": "111.222",
        }
        result = parse_slack_event(event)
        assert result.action == "mention"
        assert result.event_type == "app_mention"

    def test_direct_message_marks_private_scope_inputs(self) -> None:
        event = {
            "type": "message",
            "text": "private request",
            "channel": "D001",
            "channel_type": "im",
            "user": "U999",
            "ts": "111.222",
        }
        result = parse_slack_event(event, is_dm=True)
        assert result.event_type == "app_mention"
        assert result.action == "direct_message"
        assert result.payload["is_dm"] is True
        assert result.payload["channel_type"] == "im"

    def test_group_chat_message_is_ingested_without_rewriting_event_type(self) -> None:
        event = {
            "type": "message",
            "text": "group request",
            "channel": "G001",
            "channel_type": "mpim",
            "user": "U999",
            "ts": "111.222",
        }
        result = parse_slack_event(event, is_group_chat=True)
        assert result.event_type == "message"
        assert result.action == "group_message"
        assert result.payload["is_group_chat"] is True
        assert result.payload["channel_type"] == "mpim"


class TestParseNeuraSlashCommand:
    def test_slash_command_becomes_control_event_without_response_url(self) -> None:
        result = parse_neura_slash_command(
            {
                "command": "/neura",
                "text": "sources",
                "channel_id": "C001",
                "channel_name": "neura",
                "user_id": "U999",
                "user_name": "dana",
                "team_id": "T001",
                "team_domain": "platform",
                "trigger_id": "trigger-1",
                "response_url": "https://hooks.slack.com/secret",
            }
        )

        assert result.source == "slack"
        assert result.event_type == "slash_command"
        assert result.action == "slash_command"
        assert result.payload["text"] == "sources"
        assert result.payload["raw_text"] == "sources"
        assert result.payload["channel"] == "C001"
        assert result.payload["user"] == "U999"
        assert result.payload["team"] == "T001"
        assert result.payload["is_slash_command"] is True
        assert "response_url" not in result.payload
        assert "response_url_present" not in result.payload
        assert "trigger_id" not in result.payload
