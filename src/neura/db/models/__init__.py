"""Database model dataclasses."""

from __future__ import annotations

from neura.db.models.automation import (
    Automation,
    AutomationRun,
    AutomationScope,
    AutomationStatus,
)
from neura.db.models.conversation import (
    Conversation,
    ConversationMessage,
    ConversationMessageFeedback,
    MessageRole,
    MessageStatus,
)
from neura.db.models.user import User

__all__ = [
    "Automation",
    "AutomationRun",
    "AutomationScope",
    "AutomationStatus",
    "Conversation",
    "ConversationMessage",
    "ConversationMessageFeedback",
    "MessageRole",
    "MessageStatus",
    "User",
]
