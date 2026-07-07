"""Regression coverage for Slack ingress log safety."""

from __future__ import annotations

from typing import Any

from neura.events.normalized import NormalizedEvent
from neura.server import slack as slack_module


class RecordingLogger:
    def __init__(self) -> None:
        self.info_calls: list[tuple[str, dict[str, Any]]] = []

    def info(self, event_name: str, **fields: Any) -> None:
        self.info_calls.append((event_name, fields))


def test_slack_ingress_message_logs_do_not_include_raw_message_text(
    monkeypatch,
) -> None:
    logger = RecordingLogger()
    monkeypatch.setattr(slack_module, "logger", logger)
    secret_text = "private customer escalation: pricing exception"
    normalized = NormalizedEvent(
        source="slack",
        event_type="app_mention",
        action="mention",
        payload={
            "channel": "C001",
            "user": "U999",
            "text": secret_text,
            "raw_text": f"<@UNEURA> {secret_text}",
        },
    )

    slack_module._log_slack_message_event(
        "slack.app_mention",
        normalized,
        thread_ts="111.222",
    )

    assert len(logger.info_calls) == 1
    event_name, fields = logger.info_calls[0]
    assert event_name == "slack.app_mention"
    assert fields["channel"] == "C001"
    assert fields["user"] == "U999"
    assert fields["thread_ts"] == "111.222"
    assert fields["message_length"] == len(secret_text)
    assert isinstance(fields["message_sha256"], str)
    assert len(fields["message_sha256"]) == 64
    assert "text" not in fields
    assert "raw_text" not in fields
    assert secret_text not in repr(logger.info_calls)
