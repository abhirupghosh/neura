"""Outlook Calendar webhook and backfill event adapter."""

from __future__ import annotations

import re
from typing import Any

from neura.events.normalized import NormalizedEvent
from neura.ingest.models import IngestEventDraft, payload_fingerprint, stable_event_id

SOURCE = "outlook_calendar"

_RESOURCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:users|Users)\('?(?P<user_id>[^'/)]+)'?\)/(?:events|Events)"
        r"\('?(?P<event_id>[^'/)]+)'?\)"
    ),
    re.compile(
        r"(?:users|Users)/(?P<user_id>[^/]+)/(?:events|calendar/events|calendarView)"
        r"/(?P<event_id>[^/?]+)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:me|Me)/(?:events|calendar/events|calendarView)/(?P<event_id>[^/?]+)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:users|Users)/(?P<user_id>[^/]+)/(?:calendars|calendarGroups)/"
        r"(?P<calendar_id>[^/]+)/(?:events|calendarView)/(?P<event_id>[^/?]+)",
        re.IGNORECASE,
    ),
)


def parse_outlook_calendar_notification(notification: dict[str, Any]) -> NormalizedEvent:
    """Parse a Microsoft Graph calendar notification into a normalized event."""
    resource_data = _resource_data(notification)
    ids = _extract_resource_ids(notification)
    action = str(notification.get("changeType") or notification.get("lifecycleEvent") or "unknown")
    tenant_id = str(notification.get("tenantId") or "")
    visibility_scope = _calendar_visibility_scope(ids, resource_data)
    participant_metadata = _participant_metadata(resource_data)

    payload = {
        "subscription_id": notification.get("subscriptionId", ""),
        "tenant_id": tenant_id,
        "change_type": notification.get("changeType", ""),
        "lifecycle_event": notification.get("lifecycleEvent", ""),
        "resource": notification.get("resource", ""),
        "resource_data": resource_data,
        "calendar_owner_id": ids.get("user_id", ""),
        "calendar_id": ids.get("calendar_id", ""),
        "event_id": ids.get("event_id", resource_data.get("id", "")),
        "subject": resource_data.get("subject", ""),
        "start": resource_data.get("start", {}),
        "end": resource_data.get("end", {}),
        "web_link": resource_data.get("webLink", ""),
        "is_cancelled": resource_data.get("isCancelled"),
        "source_revision": _source_revision(resource_data),
        "source_event_ts": _source_event_ts(resource_data),
        "participant_metadata": participant_metadata,
        "visibility_scope": visibility_scope,
    }

    return NormalizedEvent(
        source=SOURCE,
        event_type=_calendar_event_type(notification, resource_data),
        action=action,
        repo_owner=tenant_id,
        repo_name=_calendar_partition_name(ids),
        sender=_organizer_email(resource_data) or ids.get("user_id", ""),
        payload=payload,
    )


