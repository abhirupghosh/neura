"""Conversation model dataclasses."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

MessageRole = Literal["user", "assistant", "tool"]
MessageStatus = Literal["streaming", "complete", "interrupted", "errored"]


@dataclass
class Conversation:
    """Represents a row in the conversations table."""

    id: int
    user_id: str
    project_id: str | None
    legacy_session_id: str | None
    title: str
    created_at: datetime
    updated_at: datetime


@dataclass
class ConversationMessage:
    """Represents a row in the conversation_messages table."""

    id: int
    conversation_id: int
    author_user_id: str | None
    role: MessageRole
    content: str
    model: str | None
    status: MessageStatus
    finish_reason: str | None
    error_type: str | None
    error_message: str | None
    tool_calls: list[dict[str, Any]] | None
    attachments: list[dict[str, Any]] | None
    langfuse_trace_id: str | None
    langfuse_observation_id: str | None
    slack_channel: str | None
    slack_message_ts: str | None
    slack_thread_ts: str | None
    created_at: datetime
    # Ordered text/tool-call segments in model-emission order. NULL for messages
    # that predate the feature; ``None`` here preserves that backward-compat signal.
    content_blocks: list[dict[str, Any]] | None = None


@dataclass
class ConversationMessageFeedback:
    """Represents one explicit response feedback row."""

    id: int
    conversation_id: int
    message_id: int
    user_id: str | None
    external_user_id: str | None
    source: str
    value: str
    score: int
    comment: str | None
    slack_channel: str | None
    slack_message_ts: str | None
    slack_thread_ts: str | None
    slack_reaction: str | None
    langfuse_trace_id: str | None
    langfuse_observation_id: str | None
    langfuse_score_id: str | None
    metadata: dict[str, Any] | None
    created_at: datetime
