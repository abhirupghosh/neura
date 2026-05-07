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
    created_at: datetime
