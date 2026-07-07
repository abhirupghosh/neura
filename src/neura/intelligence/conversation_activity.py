"""Metadata-only conversation activity snapshots for Neura surfaces."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from neura.intelligence.status import CapabilityScope

ConversationActivityKind = Literal["chat", "slack_thread"]
ConversationActivityStatus = Literal["active", "no_activity"]
CONVERSATION_ACTIVITY_LIMIT = 10


@dataclass(frozen=True)
class ConversationActivityItem:
    """One conversation metadata row without transcript content."""

    key: str
    kind: ConversationActivityKind
    label: str
    scope: CapabilityScope
    status: ConversationActivityStatus
    message_count: int
    last_activity_at: str | None
    detail: str


@dataclass(frozen=True)
class ConversationActivitySnapshot:
    """Owner-scoped conversation metadata visible through Neura."""

    generated_at: datetime
    items: tuple[ConversationActivityItem, ...]
    unavailable: tuple[str, ...] = ()


async def build_conversation_activity_snapshot(
    *,
    context: Any | None,
    owner_user_id: str,
    owner_email: str | None = None,
    limit: int = CONVERSATION_ACTIVITY_LIMIT,
) -> ConversationActivitySnapshot:
    """Build owner-scoped chat and Slack thread metadata.

    The snapshot intentionally omits conversation titles, message text, Slack
    thread ids, channel names, prompts, tool payloads, and source refs.
    """

    generated_at = datetime.now(UTC)
    unavailable: list[str] = []
    items: list[ConversationActivityItem] = []

    repo = _ctx_value(context, "conversation_repo")
    method = getattr(repo, "list_legacy_for_user", None)
    if method is None:
        unavailable.append("conversation_memory")
    else:
        try:
            rows = await method(owner_user_id)
        except Exception:
            unavailable.append("conversation_memory")
        else:
            for index, row in enumerate(rows):
                items.append(_chat_item_from_row(row, index=index))

    if owner_email:
        items.extend(_slack_items_for_owner(owner_email))

    items.sort(key=_sort_key, reverse=True)
    bounded_limit = max(1, min(int(limit), 20))
    return ConversationActivitySnapshot(
        generated_at=generated_at,
        items=tuple(items[:bounded_limit]),
        unavailable=tuple(dict.fromkeys(unavailable)),
    )


def _chat_item_from_row(row: dict[str, Any], *, index: int) -> ConversationActivityItem:
    last_activity_at = _safe_timestamp(row.get("updated_at") or row.get("created_at"))
    return ConversationActivityItem(
        key=f"chat-{index}",
        kind="chat",
        label="Chat conversation",
        scope="user",
        status="active" if last_activity_at else "no_activity",
        message_count=_safe_int(row.get("message_count")),
        last_activity_at=last_activity_at,
        detail="Chat metadata is visible for your Neura user.",
    )


def _slack_items_for_owner(owner_email: str) -> list[ConversationActivityItem]:
    owner_email_key = _normalized_email(owner_email)
    if not owner_email_key:
        return []

    items: list[ConversationActivityItem] = []
    owner_threads = []
    for thread in _list_slack_threads():
        if _normalized_email(getattr(thread, "neura_user_email", None)) != owner_email_key:
            continue
        owner_threads.append(thread)

    for index, thread in enumerate(owner_threads):
        last_activity_at = _safe_timestamp(
            getattr(thread, "last_activity", None) or getattr(thread, "created_at", None)
        )
        items.append(
            ConversationActivityItem(
                key=f"slack-thread-{index}",
                kind="slack_thread",
                label="Slack thread",
                scope="user",
                status="active" if last_activity_at else "no_activity",
                message_count=_safe_int(getattr(thread, "message_count", None)),
                last_activity_at=last_activity_at,
                detail="Slack thread metadata is visible for your Neura user.",
            )
        )
    return items


def _list_slack_threads() -> list[Any]:
    from neura.slack import thread_store

    return thread_store.list_threads()


def _ctx_value(context: Any | None, name: str) -> Any | None:
    if context is None:
        return None
    if isinstance(context, dict):
        return context.get(name)
    return getattr(context, name, None)


def _sort_key(item: ConversationActivityItem) -> datetime:
    if not item.last_activity_at:
        return datetime.min.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(item.last_activity_at.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _safe_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 0
    return max(parsed, 0)


def _normalized_email(value: Any) -> str | None:
    if value is None:
        return None
    rendered = str(value).strip().lower()
    return rendered or None


def _safe_timestamp(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return parsed.isoformat()
    rendered = str(value).strip()
    if not rendered or len(rendered) > 64:
        return None
    try:
        datetime.fromisoformat(rendered.replace("Z", "+00:00"))
    except ValueError:
        return None
    return rendered
