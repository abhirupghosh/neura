"""Microsoft Teams webhook and backfill event adapter."""

from __future__ import annotations

import re
from typing import Any

from neura.events.normalized import NormalizedEvent
from neura.ingest.models import IngestEventDraft, payload_fingerprint, stable_event_id

_CHANNEL_RESOURCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"teams\('(?P<team_id>[^']+)'\)/channels\('(?P<channel_id>[^']+)'\)"
        r"/messages\('(?P<message_id>[^']+)'\)"
    ),
    re.compile(
        r"teams/(?P<team_id>[^/]+)/channels/(?P<channel_id>[^/]+)/messages"
        r"/(?P<message_id>[^/?]+)"
    ),
)
_CHAT_RESOURCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"chats\('(?P<chat_id>[^']+)'\)/messages\('(?P<message_id>[^']+)'\)"),
    re.compile(r"chats/(?P<chat_id>[^/]+)/messages/(?P<message_id>[^/?]+)"),
)


def parse_teams_notification(notification: dict[str, Any]) -> NormalizedEvent:
    """Parse a Microsoft Graph Teams change notification into a normalized event."""
    resource_data = _resource_data(notification)
    ids = _extract_resource_ids(notification)
    event_type = _teams_event_type(notification, resource_data)
    action = str(notification.get("changeType") or notification.get("lifecycleEvent") or "unknown")
    tenant_id = str(notification.get("tenantId") or "")
    visibility_scope = _teams_visibility_scope(ids, notification)

    payload = {
        "subscription_id": notification.get("subscriptionId", ""),
        "tenant_id": tenant_id,
        "change_type": notification.get("changeType", ""),
        "lifecycle_event": notification.get("lifecycleEvent", ""),
        "resource": notification.get("resource", ""),
        "resource_data": resource_data,
        "team_id": ids.get("team_id", ""),
        "channel_id": ids.get("channel_id", ""),
        "chat_id": ids.get("chat_id", ""),
        "message_id": ids.get("message_id", resource_data.get("id", "")),
        "visibility_scope": visibility_scope,
    }

    return NormalizedEvent(
        source="teams",
        event_type=event_type,
        action=action,
        repo_owner=tenant_id,
        repo_name=_teams_partition_name(ids),
        sender=_extract_sender(resource_data),
        payload=payload,
    )


