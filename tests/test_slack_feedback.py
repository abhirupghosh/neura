from __future__ import annotations

from typing import Any

import pytest

from neura.slack import feedback


class FakeConversationRepo:
    def __init__(self) -> None:
        self.recorded: list[dict[str, Any]] = []
        self.message = {
            "id": 22,
            "conversation_id": 7,
            "role": "assistant",
            "slack_thread_ts": "111.222",
            "langfuse_trace_id": "trace-22",
            "langfuse_observation_id": "obs-22",
        }

    async def get_message_by_slack_reference(
        self,
        *,
        slack_channel: str,
        slack_message_ts: str,
    ) -> dict[str, Any] | None:
        if slack_channel == "C1" and slack_message_ts == "333.444":
            return self.message
        return None

    async def record_message_feedback(self, **kwargs: Any) -> dict[str, Any]:
        row = {"id": 1, **kwargs}
        self.recorded.append(row)
        return row


def test_slack_reaction_to_feedback_value() -> None:
    assert feedback.slack_reaction_to_feedback_value("thumbsup") == "thumbs_up"
    assert feedback.slack_reaction_to_feedback_value("+1") == "thumbs_up"
    assert feedback.slack_reaction_to_feedback_value("thumbsdown") == "thumbs_down"
    assert feedback.slack_reaction_to_feedback_value("-1") == "thumbs_down"
    assert feedback.slack_reaction_to_feedback_value("eyes") is None


@pytest.mark.asyncio
async def test_record_slack_reaction_feedback_records_and_scores(monkeypatch) -> None:
    repo = FakeConversationRepo()
    submitted: list[dict[str, Any]] = []
    monkeypatch.setattr(
        feedback,
        "submit_langfuse_user_thumbs_score",
        lambda **kwargs: submitted.append(kwargs) or True,
    )

    row = await feedback.record_slack_reaction_feedback(
        event={
            "reaction": "thumbsup",
            "user": "U1",
            "item": {"type": "message", "channel": "C1", "ts": "333.444"},
        },
        conversation_repo=repo,
    )

    assert row is not None
    assert repo.recorded[0]["value"] == "thumbs_up"
    assert repo.recorded[0]["score"] == 1
    assert repo.recorded[0]["source"] == "slack_reaction"
    assert repo.recorded[0]["external_user_id"] == "U1"
    assert repo.recorded[0]["langfuse_trace_id"] == "trace-22"
    assert submitted[0]["trace_id"] == "trace-22"
    assert submitted[0]["observation_id"] == "obs-22"
    assert submitted[0]["value"] == "thumbs_up"


@pytest.mark.asyncio
async def test_record_slack_reaction_feedback_ignores_non_thumb() -> None:
    repo = FakeConversationRepo()

    row = await feedback.record_slack_reaction_feedback(
        event={
            "reaction": "eyes",
            "user": "U1",
            "item": {"type": "message", "channel": "C1", "ts": "333.444"},
        },
        conversation_repo=repo,
    )

    assert row is None
    assert repo.recorded == []
