"""Slack access discovery for conversations Neura can ingest."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class SlackConversationClient(Protocol):
    """Client contract used by :class:`SlackAccessDiscoveryRunner`."""

    async def conversations_list(self, **kwargs: Any) -> dict[str, Any]: ...


@dataclass(frozen=True)
class SlackAccessSummary:
    conversations_seen: int = 0
    ingestible_conversations: int = 0
    ingestible_conversation_types: dict[str, int] = field(default_factory=dict)
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "conversations_seen": self.conversations_seen,
            "ingestible_conversations": self.ingestible_conversations,
            "ingestible_conversation_types": self.ingestible_conversation_types,
            "truncated": self.truncated,
        }


class SlackAccessDiscoveryRunner:
    """List Slack conversations where Neura can receive messages."""

    def __init__(self, client: SlackConversationClient) -> None:
        self._client = client

    async def run_once(self, *, max_conversations: int | None = None) -> SlackAccessSummary:
        if max_conversations is not None and max_conversations < 1:
            raise ValueError("max_conversations must be positive")

        conversations: list[dict[str, Any]] = []
        cursor: str | None = None
        truncated = False
        while True:
            remaining = None
            if max_conversations is not None:
                remaining = max_conversations - len(conversations)
                if remaining <= 0:
                    truncated = True
                    break
            kwargs: dict[str, Any] = {
                "types": "public_channel,private_channel,im,mpim",
                "exclude_archived": True,
                "limit": min(1000, remaining) if remaining is not None else 1000,
            }
            if cursor:
                kwargs["cursor"] = cursor
            response = await self._client.conversations_list(**kwargs)
            for conversation in response.get("channels", []):
                if isinstance(conversation, dict):
                    conversations.append(conversation)
                    if max_conversations is not None and len(conversations) >= max_conversations:
                        truncated = bool(response.get("response_metadata", {}).get("next_cursor"))
                        break
            cursor = response.get("response_metadata", {}).get("next_cursor") or None
            if not cursor or (
                max_conversations is not None and len(conversations) >= max_conversations
            ):
                break

        ingestible_types: dict[str, int] = {}
        ingestible_count = 0
        for conversation in conversations:
            if not _is_ingestible(conversation):
                continue
            ingestible_count += 1
            kind = _conversation_kind(conversation)
            ingestible_types[kind] = ingestible_types.get(kind, 0) + 1

        return SlackAccessSummary(
            conversations_seen=len(conversations),
            ingestible_conversations=ingestible_count,
            ingestible_conversation_types=ingestible_types,
            truncated=truncated,
        )


def _is_ingestible(conversation: dict[str, Any]) -> bool:
    if conversation.get("is_im") or conversation.get("is_mpim"):
        return True
    return bool(conversation.get("is_member"))


def _conversation_kind(conversation: dict[str, Any]) -> str:
    if conversation.get("is_im"):
        return "direct"
    if conversation.get("is_mpim"):
        return "multi_party"
    if conversation.get("is_private"):
        return "private_channel"
    return "public_channel"
