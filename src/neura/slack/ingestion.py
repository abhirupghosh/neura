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
    ingestible_conversations: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "conversations_seen": self.conversations_seen,
            "ingestible_conversations": self.ingestible_conversations,
        }


class SlackAccessDiscoveryRunner:
    """List Slack conversations where Neura can receive messages."""

    def __init__(self, client: SlackConversationClient) -> None:
        self._client = client

    async def run_once(self) -> SlackAccessSummary:
        conversations: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            kwargs: dict[str, Any] = {
                "types": "public_channel,private_channel,im,mpim",
                "exclude_archived": True,
                "limit": 1000,
            }
            if cursor:
                kwargs["cursor"] = cursor
            response = await self._client.conversations_list(**kwargs)
            for conversation in response.get("channels", []):
                if isinstance(conversation, dict):
                    conversations.append(conversation)
            cursor = response.get("response_metadata", {}).get("next_cursor") or None
            if not cursor:
                break

        return SlackAccessSummary(
            conversations_seen=len(conversations),
            ingestible_conversations=[
                _conversation_summary(conversation)
                for conversation in conversations
                if _is_ingestible(conversation)
            ],
        )


def _is_ingestible(conversation: dict[str, Any]) -> bool:
    if conversation.get("is_im") or conversation.get("is_mpim"):
        return True
    return bool(conversation.get("is_member"))


def _conversation_summary(conversation: dict[str, Any]) -> dict[str, Any]:
    conversation_id = str(conversation.get("id") or "")
    name = conversation.get("name") or conversation.get("user") or conversation_id
    return {
        "id": conversation_id,
        "name": str(name or ""),
        "is_private": bool(conversation.get("is_private", False)),
        "is_im": bool(conversation.get("is_im", False)),
        "is_mpim": bool(conversation.get("is_mpim", False)),
        "is_member": bool(conversation.get("is_member", False)),
    }