def build_outlook_calendar_ingest_event(
    notification: dict[str, Any],
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> IngestEventDraft:
    """Build the org-brain ingest queue row for an Outlook Calendar notification."""
    normalized = normalized or parse_outlook_calendar_notification(notification)
    source_event_id = _calendar_source_event_id(notification, normalized)
    source_ref = str(notification.get("resource") or source_event_id)
    visibility_scope = normalized.payload.get("visibility_scope", {})
    resource_data = _resource_data(notification)
    return IngestEventDraft(
        tenant_id=tenant_id,
        source=SOURCE,
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=normalized.event_type,
        payload={
            "normalized_event": normalized.model_dump(mode="json"),
            "raw_event": notification,
        },
        provenance={
            "adapter": SOURCE,
            "source_event_id": source_event_id,
            "source_ref": source_ref,
            "subscription_id": notification.get("subscriptionId", ""),
            "tenant_id": notification.get("tenantId", ""),
            "source_revision": _source_revision(resource_data),
            "source_event_ts": _source_event_ts(resource_data),
            "visibility_scope": visibility_scope,
        },
    )


def build_outlook_calendar_backfill_ingest_event(
    event: dict[str, Any],
    *,
    user_id: str = "me",
    tenant_id: str = "platform",
    full_history: bool = False,
) -> IngestEventDraft:
    """Build an ingest queue row for an Outlook Calendar event found during backfill."""
    event_id = str(event.get("id") or "")
    ids = {"user_id": user_id, "event_id": event_id}
    visibility_scope = _calendar_visibility_scope(ids, event)
    participant_metadata = _participant_metadata(event)
    normalized = NormalizedEvent(
        source=SOURCE,
        event_type="calendar_event",
        action="backfill",
        repo_name=_calendar_partition_name(ids),
        sender=_organizer_email(event) or user_id,
        payload={
            "change_type": "backfill",
            "resource": _calendar_event_resource(user_id, event_id),
            "resource_data": event,
            "calendar_owner_id": user_id,
            "event_id": event_id,
            "subject": event.get("subject", ""),
            "start": event.get("start", {}),
            "end": event.get("end", {}),
            "source_revision": _source_revision(event),
            "source_event_ts": _source_event_ts(event),
            "backfill": {"full_history": full_history},
            "participant_metadata": participant_metadata,
            "visibility_scope": visibility_scope,
        },
    )
    source_event_id = stable_event_id(
        SOURCE,
        "backfill",
        user_id,
        event_id,
        _source_revision(event) or _source_event_ts(event),
    )
    source_ref = _calendar_event_resource(user_id, event_id)
    return IngestEventDraft(
        tenant_id=tenant_id,
        source=SOURCE,
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=normalized.event_type,
        payload={
            "normalized_event": normalized.model_dump(mode="json"),
            "raw_event": event,
        },
        provenance={
            "adapter": "outlook_calendar_backfill",
            "source_event_id": source_event_id,
            "source_ref": source_ref,
            "source_revision": _source_revision(event),
            "source_event_ts": _source_event_ts(event),
            "full_history": full_history,
            "participant_metadata": participant_metadata,
            "visibility_scope": visibility_scope,
        },
    )


async def record_outlook_calendar_ingest_event(
    notification: dict[str, Any],
    repository: Any,
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> Any:
    """Write an Outlook Calendar notification to ``ingest_events``."""
    return await repository.enqueue_event(
        build_outlook_calendar_ingest_event(
            notification,
            normalized=normalized,
            tenant_id=tenant_id,
        )
    )


def _resource_data(payload: dict[str, Any]) -> dict[str, Any]:
    resource_data = payload.get("resourceData")
    return resource_data if isinstance(resource_data, dict) else payload


def _calendar_event_type(notification: dict[str, Any], resource_data: dict[str, Any]) -> str:
    if notification.get("lifecycleEvent"):
        return "subscription_lifecycle"
    odata_type = str(resource_data.get("@odata.type") or "").lower()
    if "event" in odata_type:
        return "calendar_event"
    resource = str(notification.get("resource") or "").lower()
    return "calendar_event" if "event" in resource or "calendarview" in resource else "unknown"


def _calendar_source_event_id(
    notification: dict[str, Any],
    normalized: NormalizedEvent,
) -> str:
    resource_data = _resource_data(notification)
    explicit_id = notification.get("id")
    if explicit_id:
        return str(explicit_id)
    source_id = stable_event_id(
        SOURCE,
        notification.get("subscriptionId", ""),
        normalized.action,
        notification.get("resource", ""),
        resource_data.get("id", ""),
        _source_revision(resource_data),
    )
    if source_id != f"{SOURCE}:unknown":
        return source_id
    return payload_fingerprint(SOURCE, notification)


def _extract_resource_ids(notification: dict[str, Any]) -> dict[str, str]:
    resource = str(notification.get("resource") or "")
    for pattern in _RESOURCE_PATTERNS:
        match = pattern.search(resource)
        if match:
            return {key: value for key, value in match.groupdict().items() if value}

    resource_data = _resource_data(notification)
    return {
        key: str(value)
        for key, value in {
            "event_id": resource_data.get("id"),
            "calendar_id": resource_data.get("calendarId"),
            "user_id": notification.get("userId") or notification.get("user_id"),
        }.items()
        if value
    }


def _calendar_visibility_scope(
    ids: dict[str, Any],
    event: dict[str, Any],
) -> dict[str, Any]:
    attendee_emails = _attendee_emails(event)
    organizer_email = _organizer_email(event)
    participant_user_ids = [
        value
        for value in (
            ids.get("user_id"),
            event.get("createdByUserId"),
            event.get("lastModifiedByUserId"),
        )
        if value
    ]
    return {
        "scope": "calendar_participants",
        "source": SOURCE,
        "event_id": ids.get("event_id") or event.get("id", ""),
        "calendar_owner_id": ids.get("user_id", ""),
        "organizer_email": organizer_email,
        "attendee_emails": attendee_emails,
        "participant_user_ids": sorted(set(str(value) for value in participant_user_ids)),
        "participant_resolution": "complete" if attendee_emails or organizer_email else "pending",
        "restricted": True,
    }


def _participant_metadata(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "organizer": _organizer_email_address(event.get("organizer")),
        "attendees": _attendee_metadata(event),
    }


def _attendee_metadata(event: dict[str, Any]) -> list[dict[str, Any]]:
    attendees = event.get("attendees", [])
    if not isinstance(attendees, list):
        return []

    participants: list[dict[str, Any]] = []
    for attendee in attendees:
        if not isinstance(attendee, dict):
            continue
        email = _organizer_email_address(attendee)
        if not email["address"]:
            continue
        participants.append(
            {
                "name": email["name"],
                "address": email["address"],
                "type": attendee.get("type", ""),
                "response_status": attendee.get("status", {}),
            }
        )
    return sorted(participants, key=lambda participant: participant["address"])


def _attendee_emails(event: dict[str, Any]) -> list[str]:
    attendees = event.get("attendees", [])
    if not isinstance(attendees, list):
        return []
    emails: list[str] = []
    for attendee in attendees:
        if not isinstance(attendee, dict):
            continue
        address = attendee.get("emailAddress")
        if not isinstance(address, dict):
            continue
        email = str(address.get("address") or "").strip().lower()
        if email:
            emails.append(email)
    return sorted(set(emails))


def _organizer_email(event: dict[str, Any]) -> str:
    return _organizer_email_address(event.get("organizer"))["address"]


def _organizer_email_address(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {"name": "", "address": ""}
    address = value.get("emailAddress")
    if not isinstance(address, dict):
        return {"name": "", "address": ""}
    return {
        "name": str(address.get("name") or ""),
        "address": str(address.get("address") or "").strip().lower(),
    }


def _source_revision(event: dict[str, Any]) -> str:
    return str(event.get("@odata.etag") or event.get("changeKey") or "")


def _source_event_ts(event: dict[str, Any]) -> str:
    return str(
        event.get("lastModifiedDateTime")
        or event.get("createdDateTime")
        or event.get("receivedDateTime")
        or ""
    )


def _calendar_partition_name(ids: dict[str, Any]) -> str:
    user_id = ids.get("user_id")
    calendar_id = ids.get("calendar_id")
    if user_id and calendar_id:
        return f"user/{user_id}/calendar/{calendar_id}"
    if user_id:
        return f"user/{user_id}"
    return "unknown"


def _calendar_event_resource(user_id: str, event_id: str) -> str:
    base = "me" if user_id == "me" else f"users/{user_id}"
    return f"{base}/events/{event_id}" if event_id else f"{base}/events"
