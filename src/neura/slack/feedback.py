"""Slack reaction feedback handling for persisted Neura chat responses."""

from __future__ import annotations

from typing import Any, Literal

import structlog

from neura.observability.langfuse import (
    feedback_score_id,
    feedback_value_to_score,
    submit_langfuse_user_thumbs_score,
)

logger = structlog.get_logger(__name__)

FeedbackValue = Literal["thumbs_up", "thumbs_down"]

_POSITIVE_REACTIONS = {"thumbsup", "+1", "thumbs_up"}
_NEGATIVE_REACTIONS = {"thumbsdown", "-1", "thumbs_down"}


def slack_reaction_to_feedback_value(reaction: str) -> FeedbackValue | None:
    normalized = reaction.strip().lower()
    if normalized in _POSITIVE_REACTIONS:
        return "thumbs_up"
    if normalized in _NEGATIVE_REACTIONS:
        return "thumbs_down"
    return None


async def record_slack_reaction_feedback(
    *,
    event: dict[str, Any],
    conversation_repo: Any,
) -> dict[str, Any] | None:
    """Record Slack thumbs reactions against their matching assistant message."""
    reaction = str(event.get("reaction") or "")
    value = slack_reaction_to_feedback_value(reaction)
    if value is None:
        return None

    item = event.get("item")
    if not isinstance(item, dict) or item.get("type") != "message":
        return None

    channel = str(item.get("channel") or "")
    message_ts = str(item.get("ts") or "")
    slack_user_id = str(event.get("user") or "")
    if not channel or not message_ts or not slack_user_id:
        return None

    message = await conversation_repo.get_message_by_slack_reference(
        slack_channel=channel,
        slack_message_ts=message_ts,
    )
    if not message or message.get("role") != "assistant":
        logger.info(
            "slack_feedback.message_not_found",
            channel=channel,
            message_ts=message_ts,
            reaction=reaction,
        )
        return None

    message_id = int(message["id"])
    score_id = feedback_score_id(
        source="slack-reaction",
        message_id=message_id,
        user_key=slack_user_id,
    )
    metadata = {
        "source": "slack_reaction",
        "neura_message_id": message_id,
        "conversation_id": int(message["conversation_id"]),
        "slack_user_id": slack_user_id,
        "slack_channel": channel,
        "slack_message_ts": message_ts,
        "slack_thread_ts": message.get("slack_thread_ts"),
        "slack_reaction": reaction,
    }
    row = await conversation_repo.record_message_feedback(
        conversation_id=int(message["conversation_id"]),
        message_id=message_id,
        value=value,
        score=feedback_value_to_score(value),
        source="slack_reaction",
        external_user_id=slack_user_id,
        slack_channel=channel,
        slack_message_ts=message_ts,
        slack_thread_ts=message.get("slack_thread_ts"),
        slack_reaction=reaction,
        langfuse_trace_id=message.get("langfuse_trace_id"),
        langfuse_observation_id=message.get("langfuse_observation_id"),
        langfuse_score_id=score_id,
        metadata=metadata,
    )
    submit_langfuse_user_thumbs_score(
        trace_id=message.get("langfuse_trace_id"),
        observation_id=message.get("langfuse_observation_id"),
        value=value,
        score_id=score_id,
        metadata=metadata,
    )
    return row