def build_teams_ingest_event(
    notification: dict[str, Any],
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> IngestEventDraft:
    """Build the org-brain ingest queue row for a Teams webhook notification."""
    normalized = normalized or parse_teams_notification(notification)
    source_event_id = _teams_source_event_id(notification, normalized)
    source_ref = str(notification.get("resource") or source_event_id)
    visibility_scope = normalized.payload.get("visibility_scope", {})
    return IngestEventDraft(
        tenant_id=tenant_id,
        source="teams",
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=normalized.event_type,
        payload={
            "normalized_event": normalized.model_dump(mode="json"),
            "raw_event": notification,
        },
        provenance={
            "adapter": "teams",
            "source_event_id": source_event_id,
            "source_ref": source_ref,
            "subscription_id": notification.get("subscriptionId", ""),
            "tenant_id": notification.get("tenantId", ""),
            "visibility_scope": visibility_scope,
        },
    )


def build_teams_backfill_ingest_event(
    message: dict[str, Any],
    *,
    chat_id: str | None = None,
    team_id: str | None = None,
    channel_id: str | None = None,
    tenant_id: str = "platform",
) -> IngestEventDraft:
    """Build an ingest queue row for a Teams message found during backfill."""
    ids = {
        "chat_id": chat_id or message.get("chatId", ""),
        "team_id": team_id or message.get("teamId", ""),
        "channel_id": channel_id or message.get("channelId", ""),
        "message_id": message.get("id", ""),
    }
    visibility_scope = _teams_visibility_scope(ids, message)
    normalized = NormalizedEvent(
        source="teams",
        event_type="chat_message",
        action="backfill",
        repo_name=_teams_partition_name(ids),
        sender=_extract_sender(_resource_data(message)),
        payload={
            "tenant_id": "",
            "change_type": "backfill",
            "resource": _teams_message_resource(ids),
            "resource_data": message,
            "team_id": ids.get("team_id", ""),
            "channel_id": ids.get("channel_id", ""),
            "chat_id": ids.get("chat_id", ""),
            "message_id": ids.get("message_id", ""),
            "created_at": message.get("createdDateTime", ""),
            "last_modified_at": message.get("lastModifiedDateTime", ""),
            "visibility_scope": visibility_scope,
        },
    )
    source_event_id = stable_event_id(
        "teams",
        "backfill",
        ids.get("team_id"),
        ids.get("channel_id"),
        ids.get("chat_id"),
        ids.get("message_id"),
    )
    source_ref = _teams_message_resource(ids)
    return IngestEventDraft(
        tenant_id=tenant_id,
        source="teams",
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=normalized.event_type,
        payload={
            "normalized_event": normalized.model_dump(mode="json"),
            "raw_event": message,
        },
        provenance={
            "adapter": "teams_backfill",
            "source_event_id": source_event_id,
            "source_ref": source_ref,
            "visibility_scope": visibility_scope,
        },
    )


async def record_teams_ingest_event(
    notification: dict[str, Any],
    repository: Any,
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> Any:
    """Write a Teams notification to ``ingest_events`` using the supplied repository."""
    return await repository.enqueue_event(
        build_teams_ingest_event(notification, normalized=normalized, tenant_id=tenant_id)
    )


def _resource_data(payload: dict[str, Any]) -> dict[str, Any]:
    resource_data = payload.get("resourceData")
    return resource_data if isinstance(resource_data, dict) else payload


def _teams_event_type(notification: dict[str, Any], resource_data: dict[str, Any]) -> str:
    if notification.get("lifecycleEvent"):
        return "subscription_lifecycle"
    odata_type = str(resource_data.get("@odata.type") or "").lower()
    if "chatmessage" in odata_type:
        return "chat_message"
    return "chat_message" if "messages" in str(notification.get("resource", "")) else "unknown"


def _teams_source_event_id(notification: dict[str, Any], normalized: NormalizedEvent) -> str:
    resource_data = _resource_data(notification)
    explicit_id = notification.get("id")
    if explicit_id:
        return str(explicit_id)
    source_id = stable_event_id(
        "teams",
        notification.get("subscriptionId", ""),
        normalized.action,
        notification.get("resource", ""),
        resource_data.get("id", ""),
    )
    if source_id != "teams:unknown":
        return source_id
    return payload_fingerprint("teams", notification)


def _extract_resource_ids(notification: dict[str, Any]) -> dict[str, str]:
    resource = str(notification.get("resource") or "")
    for pattern in _CHANNEL_RESOURCE_PATTERNS:
        match = pattern.search(resource)
        if match:
            return {key: value for key, value in match.groupdict().items() if value}
    for pattern in _CHAT_RESOURCE_PATTERNS:
        match = pattern.search(resource)
        if match:
            return {key: value for key, value in match.groupdict().items() if value}

    resource_data = _resource_data(notification)
    return {
        key: str(value)
        for key, value in {
            "chat_id": resource_data.get("chatId"),
            "team_id": resource_data.get("teamId"),
            "channel_id": resource_data.get("channelId"),
            "message_id": resource_data.get("id"),
        }.items()
        if value
    }


def _teams_visibility_scope(
    ids: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, Any]:
    chat_id = ids.get("chat_id")
    if chat_id:
        return {
            "scope": "teams_chat",
            "source": "teams",
            "chat_id": chat_id,
            "restricted": True,
        }

    team_id = ids.get("team_id")
    channel_id = ids.get("channel_id")
    if team_id and channel_id:
        return {
            "scope": "teams_channel",
            "source": "teams",
            "team_id": team_id,
            "channel_id": channel_id,
            "membership_type": payload.get("membershipType", "unknown"),
            "restricted": True,
        }

    return {"scope": "teams_unknown", "source": "teams", "restricted": True}


def _teams_partition_name(ids: dict[str, Any]) -> str:
    if ids.get("chat_id"):
        return f"chat/{ids['chat_id']}"
    if ids.get("team_id") and ids.get("channel_id"):
        return f"team/{ids['team_id']}/channel/{ids['channel_id']}"
    return "unknown"


def _teams_message_resource(ids: dict[str, Any]) -> str:
    if ids.get("chat_id"):
        return f"chats/{ids['chat_id']}/messages/{ids.get('message_id', '')}"
    if ids.get("team_id") and ids.get("channel_id"):
        return (
            f"teams/{ids['team_id']}/channels/{ids['channel_id']}"
            f"/messages/{ids.get('message_id', '')}"
        )
    return stable_event_id("teams", ids.get("message_id", ""))


def _extract_sender(resource_data: dict[str, Any]) -> str:
    sender = resource_data.get("from")
    if not isinstance(sender, dict):
        return ""
    user = sender.get("user")
    if not isinstance(user, dict):
        return ""
    return str(user.get("id") or user.get("userIdentityType") or "")
