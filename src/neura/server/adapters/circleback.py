"""Circleback meeting ingest adapter for Neura source-parity materialization."""

from __future__ import annotations

from typing import Any

from neura.events.normalized import NormalizedEvent
from neura.ingest.models import IngestEventDraft, payload_fingerprint, stable_event_id

SOURCE = "circleback"


def parse_circleback_meeting(event: dict[str, Any]) -> NormalizedEvent:
    """Parse a Circleback meeting-like payload into a sanitized normalized event."""
    payload = _normalized_payload(event)
    return NormalizedEvent(
        source=SOURCE,
        event_type=_event_type(event),
        action=_action(event),
        repo_name=str(payload.get("workspace_id") or ""),
        sender=_sender(payload),
        payload=payload,
    )


def build_circleback_ingest_event(
    event: dict[str, Any],
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> IngestEventDraft:
    """Build a metadata-only ingest queue row for a Circleback meeting event."""
    normalized = (
        parse_circleback_meeting(event) if normalized is None else _sanitize_normalized(normalized)
    )
    source_event_id = _source_event_id(normalized.payload)
    source_ref = str(normalized.payload.get("url") or normalized.payload.get("web_url") or "")
    visibility_scope = normalized.payload.get("visibility_scope", {})
    return IngestEventDraft(
        tenant_id=tenant_id,
        source=SOURCE,
        source_event_id=source_event_id,
        source_ref=source_ref or source_event_id,
        event_type=normalized.event_type,
        payload={"normalized_event": normalized.model_dump(mode="json")},
        provenance={
            "adapter": SOURCE,
            "source_event_id": source_event_id,
            "source_ref": source_ref,
            "meeting_id": normalized.payload.get("meeting_id", ""),
            "updated_at": normalized.payload.get("updated_at", ""),
            "visibility_scope": visibility_scope,
        },
    )


async def record_circleback_ingest_event(
    event: dict[str, Any],
    repository: Any,
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> Any:
    """Write a Circleback meeting event to ``ingest_events``."""
    return await repository.enqueue_event(
        build_circleback_ingest_event(event, normalized=normalized, tenant_id=tenant_id)
    )


def _sanitize_normalized(normalized: NormalizedEvent) -> NormalizedEvent:
    return normalized.model_copy(update={"payload": _normalized_payload(normalized.payload)})


def _normalized_payload(event: dict[str, Any]) -> dict[str, Any]:
    meeting_id = _first_string(
        event,
        ("meeting_id", "circleback_meeting_id", "recording_id", "session_id", "call_id", "id"),
    )
    starts_at = _first_string(event, ("starts_at", "started_at", "start_time", "start"))
    ends_at = _first_string(event, ("ends_at", "ended_at", "end_time", "end"))
    payload: dict[str, Any] = {
        "meeting_id": meeting_id,
        "title": _first_string(event, ("title", "subject", "name", "display_name")),
        "url": _first_string(event, ("url", "web_url", "web_link", "meeting_url", "recording_url")),
        "workspace_id": _first_string(event, ("workspace_id", "workspaceId", "organization_id")),
        "calendar_event_id": _first_string(event, ("calendar_event_id", "calendarEventId")),
        "starts_at": starts_at,
        "ends_at": ends_at,
        "duration_minutes": _duration_minutes(event),
        "participants": _participants(event),
        "content": _content_metadata(event),
        "status": _first_string(event, ("status", "state")),
        "action": _action(event),
        "updated_at": _first_string(
            event, ("updated_at", "updatedAt", "modified_at", "modifiedAt")
        ),
        "deleted_at": _first_string(event, ("deleted_at", "deletedAt")),
        "removed_at": _first_string(event, ("removed_at", "removedAt")),
        "visibility_scope": _visibility_scope(event),
    }
    organizer = _organizer(event)
    if organizer:
        payload["organizer"] = organizer
    location = _first_string(event, ("location", "location_name"))
    if location:
        payload["location"] = location
    return {key: value for key, value in payload.items() if value not in ("", None, [], {})}


def _source_event_id(payload: dict[str, Any]) -> str:
    meeting_id = str(payload.get("meeting_id") or "").strip()
    updated_at = str(
        payload.get("updated_at") or payload.get("ends_at") or payload.get("starts_at") or ""
    )
    if meeting_id:
        return stable_event_id(SOURCE, meeting_id, updated_at)
    return payload_fingerprint(SOURCE, payload)


def _event_type(event: dict[str, Any]) -> str:
    value = _first_string(event, ("event_type", "type", "kind"))
    return value or "meeting"


def _action(event: dict[str, Any]) -> str:
    value = _first_string(event, ("action", "change_type", "changeType"))
    if value:
        return value
    status = _first_string(event, ("status", "state")).lower()
    if status in {"deleted", "removed", "archived"}:
        return status
    return "upsert"


def _participants(event: dict[str, Any]) -> list[dict[str, Any]]:
    values = event.get("participants") or event.get("attendees") or []
    if not isinstance(values, list):
        return []
    participants: list[dict[str, Any]] = []
    for value in values:
        participant = _participant(value)
        if participant:
            participants.append(participant)
    return participants


def _participant(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        return {"email": value.strip()} if value.strip() else {}
    if not isinstance(value, dict):
        return {}
    participant: dict[str, Any] = {}
    for key in (
        "id",
        "user_id",
        "email",
        "email_address",
        "address",
        "name",
        "display_name",
        "role",
    ):
        item = value.get(key)
        if isinstance(item, str) and item.strip():
            participant[key] = item.strip()
    email_address = value.get("emailAddress")
    if isinstance(email_address, dict):
        address = email_address.get("address")
        name = email_address.get("name")
        if isinstance(address, str) and address.strip():
            participant["email"] = address.strip()
        if isinstance(name, str) and name.strip() and "name" not in participant:
            participant["name"] = name.strip()
    return participant


def _organizer(event: dict[str, Any]) -> dict[str, Any]:
    organizer = event.get("organizer") or event.get("host")
    if isinstance(organizer, dict):
        return _participant(organizer)
    if isinstance(organizer, str) and organizer.strip():
        return {"email": organizer.strip()}
    return {}


def _content_metadata(event: dict[str, Any]) -> dict[str, Any]:
    existing = event.get("content")
    if isinstance(existing, dict):
        return {
            "has_transcript": bool(existing.get("has_transcript", False)),
            "transcript_length": _non_negative_int(existing.get("transcript_length")),
            "has_summary": bool(existing.get("has_summary", False)),
            "summary_length": _non_negative_int(existing.get("summary_length")),
            "action_item_count": _non_negative_int(existing.get("action_item_count")),
            "decision_count": _non_negative_int(existing.get("decision_count")),
        }
    transcript = _first_string(event, ("transcript", "transcript_text", "transcript_plaintext"))
    summary = _first_string(event, ("summary", "notes", "minutes"))
    return {
        "has_transcript": bool(transcript),
        "transcript_length": len(transcript),
        "has_summary": bool(summary),
        "summary_length": len(summary),
        "action_item_count": _item_count(event.get("action_items")),
        "decision_count": _item_count(event.get("decisions")),
    }


def _duration_minutes(event: dict[str, Any]) -> int | None:
    value = event.get("duration_minutes")
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, float) and value > 0:
        return int(value)
    seconds = event.get("duration_seconds")
    if isinstance(seconds, int | float) and seconds > 0:
        return max(1, int(seconds // 60))
    return None


def _visibility_scope(event: dict[str, Any]) -> dict[str, Any]:
    value = event.get("visibility_scope")
    if not isinstance(value, dict):
        return {}
    scope_name = value.get("scope")
    if not isinstance(scope_name, str) or not scope_name.strip():
        return {}
    scope: dict[str, Any] = {"scope": scope_name.strip()}
    for key in (
        "source",
        "workspace_id",
        "organization_id",
        "meeting_id",
        "calendar_event_id",
        "channel",
    ):
        item = value.get(key)
        if isinstance(item, str) and item.strip():
            scope[key] = item.strip()
    for key in ("participant_user_ids", "attendee_emails", "slack_user_ids"):
        items = _visibility_list(value.get(key))
        if items:
            scope[key] = items
    restricted = value.get("restricted")
    if isinstance(restricted, bool):
        scope["restricted"] = restricted
    return scope


def _sender(payload: dict[str, Any]) -> str:
    organizer = payload.get("organizer")
    if isinstance(organizer, dict):
        for key in ("email", "email_address", "address", "id", "user_id", "name"):
            value = organizer.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    participants = payload.get("participants")
    if isinstance(participants, list):
        for participant in participants:
            if not isinstance(participant, dict):
                continue
            for key in ("email", "email_address", "address", "id", "user_id", "name"):
                value = participant.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return ""


def _first_string(event: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = event.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _item_count(value: Any) -> int:
    if isinstance(value, list):
        return len(value)
    return 0


def _non_negative_int(value: Any) -> int:
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, float) and value >= 0:
        return int(value)
    return 0


def _visibility_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in value:
        if isinstance(item, str) and item.strip():
            items.append(item.strip())
    return list(dict.fromkeys(items))
