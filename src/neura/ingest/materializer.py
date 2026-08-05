"""Minimal Phase 1 source-event materialization for org-brain E2E gates."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog

from neura.db.connection import translate_placeholders
from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql
from neura.db.tenant_context import with_tenant
from neura.identity.models import normalize_email
from neura.ingest.models import IngestEventRecord

logger = structlog.get_logger(__name__)

PHASE_1_MATERIALIZED_SOURCES = frozenset(
    {
        "teams",
        "outlook_calendar",
        "outlook_mailbox",
        "circleback",
        "figma",
        "railway",
        "github",
        "linear",
        "notion",
        "slack",
    }
)

_WINDOWS_TIMEZONE_ALIASES = {
    "AUS Central Standard Time": "Australia/Darwin",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "Afghanistan Standard Time": "Asia/Kabul",
    "Alaskan Standard Time": "America/Anchorage",
    "Aleutian Standard Time": "America/Adak",
    "Altai Standard Time": "Asia/Barnaul",
    "Arab Standard Time": "Asia/Riyadh",
    "Arabian Standard Time": "Asia/Dubai",
    "Arabic Standard Time": "Asia/Baghdad",
    "Argentina Standard Time": "America/Argentina/Buenos_Aires",
    "Astrakhan Standard Time": "Europe/Astrakhan",
    "Atlantic Standard Time": "America/Halifax",
    "Aus Central W. Standard Time": "Australia/Eucla",
    "Azerbaijan Standard Time": "Asia/Baku",
    "Azores Standard Time": "Atlantic/Azores",
    "Bahia Standard Time": "America/Bahia",
    "Bangladesh Standard Time": "Asia/Dhaka",
    "Belarus Standard Time": "Europe/Minsk",
    "Bougainville Standard Time": "Pacific/Bougainville",
    "Canada Central Standard Time": "America/Regina",
    "Cape Verde Standard Time": "Atlantic/Cape_Verde",
    "Caucasus Standard Time": "Asia/Yerevan",
    "Cen. Australia Standard Time": "Australia/Adelaide",
    "Central America Standard Time": "America/Guatemala",
    "Central Asia Standard Time": "Asia/Almaty",
    "Central Brazilian Standard Time": "America/Cuiaba",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw",
    "Central Pacific Standard Time": "Pacific/Guadalcanal",
    "Central Standard Time": "America/Chicago",
    "Central Standard Time (Mexico)": "America/Mexico_City",
    "Chatham Islands Standard Time": "Pacific/Chatham",
    "China Standard Time": "Asia/Shanghai",
    "Cuba Standard Time": "America/Havana",
    "Dateline Standard Time": "Etc/GMT+12",
    "E. Africa Standard Time": "Africa/Nairobi",
    "E. Australia Standard Time": "Australia/Brisbane",
    "E. Europe Standard Time": "Europe/Chisinau",
    "E. South America Standard Time": "America/Sao_Paulo",
    "Easter Island Standard Time": "Pacific/Easter",
    "Eastern Standard Time": "America/New_York",
    "Eastern Standard Time (Mexico)": "America/Cancun",
    "Egypt Standard Time": "Africa/Cairo",
    "Ekaterinburg Standard Time": "Asia/Yekaterinburg",
    "FLE Standard Time": "Europe/Kyiv",
    "Fiji Standard Time": "Pacific/Fiji",
    "GMT Standard Time": "Europe/London",
    "GTB Standard Time": "Europe/Bucharest",
    "Georgian Standard Time": "Asia/Tbilisi",
    "Greenland Standard Time": "America/Nuuk",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "Haiti Standard Time": "America/Port-au-Prince",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "India Standard Time": "Asia/Kolkata",
    "Iran Standard Time": "Asia/Tehran",
    "Israel Standard Time": "Asia/Jerusalem",
    "Jordan Standard Time": "Asia/Amman",
    "Kaliningrad Standard Time": "Europe/Kaliningrad",
    "Kamchatka Standard Time": "Asia/Kamchatka",
    "Korea Standard Time": "Asia/Seoul",
    "Libya Standard Time": "Africa/Tripoli",
    "Line Islands Standard Time": "Pacific/Kiritimati",
    "Lord Howe Standard Time": "Australia/Lord_Howe",
    "Magadan Standard Time": "Asia/Magadan",
    "Magallanes Standard Time": "America/Punta_Arenas",
    "Marquesas Standard Time": "Pacific/Marquesas",
    "Mauritius Standard Time": "Indian/Mauritius",
    "Middle East Standard Time": "Asia/Beirut",
    "Montevideo Standard Time": "America/Montevideo",
    "Mountain Standard Time": "America/Denver",
    "Mountain Standard Time (Mexico)": "America/Chihuahua",
    "Myanmar Standard Time": "Asia/Yangon",
    "N. Central Asia Standard Time": "Asia/Novosibirsk",
    "Namibia Standard Time": "Africa/Windhoek",
    "Nepal Standard Time": "Asia/Kathmandu",
    "New Zealand Standard Time": "Pacific/Auckland",
    "Newfoundland Standard Time": "America/St_Johns",
    "Norfolk Standard Time": "Pacific/Norfolk",
    "North Asia East Standard Time": "Asia/Irkutsk",
    "North Asia Standard Time": "Asia/Krasnoyarsk",
    "North Korea Standard Time": "Asia/Pyongyang",
    "Omsk Standard Time": "Asia/Omsk",
    "Pacific SA Standard Time": "America/Santiago",
    "Pacific Standard Time": "America/Los_Angeles",
    "Pacific Standard Time (Mexico)": "America/Tijuana",
    "Pakistan Standard Time": "Asia/Karachi",
    "Paraguay Standard Time": "America/Asuncion",
    "Romance Standard Time": "Europe/Paris",
    "Russia Time Zone 10": "Asia/Srednekolymsk",
    "Russia Time Zone 11": "Asia/Kamchatka",
    "Russia Time Zone 3": "Europe/Samara",
    "Russian Standard Time": "Europe/Moscow",
    "SA Eastern Standard Time": "America/Cayenne",
    "SA Pacific Standard Time": "America/Bogota",
    "SA Western Standard Time": "America/La_Paz",
    "SE Asia Standard Time": "Asia/Bangkok",
    "Saint Pierre Standard Time": "America/Miquelon",
    "Sakhalin Standard Time": "Asia/Sakhalin",
    "Samoa Standard Time": "Pacific/Apia",
    "Sao Tome Standard Time": "Africa/Sao_Tome",
    "Saratov Standard Time": "Europe/Saratov",
    "Singapore Standard Time": "Asia/Singapore",
    "South Africa Standard Time": "Africa/Johannesburg",
    "Sri Lanka Standard Time": "Asia/Colombo",
    "Sudan Standard Time": "Africa/Khartoum",
    "Syria Standard Time": "Asia/Damascus",
    "Taipei Standard Time": "Asia/Taipei",
    "Tasmania Standard Time": "Australia/Hobart",
    "Tocantins Standard Time": "America/Araguaina",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Tomsk Standard Time": "Asia/Tomsk",
    "Tonga Standard Time": "Pacific/Tongatapu",
    "Transbaikal Standard Time": "Asia/Chita",
    "Turkey Standard Time": "Europe/Istanbul",
    "Turks And Caicos Standard Time": "America/Grand_Turk",
    "UTC": "Etc/UTC",
    "UTC+12": "Etc/GMT-12",
    "UTC+13": "Etc/GMT-13",
    "UTC-02": "Etc/GMT+2",
    "UTC-09": "Etc/GMT+9",
    "UTC-11": "Etc/GMT+11",
    "Ulaanbaatar Standard Time": "Asia/Ulaanbaatar",
    "US Mountain Standard Time": "America/Phoenix",
    "Venezuela Standard Time": "America/Caracas",
    "Vladivostok Standard Time": "Asia/Vladivostok",
    "W. Australia Standard Time": "Australia/Perth",
    "W. Central Africa Standard Time": "Africa/Lagos",
    "W. Europe Standard Time": "Europe/Berlin",
    "W. Mongolia Standard Time": "Asia/Hovd",
    "West Asia Standard Time": "Asia/Tashkent",
    "West Bank Standard Time": "Asia/Hebron",
    "West Pacific Standard Time": "Pacific/Port_Moresby",
    "Yakutsk Standard Time": "Asia/Yakutsk",
}
_NAMESPACE = uuid.UUID("399c5f28-8d72-4e62-9be7-7091d8372367")
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_DECISION_TOKEN_RE = re.compile(r"\b(?P<token>(?:ADR|DEC|DECISION)-\d{1,6})\b", re.IGNORECASE)
_DECISION_PATH_RE = re.compile(
    r"(?<!/)\b(?P<path>(?:decisions|adrs)/(?P<slug>[a-z0-9][a-z0-9._-]*))\b",
    re.IGNORECASE,
)
_DECISION_URL_RE = re.compile(
    r"(?P<url>https?://[^\s)>]+/(?:decisions|adrs)/(?P<slug>[a-z0-9][a-z0-9._-]*))",
    re.IGNORECASE,
)
_DECISION_LINE_RE = re.compile(r"(?im)^\s*(?:decision|decisions|adr)\s*:\s*(?P<text>[^\n]{3,240})")
_DECISION_METADATA_KEYS = frozenset(
    {"decision", "decisions", "decision_ref", "decision_refs", "decision_references", "adr", "adrs"}
)


@dataclass(frozen=True)
class MaterializedEntity:
    id: str
    tenant_id: str
    entity_type: str
    slug: str
    display_name: str
    properties: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    source: str | None = None
    source_id: str | None = None
    source_ref: str | None = None
    visibility_scope: dict[str, Any] | None = None
    insert_only: bool = False


@dataclass(frozen=True)
class MaterializedEdge:
    id: str
    tenant_id: str
    from_entity_id: str
    to_entity_id: str
    edge_type: str
    source: str
    source_id: str
    source_ref: str | None = None
    properties: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


class SourceEventMaterializer(BaseRepository):
    """Create the first-order entities and edges implied by normalized source events."""

    async def materialize(self, event: IngestEventRecord) -> None:
        """Best-effort materialization for Phase 1 E2E-observable source events."""
        if event.source not in PHASE_1_MATERIALIZED_SOURCES:
            return

        entities, edges = _materialized_rows(event)
        if self._dialect == "postgres":
            async with with_tenant(self._db, event.tenant_id) as conn:
                for entity in entities:
                    await self._upsert_entity(entity, conn=conn)
                for edge in edges:
                    await self._upsert_edge(edge, conn=conn)
            return

        for entity in entities:
            await self._upsert_entity(entity)
        for edge in edges:
            await self._upsert_edge(edge)

    async def _upsert_entity(self, entity: MaterializedEntity, *, conn: Any | None = None) -> None:
        columns = (
            "id",
            "tenant_id",
            "entity_type",
            "slug",
            "display_name",
            "aliases",
            "properties",
            "metadata",
            "source",
            "source_id",
            "source_ref",
            "visibility_scope",
            "compiled_truth_dirty",
        )
        update_columns: tuple[str, ...] = ()
        if not entity.insert_only:
            update_columns = (
                "display_name",
                "properties",
                "metadata",
                "source",
                "source_id",
                "source_ref",
                "visibility_scope",
                "compiled_truth_dirty",
            )
        await self._execute_materializer_query(
            upsert_sql(
                table="entities",
                insert_columns=columns,
                conflict_columns=("tenant_id", "entity_type", "slug"),
                update_columns=update_columns,
                dialect=self._dialect,
            ),
            (
                entity.id,
                entity.tenant_id,
                entity.entity_type,
                entity.slug,
                entity.display_name,
                _json_dumps(()),
                _json_dumps(entity.properties),
                _json_dumps(entity.metadata),
                entity.source,
                entity.source_id,
                entity.source_ref,
                _json_dumps(entity.visibility_scope or {}),
                True,
            ),
            conn=conn,
        )

    async def _upsert_edge(self, edge: MaterializedEdge, *, conn: Any | None = None) -> None:
        columns = (
            "id",
            "tenant_id",
            "from_entity_id",
            "to_entity_id",
            "edge_type",
            "confidence",
            "source",
            "source_id",
            "source_ref",
            "properties",
            "metadata",
        )
        await self._execute_materializer_query(
            upsert_sql(
                table="edges",
                insert_columns=columns,
                conflict_columns=(
                    "tenant_id",
                    "source",
                    "source_id",
                    "from_entity_id",
                    "to_entity_id",
                    "edge_type",
                ),
                update_columns=("confidence", "source_ref", "properties", "metadata"),
                dialect=self._dialect,
            ),
            (
                edge.id,
                edge.tenant_id,
                edge.from_entity_id,
                edge.to_entity_id,
                edge.edge_type,
                "1.0000",
                edge.source,
                edge.source_id,
                edge.source_ref,
                _json_dumps(edge.properties),
                _json_dumps(edge.metadata),
            ),
            conn=conn,
        )

    async def _execute_materializer_query(
        self,
        query: str,
        args: tuple[Any, ...],
        *,
        conn: Any | None = None,
    ) -> None:
        if conn is not None:
            await conn.execute(translate_placeholders(query, len(args)), *args)
            return
        await self._execute(query, args)


def _materialized_rows(
    event: IngestEventRecord,
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    normalized = event.payload.get("normalized_event")
    payload = normalized.get("payload", {}) if isinstance(normalized, dict) else {}
    if not isinstance(payload, dict):
        return (), ()

    if event.source == "teams":
        return _teams_rows(event, payload)
    if event.source == "outlook_calendar":
        return _outlook_calendar_rows(event, payload)
    if event.source == "outlook_mailbox":
        return _outlook_mailbox_rows(event, payload)
    if event.source == "circleback":
        return _circleback_rows(event, payload)
    if event.source == "figma":
        return _figma_rows(event, payload)
    if event.source == "railway":
        return _railway_rows(event, payload)
    if event.source == "github":
        return _github_rows(event, payload)
    if event.source == "linear":
        return _linear_rows(event, payload)
    if event.source == "notion":
        return _notion_rows(event, payload)
    if event.source == "slack":
        return _slack_rows(event, payload)
    return (), ()


def _teams_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    visibility_scope = _visibility_scope(event, payload)
    message_id = str(payload.get("message_id") or event.source_event_id)
    source_entity = _source_entity(
        event,
        entity_type="artifact",
        slug_prefix="teams-message",
        source_key=message_id,
        display_name=f"Teams message {message_id}",
        subtype="teams_message",
        visibility_scope=visibility_scope,
    )

    if payload.get("chat_id"):
        container_key = str(payload["chat_id"])
        container = _container_entity(
            event,
            slug_prefix="teams-chat",
            source_key=container_key,
            display_name=f"Teams chat {container_key}",
            subtype="teams_chat",
            visibility_scope=visibility_scope,
        )
    else:
        team_id = str(payload.get("team_id") or "unknown-team")
        channel_id = str(payload.get("channel_id") or "unknown-channel")
        container_key = f"{team_id}:{channel_id}"
        container = _container_entity(
            event,
            slug_prefix="teams-channel",
            source_key=container_key,
            display_name=f"Teams channel {channel_id}",
            subtype="teams_channel",
            visibility_scope=visibility_scope,
        )

    edge = _edge(
        event,
        source_entity.id,
        container.id,
        "TEAMS_MESSAGE_IN",
        {"visibility_scope": visibility_scope},
    )
    return (source_entity, container), (edge,)


def _outlook_calendar_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    visibility_scope = _visibility_scope(event, payload)
    event_id = str(payload.get("event_id") or event.source_event_id)
    resource_data = payload.get("resource_data")
    subject = ""
    if isinstance(resource_data, dict):
        subject = str(resource_data.get("subject") or "")
    meeting = MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, event_id, "meeting"),
        tenant_id=event.tenant_id,
        entity_type="meeting",
        slug=_slug("outlook-meeting", event_id),
        display_name=subject or f"Outlook meeting {event_id}",
        properties=_calendar_meeting_properties(event, payload, event_id=event_id, subject=subject),
        metadata={"materialized_from": "ingest_event", "source": event.source},
        source=event.source,
        source_id=event_id,
        source_ref=str(payload.get("web_link") or event.source_ref or ""),
        visibility_scope=visibility_scope,
    )

    people = _calendar_people(event, payload)
    edges = tuple(
        _edge(
            event,
            person.id,
            meeting.id,
            "CALENDAR_INVITEE",
            {"visibility_scope": visibility_scope},
        )
        for person in people
    )
    return (meeting, *people), edges


def _notion_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    if _looks_like_meeting_notes(payload):
        return _notion_meeting_rows(event, payload)
    page_id = str(payload.get("page_id") or payload.get("notion_page_id") or event.source_event_id)
    visibility_scope = _visibility_scope(event, payload) or {
        "scope": "notion_integration_access",
        "workspace_id": str(payload.get("workspace_id") or ""),
        "page_id": page_id,
        "restricted": True,
    }
    title = _meeting_title(payload, fallback=f"Notion page {page_id}")
    page = _source_entity(
        event,
        entity_type="artifact",
        slug_prefix="notion-page",
        source_key=page_id,
        display_name=title,
        subtype="notion_page",
        visibility_scope=visibility_scope,
    )
    properties = {
        **page.properties,
        **_notion_page_properties(event, payload, page_id=page_id, title=title),
    }
    return (MaterializedEntity(**{**page.__dict__, "properties": properties}),), ()


def _notion_meeting_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    if not _looks_like_meeting_notes(payload):
        return (), ()
    page_id = str(payload.get("page_id") or payload.get("notion_page_id") or event.source_event_id)
    return _meeting_note_rows(
        event,
        payload,
        source_key=page_id,
        slug_prefix="notion-meeting",
        subtype="notion_meeting_notes",
        source_field="notion_page_id",
        source_value=page_id,
        source_label="Notion meeting notes",
        source_system="notion",
        edge_type="ATTENDED",
    )


def _notion_page_properties(
    event: IngestEventRecord,
    payload: dict[str, Any],
    *,
    page_id: str,
    title: str,
) -> dict[str, Any]:
    text = payload.get("text") if isinstance(payload.get("text"), str) else ""
    archived = bool(payload.get("archived", False))
    in_trash = bool(payload.get("in_trash", False))
    active = not (archived or in_trash)
    properties: dict[str, Any] = {
        "source_system": "notion",
        "page_id": page_id,
        "title": title,
        "url": payload.get("url") or event.source_ref,
        "last_edited_time": payload.get("last_edited_time"),
        "created_time": payload.get("created_time"),
        "active": active,
        "lifecycle": {
            "active": active,
            "status": _notion_lifecycle_status(archived=archived, in_trash=in_trash),
        },
        "content": {
            "has_text": bool(text.strip()),
            "text_length": len(text),
            "block_count": _notion_block_count(payload.get("blocks")),
            "block_types": _notion_block_types(payload.get("blocks")),
        },
    }
    parent = _notion_parent_properties(payload.get("parent"))
    if parent:
        properties["parent"] = parent
    return properties


def _notion_lifecycle_status(*, archived: bool, in_trash: bool) -> str:
    if in_trash:
        return "trashed"
    if archived:
        return "archived"
    return "active"


def _notion_block_count(value: Any) -> int:
    return len(value) if isinstance(value, list) else 0


def _notion_block_types(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    types: list[str] = []
    for block in value:
        if not isinstance(block, dict):
            continue
        block_type = block.get("type")
        if isinstance(block_type, str) and block_type and block_type not in types:
            types.append(block_type)
    return types[:20]


def _notion_parent_properties(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    parent_type = value.get("type")
    if not isinstance(parent_type, str) or not parent_type:
        return {}
    properties: dict[str, Any] = {"type": parent_type}
    for key in ("page_id", "database_id", "workspace"):
        item = value.get(key)
        if isinstance(item, str) and item:
            properties[key] = item
    return properties


def _slack_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    if _looks_like_slack_canvas_meeting(event, payload):
        return _slack_meeting_rows(event, payload)
    channel = str(payload.get("channel") or event.provenance.get("channel") or "")
    ts = str(payload.get("ts") or event.source_event_id)
    message_key = f"{channel}:{ts}" if channel else event.source_event_id
    visibility_scope = _visibility_scope(event, payload) or _slack_message_visibility_scope(
        event,
        payload,
    )
    text = str(payload.get("text") or payload.get("raw_text") or "").strip()
    normalized = event.payload.get("normalized_event")
    action = normalized.get("action") if isinstance(normalized, dict) else None
    message = _source_entity(
        event,
        entity_type="artifact",
        slug_prefix="slack-message",
        source_key=message_key,
        display_name=f"Slack message {ts}",
        subtype="slack_message",
        visibility_scope=visibility_scope,
    )
    properties = {
        **message.properties,
        "source_system": "slack",
        "channel": channel,
        "channel_type": payload.get("channel_type") or event.provenance.get("channel_type"),
        "user": payload.get("user"),
        "content": {
            "has_text": bool(text),
            "text_length": len(text),
        },
        "ts": ts,
        "thread_ts": payload.get("thread_ts"),
        "action": action,
    }
    entities: tuple[MaterializedEntity, ...] = (
        MaterializedEntity(**{**message.__dict__, "properties": properties}),
    )
    if not channel:
        return entities, ()
    container = _container_entity(
        event,
        slug_prefix=_slack_container_slug_prefix(payload),
        source_key=channel,
        display_name=_slack_container_display_name(payload, channel),
        subtype=_slack_container_subtype(payload),
        visibility_scope=visibility_scope,
    )
    edge = _edge(
        event,
        message.id,
        container.id,
        "SLACK_MESSAGE_IN",
        {"visibility_scope": visibility_scope},
    )
    return (*entities, container), (edge,)


def _slack_meeting_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    if not _looks_like_slack_canvas_meeting(event, payload):
        return (), ()
    canvas_id = str(
        payload.get("canvas_id") or payload.get("slack_canvas_id") or event.source_event_id
    )
    return _meeting_note_rows(
        event,
        payload,
        source_key=canvas_id,
        slug_prefix="slack-canvas-meeting",
        subtype="slack_canvas_meeting_notes",
        source_field="slack_canvas_id",
        source_value=canvas_id,
        source_label="Slack canvas",
        source_system="slack",
        edge_type="ATTENDED",
    )


def _circleback_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    meeting_id = _circleback_meeting_id(event, payload)
    visibility_scope = _circleback_visibility_scope(event, payload)
    title = _meeting_title(payload, fallback=f"Meeting {meeting_id}")
    source_ref = _meeting_source_ref(event, payload)
    attendees = _unique_meeting_attendees(_meeting_attendees(payload))
    meeting = MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, meeting_id, "meeting"),
        tenant_id=event.tenant_id,
        entity_type="meeting",
        slug=_slug("meeting", meeting_id),
        display_name=title[:255],
        properties=_circleback_meeting_properties(
            event=event,
            payload=payload,
            meeting_id=meeting_id,
            title=title,
            source_ref=source_ref,
            attendees=attendees,
        ),
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
            "phase": "phase_1_source_parity",
            "provenance": {
                "adapter": "circleback",
                "event_type": event.event_type,
                "source_ref": source_ref,
            },
        },
        source=event.source,
        source_id=meeting_id,
        source_ref=source_ref,
        visibility_scope=visibility_scope,
    )
    people = tuple(_meeting_person_entity(event, attendee) for attendee in attendees)
    edges = tuple(
        _circleback_participant_edge(event, person, meeting, visibility_scope) for person in people
    )
    return (meeting, *people), edges


def _meeting_note_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
    *,
    source_key: str,
    slug_prefix: str,
    subtype: str,
    source_field: str,
    source_value: str,
    source_label: str,
    source_system: str,
    edge_type: str,
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    visibility_scope = _meeting_visibility_scope(event, payload)
    title = _meeting_title(payload, fallback=f"Meeting notes {source_value}")
    meeting_id = str(payload.get("meeting_id") or source_value)
    source_ref = _meeting_source_ref(event, payload)
    attendees = _unique_meeting_attendees(_meeting_attendees(payload))
    meeting = MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, source_key, "meeting"),
        tenant_id=event.tenant_id,
        entity_type="meeting",
        slug=_slug(slug_prefix, meeting_id),
        display_name=title[:255],
        properties=_meeting_note_properties(
            event=event,
            payload=payload,
            meeting_id=meeting_id,
            title=title,
            subtype=subtype,
            source_field=source_field,
            source_value=source_value,
            source_label=source_label,
            source_system=source_system,
            source_ref=source_ref,
            attendees=attendees,
        ),
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
            "phase": "phase_3_meeting_intelligence",
        },
        source=event.source,
        source_id=source_key,
        source_ref=source_ref,
        visibility_scope=visibility_scope,
    )
    people = tuple(_meeting_person_entity(event, attendee) for attendee in attendees)
    edges = tuple(
        _edge(
            event,
            person.id,
            meeting.id,
            edge_type,
            {"visibility_scope": visibility_scope, "source_system": source_system},
        )
        for person in people
    )
    return (meeting, *people), edges


def _outlook_mailbox_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    visibility_scope = _visibility_scope(event, payload)
    message_id = str(payload.get("message_id") or event.source_event_id)
    subject = str(payload.get("subject") or "")
    artifact = _source_entity(
        event,
        entity_type="artifact",
        slug_prefix="outlook-email",
        source_key=message_id,
        display_name=subject or f"Outlook email {message_id}",
        subtype="email",
        visibility_scope=visibility_scope,
    )
    people = tuple(_person_entity(event, email) for email in _mailbox_participant_emails(payload))
    edges = tuple(
        _edge(
            event,
            person.id,
            artifact.id,
            "EMAIL_PARTICIPANT",
            {"visibility_scope": visibility_scope},
        )
        for person in people
    )
    return (artifact, *people), edges


def _figma_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    visibility_scope = _visibility_scope(event, payload)
    file_key = str(payload.get("file_key") or "unknown-file")
    event_kind = event.event_type.removeprefix("figma_") or "update"
    resource = payload.get("resource")
    display_name = f"Figma {event_kind} {file_key}"
    if isinstance(resource, dict):
        display_name = str(resource.get("name") or resource.get("message") or display_name)
    artifact = _source_entity(
        event,
        entity_type="artifact",
        slug_prefix=f"figma-{event_kind}",
        source_key=str(payload.get("comment_id") or payload.get("version_id") or file_key),
        display_name=display_name,
        subtype=f"figma_{event_kind}",
        visibility_scope=visibility_scope,
    )
    people = _actor_people(event, payload)
    edges = tuple(
        _edge(
            event,
            person.id,
            artifact.id,
            "FIGMA_TOUCHPOINT",
            {"visibility_scope": visibility_scope},
        )
        for person in people
    )
    return (artifact, *people), edges


def _railway_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    visibility_scope = _visibility_scope(event, payload)
    deployment_id = str(payload.get("deployment_id") or event.source_event_id)
    service_name = str(payload.get("service_name") or payload.get("service_id") or "service")
    status = str(payload.get("status") or "unknown")
    artifact = _source_entity(
        event,
        entity_type="artifact",
        slug_prefix="railway-deployment",
        source_key=deployment_id,
        display_name=f"Railway {service_name} {status}",
        subtype="railway_deployment",
        visibility_scope=visibility_scope,
    )
    people = _actor_people(event, payload)
    edges = tuple(
        _edge(
            event,
            person.id,
            artifact.id,
            "RAILWAY_DEPLOYED",
            {"visibility_scope": visibility_scope},
        )
        for person in people
    )
    return (artifact, *people), edges


def _github_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    if event.event_type == "issues":
        return _github_issue_rows(event, payload)

    if event.event_type in {
        "issue_comment",
        "pull_request_review_comment",
        "pull_request_review",
    }:
        # Plain issue comments (no pull_request marker) materialize as
        # github_issue_comment; PR-attached comments keep the PR path.
        if event.event_type == "issue_comment":
            raw_event = event.payload.get("raw_event")
            if not isinstance(raw_event, dict):
                raw_event = payload
            issue = raw_event.get("issue") if isinstance(raw_event, dict) else None
            if isinstance(issue, dict) and not isinstance(issue.get("pull_request"), dict):
                return _github_plain_issue_comment_rows(event, payload)
        return _github_pr_conversation_rows(event, payload)

    if event.event_type != "pull_request":
        return (), ()
    raw_event = event.payload.get("raw_event")
    if not isinstance(raw_event, dict):
        raw_event = payload
    pull_request = raw_event.get("pull_request")
    if not isinstance(pull_request, dict):
        return (), ()

    repository = raw_event.get("repository")
    repo = repository if isinstance(repository, dict) else {}
    number = _github_pr_number(pull_request)
    if number is None:
        return (), ()

    repo_full_name = str(repo.get("full_name") or "").strip()
    if not repo_full_name:
        repo_full_name = _github_pr_repo_full_name(pull_request)
    source_key = _github_pr_source_key(repo_full_name, number)
    source_ref = str(pull_request.get("html_url") or event.source_ref or "")
    visibility_scope = _github_visibility_scope(event, payload, repo)
    decision_refs = _extract_decision_references(raw_event, pull_request)
    artifact = MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, source_key, "artifact"),
        tenant_id=event.tenant_id,
        entity_type="artifact",
        slug=_github_pr_slug(repo_full_name, number),
        display_name=_github_pr_display_name(pull_request, repo_full_name, number),
        properties=_github_pr_properties(
            event=event,
            pull_request=pull_request,
            repository=repo,
            source_key=source_key,
            decision_refs=decision_refs,
        ),
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
            "phase": "phase_2a_pr_companion",
            "provenance": {
                "adapter": "github",
                "event_type": event.event_type,
                "action": raw_event.get("action"),
                "delivery": event.provenance.get("delivery"),
                "source_ref": source_ref or None,
            },
        },
        source=event.source,
        source_id=source_key,
        source_ref=source_ref or event.source_ref,
        visibility_scope=visibility_scope,
    )

    decisions = tuple(
        _github_decision_entity(event, decision_ref, visibility_scope=visibility_scope)
        for decision_ref in decision_refs
    )
    edges = tuple(
        _github_decision_edge(event, artifact, decision, decision_ref)
        for decision, decision_ref in zip(decisions, decision_refs, strict=True)
    )
    return (artifact, *decisions), edges


def _github_issue_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    """Materialize a plain GitHub Issue (not a PR) into org-brain."""
    raw_event = event.payload.get("raw_event")
    if not isinstance(raw_event, dict):
        raw_event = payload
    issue = raw_event.get("issue")
    if not isinstance(issue, dict):
        return (), ()
    if isinstance(issue.get("pull_request"), dict):
        return (), ()

    repository = raw_event.get("repository")
    repo = repository if isinstance(repository, dict) else {}
    repo_full_name = str(repo.get("full_name") or "").strip()
    if not repo_full_name:
        repo_full_name = _github_repo_full_name_from_event(event, repo)
    number = issue.get("number")
    if isinstance(number, str) and number.isdigit():
        number = int(number)
    if not isinstance(number, int):
        return (), ()

    source_key = f"github-issue:{repo_full_name}#{number}"[:255]
    source_ref = str(issue.get("html_url") or event.source_ref or "")
    visibility_scope = _github_visibility_scope(event, payload, repo)
    title = str(issue.get("title") or f"{repo_full_name}#{number}")
    action = raw_event.get("action")
    action_s = action.strip().lower() if isinstance(action, str) else None
    active = action_s not in {"deleted"}
    artifact = MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, source_key, "artifact"),
        tenant_id=event.tenant_id,
        entity_type="artifact",
        slug=f"github-issue-{repo_full_name.replace('/', '-')}-{number}"[:255],
        display_name=title,
        properties={
            "subtype": "github_issue",
            "repo_full_name": repo_full_name,
            "issue_number": number,
            "state": issue.get("state"),
            "state_reason": issue.get("state_reason"),
            "html_url": source_ref,
            "action": action_s,
            "active": active,
            "source_key": source_key,
        },
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
            "phase": "github_issues_phase_a",
            "provenance": {
                "adapter": "github",
                "event_type": event.event_type,
                "action": action_s,
                "delivery": event.provenance.get("delivery"),
                "source_ref": source_ref or None,
            },
        },
        source=event.source,
        source_id=source_key,
        source_ref=source_ref or event.source_ref,
        visibility_scope=visibility_scope,
    )
    return (artifact,), ()


def _github_plain_issue_comment_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    """Materialize a conversation comment on a plain GitHub Issue."""
    raw_event = event.payload.get("raw_event")
    if not isinstance(raw_event, dict):
        raw_event = payload
    issue = raw_event.get("issue")
    comment = raw_event.get("comment")
    if not isinstance(issue, dict) or not isinstance(comment, dict):
        return (), ()
    if isinstance(issue.get("pull_request"), dict):
        return (), ()

    repository = raw_event.get("repository")
    repo = repository if isinstance(repository, dict) else {}
    repo_full_name = str(repo.get("full_name") or "").strip()
    if not repo_full_name:
        repo_full_name = _github_repo_full_name_from_event(event, repo)
    number = issue.get("number")
    if isinstance(number, str) and number.isdigit():
        number = int(number)
    comment_id = comment.get("id")
    if not isinstance(number, int) or comment_id is None:
        return (), ()

    source_key = f"github-issue-comment:{comment_id}"[:255]
    source_ref = str(comment.get("html_url") or event.source_ref or "")
    visibility_scope = _github_visibility_scope(event, payload, repo)
    action = raw_event.get("action")
    action_s = action.strip().lower() if isinstance(action, str) else None
    active = action_s not in {"deleted"}
    artifact = MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, source_key, "artifact"),
        tenant_id=event.tenant_id,
        entity_type="artifact",
        slug=f"github-issue-comment-{comment_id}"[:255],
        display_name=f"Issue comment on {repo_full_name}#{number}",
        properties={
            "subtype": "github_issue_comment",
            "repo_full_name": repo_full_name,
            "issue_number": number,
            "github_comment_id": comment_id,
            "html_url": source_ref,
            "action": action_s,
            "active": active,
            "source_key": source_key,
        },
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
            "phase": "github_issues_phase_a",
            "provenance": {
                "adapter": "github",
                "event_type": event.event_type,
                "action": action_s,
                "delivery": event.provenance.get("delivery"),
                "source_ref": source_ref or None,
            },
        },
        source=event.source,
        source_id=source_key,
        source_ref=source_ref or event.source_ref,
        visibility_scope=visibility_scope,
    )
    return (artifact,), ()


def _github_pr_conversation_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    raw_event = event.payload.get("raw_event")
    if not isinstance(raw_event, dict):
        raw_event = payload

    repository = raw_event.get("repository")
    repo = repository if isinstance(repository, dict) else {}
    repo_full_name = _github_repo_full_name_from_event(event, repo)
    pr_number = _github_conversation_pr_number(event, raw_event)
    if pr_number is None:
        return (), ()

    item = _github_conversation_item(event.event_type, raw_event)
    if item is None:
        return (), ()
    item_id = _github_conversation_item_id(item)
    if not item_id:
        return (), ()

    kind = _github_conversation_kind(event.event_type)
    subtype = _github_conversation_subtype(kind)
    source_key = _github_conversation_source_key(kind, item_id)
    source_ref = str(item.get("html_url") or event.source_ref or "")
    visibility_scope = _github_visibility_scope(event, payload, repo)
    action = _github_conversation_action(event, raw_event)
    removed = _github_conversation_is_removed(event.event_type, item, action)
    comment = MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, source_key, "artifact"),
        tenant_id=event.tenant_id,
        entity_type="artifact",
        slug=_github_conversation_slug(kind, item_id),
        display_name=_github_conversation_display_name(kind, repo_full_name, pr_number),
        properties=_github_conversation_properties(
            event=event,
            item=item,
            kind=kind,
            subtype=subtype,
            source_key=source_key,
            repo=repo,
            repo_full_name=repo_full_name,
            pr_number=pr_number,
            pr_url=_github_pr_url(raw_event, repo_full_name, pr_number),
            action=action,
            active=not removed,
        ),
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
            "phase": "phase_1_source_parity",
            "provenance": {
                "adapter": "github",
                "event_type": event.event_type,
                "action": raw_event.get("action"),
                "delivery": event.provenance.get("delivery"),
                "source_ref": source_ref or None,
            },
        },
        source=event.source,
        source_id=source_key,
        source_ref=source_ref,
        visibility_scope=visibility_scope,
    )
    thread = _github_pr_thread_entity(
        event,
        repo_full_name=repo_full_name,
        pr_number=pr_number,
        pr_url=_github_pr_url(raw_event, repo_full_name, pr_number),
        visibility_scope=visibility_scope,
    )
    edge = _github_conversation_edge(
        event,
        comment,
        thread,
        kind,
        visibility_scope,
        action=action,
        active=not removed,
    )
    return (comment, thread), (edge,)


def _linear_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    if event.event_type == "comment":
        return _linear_comment_rows(event, payload)
    if event.event_type == "project":
        return _linear_project_rows(event, payload)
    if event.event_type == "cycle":
        return _linear_cycle_rows(event, payload)
    if event.event_type == "label":
        return _linear_label_rows(event, payload)
    if event.event_type != "issue":
        return (), ()

    issue_id = str(payload.get("id") or event.provenance.get("data_id") or "").strip()
    if not issue_id:
        return (), ()

    raw_event = event.payload.get("raw_event")
    data = raw_event.get("data") if isinstance(raw_event, dict) else {}
    raw_issue = data if isinstance(data, dict) else {}
    identifier = str(raw_issue.get("identifier") or payload.get("identifier") or "").strip()
    source_key = _linear_issue_source_key(issue_id)
    visibility_scope = _linear_visibility_scope(event, payload, raw_issue)
    issue = MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, source_key, "artifact"),
        tenant_id=event.tenant_id,
        entity_type="artifact",
        slug=_linear_issue_slug(issue_id),
        display_name=_linear_issue_display_name(identifier, issue_id),
        properties=_linear_issue_properties(
            event=event,
            payload=payload,
            raw_issue=raw_issue,
            issue_id=issue_id,
            identifier=identifier,
            source_key=source_key,
        ),
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
            "phase": "phase_1_source_parity",
            "provenance": {
                "adapter": "linear",
                "event_type": event.event_type,
                "action": _event_action(event),
                "source_ref": event.source_ref,
            },
        },
        source=event.source,
        source_id=source_key,
        source_ref=str(payload.get("url") or event.source_ref or ""),
        visibility_scope=visibility_scope,
    )

    containers = _linear_container_entities(event, payload, raw_issue, visibility_scope)
    assignee = _linear_assignee_person(event, payload)
    entities = (issue, *containers, *((assignee,) if assignee is not None else ()))
    edges = [
        _edge(
            event,
            issue.id,
            container.id,
            _linear_container_edge_type(container),
            {"visibility_scope": visibility_scope},
        )
        for container in containers
    ]
    if assignee is not None:
        edges.append(
            _edge(
                event,
                assignee.id,
                issue.id,
                "LINEAR_ASSIGNED",
                {"visibility_scope": visibility_scope},
            )
        )
    return entities, tuple(edges)


def _linear_comment_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    raw_event = event.payload.get("raw_event")
    data = raw_event.get("data") if isinstance(raw_event, dict) else {}
    raw_comment = data if isinstance(data, dict) else {}
    comment_id = str(raw_comment.get("id") or payload.get("id") or "").strip()
    if not comment_id:
        return (), ()

    raw_issue = _linear_comment_issue(raw_comment)
    issue_id = _linear_comment_issue_id(raw_comment, raw_issue)
    if not issue_id:
        return (), ()

    issue_identifier = _linear_comment_issue_identifier(raw_comment, raw_issue)
    source_key = _linear_comment_source_key(comment_id)
    issue_source_key = _linear_issue_source_key(issue_id)
    thread_source_key = _linear_issue_thread_source_key(issue_id)
    visibility_scope = _linear_visibility_scope(event, payload, raw_issue)
    action = _event_action(event)
    active = _linear_comment_is_active(raw_comment, action)
    source_ref = str(raw_comment.get("url") or payload.get("url") or event.source_ref or "")
    comment = MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, source_key, "artifact"),
        tenant_id=event.tenant_id,
        entity_type="artifact",
        slug=_linear_comment_slug(comment_id),
        display_name=_linear_comment_display_name(issue_identifier, issue_id),
        properties=_linear_comment_properties(
            event=event,
            raw_comment=raw_comment,
            raw_issue=raw_issue,
            comment_id=comment_id,
            source_key=source_key,
            issue_id=issue_id,
            issue_identifier=issue_identifier,
            issue_source_key=issue_source_key,
            action=action,
            active=active,
        ),
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
            "phase": "phase_1_source_parity",
            "provenance": {
                "adapter": "linear",
                "event_type": event.event_type,
                "action": action,
                "source_ref": event.source_ref,
            },
        },
        source=event.source,
        source_id=source_key,
        source_ref=source_ref,
        visibility_scope=visibility_scope,
    )
    thread = _linear_issue_thread_entity(
        event,
        raw_issue=raw_issue,
        issue_id=issue_id,
        issue_identifier=issue_identifier,
        source_key=thread_source_key,
        visibility_scope=visibility_scope,
    )
    edge = _linear_comment_edge(
        event,
        comment,
        thread,
        visibility_scope,
        action=action,
        active=active,
    )
    return (comment, thread), (edge,)


def _linear_project_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    raw_project = _linear_raw_data(event)
    project_id = _linear_data_id(event, payload, raw_project)
    if not project_id:
        return (), ()
    source_key = _linear_project_source_key(project_id)
    visibility_scope = _linear_metadata_visibility_scope(
        event,
        payload,
        raw_project,
        project_id=project_id,
    )
    project = MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, project_id, "linear_project"),
        tenant_id=event.tenant_id,
        entity_type="artifact",
        slug=_slug("linear-project", project_id),
        display_name=_linear_project_display_name(raw_project, payload, project_id),
        properties=_linear_project_properties(
            event=event,
            payload=payload,
            raw_project=raw_project,
            project_id=project_id,
            source_key=source_key,
        ),
        metadata=_linear_metadata(event),
        source=event.source,
        source_id=source_key,
        source_ref=_linear_source_ref(event, payload, raw_project),
        visibility_scope=visibility_scope,
    )
    team = _linear_team_entity(event, payload, raw_project, visibility_scope)
    if team is None:
        return (project,), ()
    edge = _linear_metadata_edge(
        event,
        project,
        team,
        "LINEAR_PROJECT_IN_TEAM",
        visibility_scope,
    )
    return (project, team), (edge,)


def _linear_cycle_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    raw_cycle = _linear_raw_data(event)
    cycle_id = _linear_data_id(event, payload, raw_cycle)
    if not cycle_id:
        return (), ()
    source_key = _linear_cycle_source_key(cycle_id)
    visibility_scope = _linear_metadata_visibility_scope(event, payload, raw_cycle)
    cycle = MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, source_key, "artifact"),
        tenant_id=event.tenant_id,
        entity_type="artifact",
        slug=_slug("linear-cycle", cycle_id),
        display_name=_linear_cycle_display_name(raw_cycle, payload, cycle_id),
        properties=_linear_cycle_properties(
            event=event,
            payload=payload,
            raw_cycle=raw_cycle,
            cycle_id=cycle_id,
            source_key=source_key,
        ),
        metadata=_linear_metadata(event),
        source=event.source,
        source_id=source_key,
        source_ref=_linear_source_ref(event, payload, raw_cycle),
        visibility_scope=visibility_scope,
    )
    team = _linear_team_entity(event, payload, raw_cycle, visibility_scope)
    if team is None:
        return (cycle,), ()
    edge = _linear_metadata_edge(
        event,
        cycle,
        team,
        "LINEAR_CYCLE_IN_TEAM",
        visibility_scope,
    )
    return (cycle, team), (edge,)


def _linear_label_rows(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[tuple[MaterializedEntity, ...], tuple[MaterializedEdge, ...]]:
    raw_label = _linear_raw_data(event)
    label_id = _linear_data_id(event, payload, raw_label)
    if not label_id:
        return (), ()
    source_key = _linear_label_source_key(label_id)
    visibility_scope = _linear_metadata_visibility_scope(event, payload, raw_label)
    label = MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, source_key, "artifact"),
        tenant_id=event.tenant_id,
        entity_type="artifact",
        slug=_slug("linear-label", label_id),
        display_name=_linear_label_display_name(raw_label, payload, label_id),
        properties=_linear_label_properties(
            event=event,
            payload=payload,
            raw_label=raw_label,
            label_id=label_id,
            source_key=source_key,
        ),
        metadata=_linear_metadata(event),
        source=event.source,
        source_id=source_key,
        source_ref=_linear_source_ref(event, payload, raw_label),
        visibility_scope=visibility_scope,
    )
    team = _linear_team_entity(event, payload, raw_label, visibility_scope)
    if team is None:
        return (label,), ()
    edge = _linear_metadata_edge(
        event,
        label,
        team,
        "LINEAR_LABEL_IN_TEAM",
        visibility_scope,
    )
    return (label, team), (edge,)


def _linear_issue_source_key(issue_id: str) -> str:
    return f"linear-issue:{issue_id}"[:255]


def _linear_issue_slug(issue_id: str) -> str:
    return _slug("linear-issue", issue_id)


def _linear_issue_display_name(
    identifier: str,
    issue_id: str,
) -> str:
    return (identifier or issue_id)[:255]


def _linear_issue_thread_source_key(issue_id: str) -> str:
    return f"linear-issue-thread:{issue_id}"[:255]


def _linear_comment_source_key(comment_id: str) -> str:
    return f"linear-comment:{comment_id}"[:255]


def _linear_project_source_key(project_id: str) -> str:
    return project_id[:255]


def _linear_cycle_source_key(cycle_id: str) -> str:
    return f"linear-cycle:{cycle_id}"[:255]


def _linear_label_source_key(label_id: str) -> str:
    return f"linear-label:{label_id}"[:255]


def _linear_comment_slug(comment_id: str) -> str:
    return _slug("linear-comment", comment_id)


def _linear_comment_display_name(
    issue_identifier: str,
    issue_id: str,
) -> str:
    issue_label = issue_identifier or issue_id
    return f"{issue_label} comment"[:255]


def _linear_project_display_name(
    raw_project: dict[str, Any],
    payload: dict[str, Any],
    project_id: str,
) -> str:
    return f"Linear project {_linear_name(raw_project, payload, project_id)}"[:255]


def _linear_cycle_display_name(
    raw_cycle: dict[str, Any],
    payload: dict[str, Any],
    cycle_id: str,
) -> str:
    value = raw_cycle.get("number")
    if isinstance(value, int | float | str) and str(value).strip():
        return f"Linear cycle {value}"[:255]
    return f"Linear cycle {_linear_name(raw_cycle, payload, cycle_id)}"[:255]


def _linear_label_display_name(
    raw_label: dict[str, Any],
    payload: dict[str, Any],
    label_id: str,
) -> str:
    return f"Linear label {_linear_name(raw_label, payload, label_id)}"[:255]


def _linear_issue_properties(
    *,
    event: IngestEventRecord,
    payload: dict[str, Any],
    raw_issue: dict[str, Any],
    issue_id: str,
    identifier: str,
    source_key: str,
) -> dict[str, Any]:
    state = payload.get("state")
    return {
        "subtype": "linear_issue",
        "source_system": "linear",
        "source_event_id": event.source_event_id,
        "source_key": source_key,
        "issue": {
            "id": issue_id,
            "identifier": identifier or None,
            "url": payload.get("url") or raw_issue.get("url") or event.source_ref,
            "priority": payload.get("priority"),
            "state": _linear_compact_dict(state),
            "labels": _linear_labels(payload.get("labels")),
            "team_id": payload.get("team_id") or _nested_string(raw_issue, "team", "id"),
            "team_key": payload.get("team_key") or _nested_string(raw_issue, "team", "key"),
            "project_id": _nested_string(raw_issue, "project", "id"),
            "creator_id": payload.get("creator_id"),
            "created_at": raw_issue.get("createdAt"),
            "updated_at": raw_issue.get("updatedAt"),
            "archived_at": raw_issue.get("archivedAt"),
        },
    }


def _linear_comment_properties(
    *,
    event: IngestEventRecord,
    raw_comment: dict[str, Any],
    raw_issue: dict[str, Any],
    comment_id: str,
    source_key: str,
    issue_id: str,
    issue_identifier: str,
    issue_source_key: str,
    action: str | None,
    active: bool,
) -> dict[str, Any]:
    author = raw_comment.get("user")
    raw_author = author if isinstance(author, dict) else {}
    return {
        "subtype": "linear_comment",
        "source_system": "linear",
        "source_event_id": event.source_event_id,
        "source_key": source_key,
        "active": active,
        "lifecycle": _linear_comment_lifecycle(action, active=active),
        "comment": {
            "id": comment_id,
            "url": raw_comment.get("url") or event.source_ref,
            "author_id": raw_author.get("id"),
            "author_name": raw_author.get("name"),
            "created_at": raw_comment.get("createdAt"),
            "updated_at": raw_comment.get("updatedAt"),
            "archived_at": raw_comment.get("archivedAt"),
        },
        "issue": {
            "id": issue_id,
            "identifier": issue_identifier or None,
            "source_key": issue_source_key,
            "url": raw_issue.get("url"),
            "team_id": _nested_string(raw_issue, "team", "id"),
            "team_key": _nested_string(raw_issue, "team", "key"),
            "project_id": _nested_string(raw_issue, "project", "id"),
        },
    }


def _linear_project_properties(
    *,
    event: IngestEventRecord,
    payload: dict[str, Any],
    raw_project: dict[str, Any],
    project_id: str,
    source_key: str,
) -> dict[str, Any]:
    action = _event_action(event)
    active = _linear_metadata_is_active(raw_project, action)
    return {
        "subtype": "linear_project",
        "source_system": "linear",
        "source_event_id": event.source_event_id,
        "source_key": source_key,
        "active": active,
        "lifecycle": _linear_metadata_lifecycle(action, active=active),
        "project": {
            "id": project_id,
            "name": _linear_name(raw_project, payload, project_id),
            "url": raw_project.get("url") or payload.get("url") or event.source_ref,
            "status": _linear_compact_dict(raw_project.get("status")),
            "state": _linear_compact_dict(raw_project.get("state")),
            "team_id": payload.get("team_id") or _nested_string(raw_project, "team", "id"),
            "team_key": payload.get("team_key") or _nested_string(raw_project, "team", "key"),
            "lead_id": _nested_string(raw_project, "lead", "id") or raw_project.get("leadId"),
            "created_at": raw_project.get("createdAt"),
            "updated_at": raw_project.get("updatedAt"),
            "archived_at": raw_project.get("archivedAt"),
            "start_date": raw_project.get("startDate"),
            "target_date": raw_project.get("targetDate"),
            "completed_at": raw_project.get("completedAt"),
            "canceled_at": raw_project.get("canceledAt"),
        },
    }


def _linear_cycle_properties(
    *,
    event: IngestEventRecord,
    payload: dict[str, Any],
    raw_cycle: dict[str, Any],
    cycle_id: str,
    source_key: str,
) -> dict[str, Any]:
    action = _event_action(event)
    active = _linear_metadata_is_active(raw_cycle, action)
    return {
        "subtype": "linear_cycle",
        "source_system": "linear",
        "source_event_id": event.source_event_id,
        "source_key": source_key,
        "active": active,
        "lifecycle": _linear_metadata_lifecycle(action, active=active),
        "cycle": {
            "id": cycle_id,
            "number": raw_cycle.get("number"),
            "name": _linear_optional_name(raw_cycle, payload),
            "url": raw_cycle.get("url") or payload.get("url") or event.source_ref,
            "team_id": payload.get("team_id") or _nested_string(raw_cycle, "team", "id"),
            "team_key": payload.get("team_key") or _nested_string(raw_cycle, "team", "key"),
            "starts_at": raw_cycle.get("startsAt"),
            "ends_at": raw_cycle.get("endsAt"),
            "completed_at": raw_cycle.get("completedAt"),
            "created_at": raw_cycle.get("createdAt"),
            "updated_at": raw_cycle.get("updatedAt"),
            "archived_at": raw_cycle.get("archivedAt"),
        },
    }


def _linear_label_properties(
    *,
    event: IngestEventRecord,
    payload: dict[str, Any],
    raw_label: dict[str, Any],
    label_id: str,
    source_key: str,
) -> dict[str, Any]:
    action = _event_action(event)
    active = _linear_metadata_is_active(raw_label, action)
    return {
        "subtype": "linear_label",
        "source_system": "linear",
        "source_event_id": event.source_event_id,
        "source_key": source_key,
        "active": active,
        "lifecycle": _linear_metadata_lifecycle(action, active=active),
        "label": {
            "id": label_id,
            "name": _linear_name(raw_label, payload, label_id),
            "color": raw_label.get("color"),
            "team_id": payload.get("team_id") or _nested_string(raw_label, "team", "id"),
            "team_key": payload.get("team_key") or _nested_string(raw_label, "team", "key"),
            "created_at": raw_label.get("createdAt"),
            "updated_at": raw_label.get("updatedAt"),
            "archived_at": raw_label.get("archivedAt"),
        },
    }


def _linear_issue_thread_entity(
    event: IngestEventRecord,
    *,
    raw_issue: dict[str, Any],
    issue_id: str,
    issue_identifier: str,
    source_key: str,
    visibility_scope: dict[str, Any],
) -> MaterializedEntity:
    return MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, source_key, "artifact"),
        tenant_id=event.tenant_id,
        entity_type="artifact",
        slug=_slug("linear-issue-thread", issue_id),
        display_name=f"{issue_identifier or issue_id} discussion"[:255],
        properties={
            "subtype": "linear_issue_thread",
            "source_system": "linear",
            "source_event_id": event.source_event_id,
            "source_key": source_key,
            "issue": {
                "id": issue_id,
                "identifier": issue_identifier or None,
                "source_key": _linear_issue_source_key(issue_id),
                "url": raw_issue.get("url"),
                "team_id": _nested_string(raw_issue, "team", "id"),
                "team_key": _nested_string(raw_issue, "team", "key"),
                "project_id": _nested_string(raw_issue, "project", "id"),
            },
        },
        metadata={"materialized_from": "ingest_event", "source": event.source},
        source=event.source,
        source_id=source_key,
        source_ref=str(raw_issue.get("url") or event.source_ref or ""),
        visibility_scope=visibility_scope,
    )


def _linear_comment_edge(
    event: IngestEventRecord,
    comment: MaterializedEntity,
    thread: MaterializedEntity,
    visibility_scope: dict[str, Any],
    *,
    action: str | None,
    active: bool,
) -> MaterializedEdge:
    edge_type = "LINEAR_COMMENT_ON_ISSUE"
    edge_source_id = _linear_comment_edge_source_id(comment, thread, edge_type)
    return MaterializedEdge(
        id=_stable_uuid(event.tenant_id, edge_source_id, comment.id, thread.id, edge_type),
        tenant_id=event.tenant_id,
        from_entity_id=comment.id,
        to_entity_id=thread.id,
        edge_type=edge_type,
        source=event.source,
        source_id=edge_source_id,
        source_ref=comment.source_ref or thread.source_ref or event.source_ref,
        properties={
            "visibility_scope": visibility_scope,
            "active": active,
            "lifecycle": _linear_comment_lifecycle(action, active=active),
        },
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
        },
    )


def _linear_comment_edge_source_id(
    comment: MaterializedEntity,
    thread: MaterializedEntity,
    edge_type: str,
) -> str:
    parts = (
        comment.source_id or comment.id,
        thread.source_id or thread.id,
        edge_type,
    )
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]
    return f"linear-comment-edge:{digest}"


def _linear_comment_issue(raw_comment: dict[str, Any]) -> dict[str, Any]:
    issue = raw_comment.get("issue")
    return issue if isinstance(issue, dict) else {}


def _linear_comment_issue_id(
    raw_comment: dict[str, Any],
    raw_issue: dict[str, Any],
) -> str:
    for value in (
        raw_issue.get("id"),
        raw_comment.get("issueId"),
        raw_comment.get("issue_id"),
    ):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _linear_comment_issue_identifier(
    raw_comment: dict[str, Any],
    raw_issue: dict[str, Any],
) -> str:
    for value in (
        raw_issue.get("identifier"),
        raw_comment.get("issueIdentifier"),
        raw_comment.get("issue_identifier"),
    ):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _linear_comment_is_active(
    raw_comment: dict[str, Any],
    action: str | None,
) -> bool:
    action_token = action.lower() if isinstance(action, str) else None
    if action_token in {"archive", "archived", "delete", "deleted", "remove", "removed"}:
        return False
    return not bool(raw_comment.get("archivedAt"))


def _linear_comment_lifecycle(
    action: str | None,
    *,
    active: bool,
) -> dict[str, Any]:
    return {
        "active": active,
        "status": "active" if active else "removed",
        "action": action,
    }


def _linear_metadata_edge(
    event: IngestEventRecord,
    source_entity: MaterializedEntity,
    team: MaterializedEntity,
    edge_type: str,
    visibility_scope: dict[str, Any],
) -> MaterializedEdge:
    edge_source_id = _linear_metadata_edge_source_id(source_entity, team, edge_type)
    return MaterializedEdge(
        id=_stable_uuid(event.tenant_id, edge_source_id, source_entity.id, team.id, edge_type),
        tenant_id=event.tenant_id,
        from_entity_id=source_entity.id,
        to_entity_id=team.id,
        edge_type=edge_type,
        source=event.source,
        source_id=edge_source_id,
        source_ref=source_entity.source_ref or team.source_ref or event.source_ref,
        properties={"visibility_scope": visibility_scope},
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
        },
    )


def _linear_metadata_edge_source_id(
    source_entity: MaterializedEntity,
    team: MaterializedEntity,
    edge_type: str,
) -> str:
    parts = (
        source_entity.source_id or source_entity.id,
        team.source_id or team.id,
        edge_type,
    )
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]
    return f"linear-metadata-edge:{digest}"


def _linear_team_entity(
    event: IngestEventRecord,
    payload: dict[str, Any],
    raw_data: dict[str, Any],
    visibility_scope: dict[str, Any],
) -> MaterializedEntity | None:
    team_id = str(payload.get("team_id") or _nested_string(raw_data, "team", "id") or "").strip()
    if not team_id:
        return None
    team_key = str(payload.get("team_key") or _nested_string(raw_data, "team", "key") or "")
    return _container_entity(
        event,
        slug_prefix="linear-team",
        source_key=team_id,
        display_name=f"Linear team {team_key or team_id}",
        subtype="linear_team",
        visibility_scope=visibility_scope,
    )


def _linear_metadata(
    event: IngestEventRecord,
) -> dict[str, Any]:
    return {
        "materialized_from": "ingest_event",
        "source": event.source,
        "source_event_id": event.source_event_id,
        "phase": "phase_1_source_parity",
        "provenance": {
            "adapter": "linear",
            "event_type": event.event_type,
            "action": _event_action(event),
            "source_ref": event.source_ref,
        },
    }


def _linear_raw_data(event: IngestEventRecord) -> dict[str, Any]:
    raw_event = event.payload.get("raw_event")
    data = raw_event.get("data") if isinstance(raw_event, dict) else {}
    return data if isinstance(data, dict) else {}


def _linear_data_id(
    event: IngestEventRecord,
    payload: dict[str, Any],
    raw_data: dict[str, Any],
) -> str:
    return str(
        raw_data.get("id") or payload.get("id") or event.provenance.get("data_id") or ""
    ).strip()


def _linear_name(
    raw_data: dict[str, Any],
    payload: dict[str, Any],
    fallback: str,
) -> str:
    return _linear_optional_name(raw_data, payload) or fallback


def _linear_optional_name(
    raw_data: dict[str, Any],
    payload: dict[str, Any],
) -> str | None:
    for value in (
        raw_data.get("name"),
        raw_data.get("title"),
        payload.get("title"),
        payload.get("name"),
    ):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _linear_source_ref(
    event: IngestEventRecord,
    payload: dict[str, Any],
    raw_data: dict[str, Any],
) -> str:
    return str(raw_data.get("url") or payload.get("url") or event.source_ref or "")


def _linear_metadata_visibility_scope(
    event: IngestEventRecord,
    payload: dict[str, Any],
    raw_data: dict[str, Any],
    *,
    project_id: str | None = None,
) -> dict[str, Any]:
    existing = _visibility_scope(event, payload)
    if existing:
        return existing
    return {
        "scope": "workspace",
        "source": "linear",
        "organization_id": event.provenance.get("organization_id"),
        "team_id": payload.get("team_id") or _nested_string(raw_data, "team", "id"),
        "project_id": project_id or _nested_string(raw_data, "project", "id"),
    }


def _linear_metadata_is_active(
    raw_data: dict[str, Any],
    action: str | None,
) -> bool:
    action_token = action.lower() if isinstance(action, str) else None
    if action_token in {"archive", "archived", "delete", "deleted", "remove", "removed"}:
        return False
    return not bool(raw_data.get("archivedAt"))


def _linear_metadata_lifecycle(
    action: str | None,
    *,
    active: bool,
) -> dict[str, Any]:
    return {
        "active": active,
        "status": "active" if active else "removed",
        "action": action,
    }


def _linear_visibility_scope(
    event: IngestEventRecord,
    payload: dict[str, Any],
    raw_issue: dict[str, Any],
) -> dict[str, Any]:
    existing = _visibility_scope(event, payload)
    if existing:
        return existing
    return {
        "scope": "workspace",
        "source": "linear",
        "organization_id": event.provenance.get("organization_id"),
        "team_id": payload.get("team_id") or _nested_string(raw_issue, "team", "id"),
        "project_id": _nested_string(raw_issue, "project", "id"),
    }


def _linear_container_entities(
    event: IngestEventRecord,
    payload: dict[str, Any],
    raw_issue: dict[str, Any],
    visibility_scope: dict[str, Any],
) -> tuple[MaterializedEntity, ...]:
    entities: list[MaterializedEntity] = []
    team_id = str(payload.get("team_id") or _nested_string(raw_issue, "team", "id") or "").strip()
    if team_id:
        team_key = str(payload.get("team_key") or _nested_string(raw_issue, "team", "key") or "")
        entities.append(
            _container_entity(
                event,
                slug_prefix="linear-team",
                source_key=team_id,
                display_name=f"Linear team {team_key or team_id}",
                subtype="linear_team",
                visibility_scope=visibility_scope,
            )
        )

    project_id = str(_nested_string(raw_issue, "project", "id") or "").strip()
    if project_id:
        project_name = str(_nested_string(raw_issue, "project", "name") or project_id)
        entities.append(
            _container_entity(
                event,
                slug_prefix="linear-project",
                source_key=project_id,
                display_name=f"Linear project {project_name}",
                subtype="linear_project",
                visibility_scope=visibility_scope,
                insert_only=True,
            )
        )
    return tuple(entities)


def _linear_container_edge_type(container: MaterializedEntity) -> str:
    subtype = container.properties.get("subtype")
    if subtype == "linear_project":
        return "LINEAR_ISSUE_IN_PROJECT"
    return "LINEAR_ISSUE_IN_TEAM"


def _linear_assignee_person(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> MaterializedEntity | None:
    assignee = payload.get("assignee")
    if not isinstance(assignee, dict):
        return None
    email = _first_email(assignee)
    if email:
        return _person_entity(event, email)
    return None


def _linear_labels(value: Any) -> list[dict[str, Any]]:
    labels = _list_of_dicts(value)
    return [
        {key: label.get(key) for key in ("id", "name", "color") if label.get(key) is not None}
        for label in labels
    ]


def _linear_compact_dict(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {
        key: item
        for key, item in value.items()
        if key in {"id", "name", "type", "displayName"} and item is not None
    }


def _nested_string(value: dict[str, Any], *keys: str) -> str | None:
    item: Any = value
    for key in keys:
        if not isinstance(item, dict):
            return None
        item = item.get(key)
    if isinstance(item, str) and item.strip():
        return item.strip()
    return None


def _event_action(event: IngestEventRecord) -> str | None:
    normalized = event.payload.get("normalized_event")
    if not isinstance(normalized, dict):
        return None
    action = normalized.get("action")
    return action if isinstance(action, str) and action else None


def _github_repo_full_name_from_event(
    event: IngestEventRecord,
    repository: dict[str, Any],
) -> str:
    value = str(repository.get("full_name") or "").strip()
    if value:
        return value
    owner = str(event.provenance.get("repo_owner") or "").strip()
    name = str(event.provenance.get("repo_name") or "").strip()
    if owner and name:
        return f"{owner}/{name}"
    normalized = event.payload.get("normalized_event")
    if isinstance(normalized, dict):
        owner = str(normalized.get("repo_owner") or "").strip()
        name = str(normalized.get("repo_name") or "").strip()
        if owner and name:
            return f"{owner}/{name}"
    return ""


def _github_conversation_pr_number(
    event: IngestEventRecord,
    raw_event: dict[str, Any],
) -> int | None:
    pull_request = raw_event.get("pull_request")
    if isinstance(pull_request, dict):
        number = _github_pr_number(pull_request)
        if number is not None:
            return number

    issue = raw_event.get("issue")
    if isinstance(issue, dict) and isinstance(issue.get("pull_request"), dict):
        number = issue.get("number")
        if isinstance(number, int):
            return number
        if isinstance(number, str) and number.isdigit():
            return int(number)

    normalized = event.payload.get("normalized_event")
    if isinstance(normalized, dict):
        number = normalized.get("pr_number")
        if isinstance(number, int):
            return number
        if isinstance(number, str) and number.isdigit():
            return int(number)
    return None


def _github_conversation_item(
    event_type: str,
    raw_event: dict[str, Any],
) -> dict[str, Any] | None:
    if event_type in {"issue_comment", "pull_request_review_comment"}:
        issue = raw_event.get("issue")
        if event_type == "issue_comment" and not (
            isinstance(issue, dict) and isinstance(issue.get("pull_request"), dict)
        ):
            return None
        comment = raw_event.get("comment")
        return comment if isinstance(comment, dict) else None
    if event_type == "pull_request_review":
        review = raw_event.get("review")
        return review if isinstance(review, dict) else None
    return None


def _github_conversation_item_id(item: dict[str, Any]) -> str:
    value = item.get("id")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return ""


def _github_conversation_kind(event_type: str) -> str:
    if event_type == "pull_request_review_comment":
        return "review_comment"
    if event_type == "pull_request_review":
        return "review"
    return "issue_comment"


def _github_conversation_subtype(kind: str) -> str:
    if kind == "review_comment":
        return "github_pr_review_comment"
    if kind == "review":
        return "github_pr_review"
    return "github_pr_issue_comment"


def _github_conversation_source_key(kind: str, item_id: str) -> str:
    return f"github-pr-comment:{kind}:{item_id}"[:255]


def _github_conversation_action(
    event: IngestEventRecord,
    raw_event: dict[str, Any],
) -> str | None:
    action = raw_event.get("action")
    if isinstance(action, str) and action.strip():
        return action.strip().lower()
    normalized = event.payload.get("normalized_event")
    if isinstance(normalized, dict):
        action = normalized.get("action")
        if isinstance(action, str) and action.strip():
            return action.strip().lower()
    return None


def _github_conversation_is_removed(
    event_type: str,
    item: dict[str, Any],
    action: str | None,
) -> bool:
    if action == "deleted" and event_type in {"issue_comment", "pull_request_review_comment"}:
        return True
    if action == "dismissed" and event_type == "pull_request_review":
        return True
    state = item.get("state")
    return (
        event_type == "pull_request_review"
        and isinstance(state, str)
        and state.lower() == "dismissed"
    )


def _github_conversation_lifecycle(
    action: str | None,
    *,
    active: bool,
) -> dict[str, Any]:
    return {
        "active": active,
        "status": "active" if active else "removed",
        "action": action,
    }


def _github_conversation_slug(kind: str, item_id: str) -> str:
    return _slug("github-pr-comment", f"{kind}-{item_id}")


def _github_conversation_display_name(
    kind: str,
    repo_full_name: str,
    pr_number: int,
) -> str:
    labels = {
        "issue_comment": "issue comment",
        "review_comment": "review comment",
        "review": "review",
    }
    repo_prefix = f"{repo_full_name} " if repo_full_name else ""
    return f"{repo_prefix}#{pr_number} {labels.get(kind, 'comment')}"[:255]


def _github_conversation_properties(
    *,
    event: IngestEventRecord,
    item: dict[str, Any],
    kind: str,
    subtype: str,
    source_key: str,
    repo: dict[str, Any],
    repo_full_name: str,
    pr_number: int,
    pr_url: str,
    action: str | None,
    active: bool,
) -> dict[str, Any]:
    return {
        "subtype": subtype,
        "source_system": "github",
        "source_event_id": event.source_event_id,
        "source_key": source_key,
        "active": active,
        "lifecycle": _github_conversation_lifecycle(action, active=active),
        "comment": _github_conversation_comment_properties(item, kind),
        "pr": {
            "number": pr_number,
            "source_key": _github_pr_source_key(repo_full_name, pr_number),
            "url": pr_url,
        },
        "repository": {
            "id": repo.get("id"),
            "node_id": repo.get("node_id"),
            "owner": _github_repo_owner(repo),
            "name": repo.get("name"),
            "full_name": repo_full_name or repo.get("full_name"),
            "html_url": repo.get("html_url"),
            "private": bool(repo.get("private", False)),
            "visibility": repo.get("visibility"),
        },
    }


def _github_conversation_comment_properties(
    item: dict[str, Any],
    kind: str,
) -> dict[str, Any]:
    user = item.get("user")
    author = user if isinstance(user, dict) else {}
    properties: dict[str, Any] = {
        "id": item.get("id"),
        "node_id": item.get("node_id"),
        "kind": kind,
        "url": item.get("html_url"),
        "author_login": author.get("login"),
        "author_type": author.get("type"),
        "created_at": item.get("created_at") or item.get("submitted_at"),
        "updated_at": item.get("updated_at"),
    }
    for key in (
        "state",
        "path",
        "commit_id",
        "original_commit_id",
        "line",
        "original_line",
        "start_line",
        "original_start_line",
        "side",
        "start_side",
        "pull_request_review_id",
        "in_reply_to_id",
        "submitted_at",
    ):
        value = item.get(key)
        if value is not None:
            properties[key] = value
    return properties


def _github_pr_url(
    raw_event: dict[str, Any],
    repo_full_name: str,
    pr_number: int,
) -> str:
    pull_request = raw_event.get("pull_request")
    if isinstance(pull_request, dict):
        html_url = pull_request.get("html_url")
        if isinstance(html_url, str) and html_url:
            return html_url
    issue = raw_event.get("issue")
    if isinstance(issue, dict):
        html_url = issue.get("html_url")
        if isinstance(html_url, str) and html_url:
            return html_url
    if repo_full_name:
        return f"https://github.com/{repo_full_name}/pull/{pr_number}"
    return ""


def _github_pr_thread_entity(
    event: IngestEventRecord,
    *,
    repo_full_name: str,
    pr_number: int,
    pr_url: str,
    visibility_scope: dict[str, Any],
) -> MaterializedEntity:
    source_key = f"github-pr-thread:{repo_full_name or 'unknown-repo'}#{pr_number}"[:255]
    return MaterializedEntity(
        id=_stable_uuid(event.tenant_id, event.source, source_key, "artifact"),
        tenant_id=event.tenant_id,
        entity_type="artifact",
        slug=_slug("github-pr-thread", f"{repo_full_name or 'unknown-repo'}-{pr_number}"),
        display_name=_github_pr_thread_display_name(repo_full_name, pr_number),
        properties={
            "subtype": "github_pr_thread",
            "source_system": "github",
            "source_event_id": event.source_event_id,
            "source_key": source_key,
            "repository": repo_full_name,
            "pr_number": pr_number,
        },
        metadata={"materialized_from": "ingest_event", "source": event.source},
        source=event.source,
        source_id=source_key,
        source_ref=pr_url or event.source_ref,
        visibility_scope=visibility_scope,
    )


def _github_pr_thread_display_name(repo_full_name: str, pr_number: int) -> str:
    repo_prefix = f"{repo_full_name} " if repo_full_name else ""
    return f"{repo_prefix}#{pr_number} conversation"[:255]


def _github_conversation_edge_type(kind: str) -> str:
    if kind == "review":
        return "GITHUB_REVIEW_ON_PR"
    if kind == "review_comment":
        return "GITHUB_REVIEW_COMMENT_ON_PR"
    return "GITHUB_COMMENT_ON_PR"


def _github_conversation_edge(
    event: IngestEventRecord,
    comment: MaterializedEntity,
    thread: MaterializedEntity,
    kind: str,
    visibility_scope: dict[str, Any],
    *,
    action: str | None,
    active: bool,
) -> MaterializedEdge:
    edge_type = _github_conversation_edge_type(kind)
    edge_source_id = _github_conversation_edge_source_id(comment, thread, edge_type)
    return MaterializedEdge(
        id=_stable_uuid(event.tenant_id, edge_source_id, comment.id, thread.id, edge_type),
        tenant_id=event.tenant_id,
        from_entity_id=comment.id,
        to_entity_id=thread.id,
        edge_type=edge_type,
        source=event.source,
        source_id=edge_source_id,
        source_ref=comment.source_ref or thread.source_ref or event.source_ref,
        properties={
            "visibility_scope": visibility_scope,
            "kind": kind,
            "active": active,
            "lifecycle": _github_conversation_lifecycle(action, active=active),
        },
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
        },
    )


def _github_conversation_edge_source_id(
    comment: MaterializedEntity,
    thread: MaterializedEntity,
    edge_type: str,
) -> str:
    parts = (
        comment.source_id or comment.id,
        thread.source_id or thread.id,
        edge_type,
    )
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]
    return f"github-pr-conversation-edge:{digest}"


def _github_pr_number(pull_request: dict[str, Any]) -> int | None:
    value = pull_request.get("number")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _github_pr_repo_full_name(pull_request: dict[str, Any]) -> str:
    base = pull_request.get("base")
    if isinstance(base, dict):
        repo = base.get("repo")
        if isinstance(repo, dict):
            return str(repo.get("full_name") or "")
    return ""


def _github_pr_source_key(repo_full_name: str, number: int) -> str:
    repo_key = repo_full_name or "unknown-repo"
    return f"github-pr:{repo_key}#{number}"


def _github_pr_slug(repo_full_name: str, number: int) -> str:
    repo_key = repo_full_name.replace("/", "-") if repo_full_name else "unknown-repo"
    return _slug("github-pr", f"{repo_key}-{number}")


def _github_pr_display_name(
    pull_request: dict[str, Any],
    repo_full_name: str,
    number: int,
) -> str:
    title = str(pull_request.get("title") or "").strip()
    repo_prefix = f"{repo_full_name} " if repo_full_name else ""
    if title:
        return f"{repo_prefix}#{number}: {title}"[:255]
    return f"{repo_prefix}#{number}"[:255]


def _github_visibility_scope(
    event: IngestEventRecord,
    payload: dict[str, Any],
    repository: dict[str, Any],
) -> dict[str, Any]:
    existing = _visibility_scope(event, payload)
    if existing:
        return existing
    return {
        "scope": "workspace",
        "source": "github",
        "repository": repository.get("full_name"),
        "private": bool(repository.get("private", False)),
        "visibility": repository.get("visibility"),
    }


def _github_pr_properties(
    *,
    event: IngestEventRecord,
    pull_request: dict[str, Any],
    repository: dict[str, Any],
    source_key: str,
    decision_refs: tuple[dict[str, Any], ...],
) -> dict[str, Any]:
    user = pull_request.get("user")
    author = user if isinstance(user, dict) else {}
    return {
        "subtype": "github_pr",
        "source_system": "github",
        "source_event_id": event.source_event_id,
        "source_key": source_key,
        "pr": {
            "id": pull_request.get("id"),
            "node_id": pull_request.get("node_id"),
            "number": pull_request.get("number"),
            "title": pull_request.get("title"),
            "state": pull_request.get("state"),
            "draft": bool(pull_request.get("draft", False)),
            "merged": bool(pull_request.get("merged", False)),
            "mergeable": pull_request.get("mergeable"),
            "created_at": pull_request.get("created_at"),
            "updated_at": pull_request.get("updated_at"),
            "closed_at": pull_request.get("closed_at"),
            "merged_at": pull_request.get("merged_at"),
            "author": {
                "login": author.get("login"),
                "id": author.get("id"),
                "type": author.get("type"),
                "html_url": author.get("html_url"),
            },
            "urls": {
                "html": pull_request.get("html_url"),
                "api": pull_request.get("url"),
                "diff": pull_request.get("diff_url"),
                "patch": pull_request.get("patch_url"),
            },
            "base": _github_ref_properties(pull_request.get("base")),
            "head": _github_ref_properties(pull_request.get("head")),
            "labels": _github_labels(pull_request.get("labels")),
            "commits": pull_request.get("commits"),
            "additions": pull_request.get("additions"),
            "deletions": pull_request.get("deletions"),
            "changed_files": pull_request.get("changed_files"),
            "content": {
                "has_description": bool(str(pull_request.get("body") or "").strip()),
                "description_length": len(str(pull_request.get("body") or "")),
            },
        },
        "repository": {
            "id": repository.get("id"),
            "node_id": repository.get("node_id"),
            "owner": _github_repo_owner(repository),
            "name": repository.get("name"),
            "full_name": repository.get("full_name"),
            "html_url": repository.get("html_url"),
            "private": bool(repository.get("private", False)),
            "visibility": repository.get("visibility"),
        },
        "decision_references": list(decision_refs),
        "decision_reference_state": {
            "status": "explicit_refs_found" if decision_refs else "none",
            "count": len(decision_refs),
            "extraction": "explicit_github_pr_patterns_v1",
            "sources_scanned": ["title", "labels", "metadata"],
        },
    }


def _github_ref_properties(value: Any) -> dict[str, Any]:
    ref = value if isinstance(value, dict) else {}
    repo = ref.get("repo")
    repo_data = repo if isinstance(repo, dict) else {}
    return {
        "ref": ref.get("ref"),
        "sha": ref.get("sha"),
        "label": ref.get("label"),
        "repo_full_name": repo_data.get("full_name"),
    }


def _github_repo_owner(repository: dict[str, Any]) -> str | None:
    owner = repository.get("owner")
    if isinstance(owner, dict):
        login = owner.get("login")
        return str(login) if login else None
    full_name = repository.get("full_name")
    if isinstance(full_name, str) and "/" in full_name:
        return full_name.split("/", 1)[0]
    return None


def _github_labels(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    labels = []
    for label in value:
        if not isinstance(label, dict):
            continue
        labels.append(
            {
                "id": label.get("id"),
                "name": label.get("name"),
                "color": label.get("color"),
                "description": label.get("description"),
            }
        )
    return labels


def _extract_decision_references(
    raw_event: dict[str, Any],
    pull_request: dict[str, Any],
) -> tuple[dict[str, Any], ...]:
    candidates: list[tuple[str, str]] = []
    for field_name in ("title",):
        value = pull_request.get(field_name)
        if isinstance(value, str) and value.strip():
            candidates.append((field_name, value))

    labels = pull_request.get("labels")
    if isinstance(labels, list):
        for label in labels:
            if not isinstance(label, dict):
                continue
            name = label.get("name")
            if isinstance(name, str) and re.match(r"(?i)^\s*(decision|adr)\s*[:/-]", name):
                candidates.append(("labels", name))

    for field_name, value in _explicit_decision_metadata(raw_event):
        candidates.append((field_name, value))
    for field_name, value in _explicit_decision_metadata(pull_request):
        candidates.append((field_name, value))

    references: list[dict[str, Any]] = []
    for source_field, text in candidates:
        references.extend(_decision_refs_from_text(source_field, text))
    return tuple(_dedupe_decision_refs(references))


def _comment_decision_candidates(field_name: str, value: Any) -> list[tuple[str, str]]:
    if isinstance(value, str) and value.strip():
        return [(field_name, value)]
    if not isinstance(value, list):
        return []
    candidates: list[tuple[str, str]] = []
    for index, item in enumerate(value):
        if isinstance(item, str) and item.strip():
            candidates.append((f"{field_name}.{index}", item))
            continue
        if isinstance(item, dict):
            body = item.get("body") or item.get("text")
            if isinstance(body, str) and body.strip():
                candidates.append((f"{field_name}.{index}", body))
    return candidates


def _explicit_decision_metadata(value: Any, *, prefix: str = "metadata") -> list[tuple[str, str]]:
    if not isinstance(value, dict):
        return []
    references: list[tuple[str, str]] = []
    for key, item in value.items():
        key_text = str(key)
        key_path = f"{prefix}.{key_text}"
        if key_text.lower() in _DECISION_METADATA_KEYS:
            references.extend((key_path, text) for text in _string_values(item))
            continue
        if isinstance(item, dict) and key_text in {"metadata", "properties"}:
            references.extend(_explicit_decision_metadata(item, prefix=key_path))
    return references


def _string_values(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, int):
        return [str(value)]
    if isinstance(value, list | tuple | set):
        values: list[str] = []
        for item in value:
            values.extend(_string_values(item))
        return values
    if isinstance(value, dict):
        values: list[str] = []
        for item in value.values():
            values.extend(_string_values(item))
        return values
    return []


def _decision_refs_from_text(source_field: str, text: str) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    for match in _DECISION_URL_RE.finditer(text):
        url = _decision_reference_value(match.group("url"))
        slug = _slug("decision", _decision_reference_value(match.group("slug")))
        refs.append(
            _decision_ref(
                reference_type="url",
                reference=url,
                slug=slug,
                display_name=f"Decision {match.group('slug')}",
                source_field=source_field,
                source_text=url,
                url=url,
            )
        )
    for match in _DECISION_PATH_RE.finditer(text):
        path = _decision_reference_value(match.group("path"))
        slug = _slug("decision", _decision_reference_value(match.group("slug")))
        refs.append(
            _decision_ref(
                reference_type="path",
                reference=path,
                slug=slug,
                display_name=f"Decision {match.group('slug')}",
                source_field=source_field,
                source_text=path,
            )
        )
    for match in _DECISION_TOKEN_RE.finditer(text):
        token = match.group("token").upper()
        refs.append(
            _decision_ref(
                reference_type="token",
                reference=token,
                slug=_slug("decision", token),
                display_name=f"Decision {token}",
                source_field=source_field,
                source_text=token,
            )
        )
    for match in _DECISION_LINE_RE.finditer(text):
        decision_text = match.group("text").strip()
        if _is_structured_decision_reference(decision_text):
            continue
        digest = hashlib.sha256(decision_text.lower().encode("utf-8")).hexdigest()[:12]
        refs.append(
            _decision_ref(
                reference_type="explicit_statement",
                reference=f"statement:{digest}",
                slug=_slug("decision", f"statement-{digest}"),
                display_name=f"Decision statement {digest}",
                source_field=source_field,
                source_text=decision_text,
            )
        )
    return refs


def _is_structured_decision_reference(value: str) -> bool:
    candidate = _decision_reference_value(value)
    return (
        _DECISION_TOKEN_RE.fullmatch(candidate) is not None
        or _DECISION_PATH_RE.fullmatch(candidate) is not None
        or _DECISION_URL_RE.fullmatch(candidate) is not None
    )


def _decision_reference_value(value: str) -> str:
    return value.strip().rstrip(".,;")


def _decision_ref(
    *,
    reference_type: str,
    reference: str,
    slug: str,
    display_name: str,
    source_field: str,
    source_text: str,
    url: str | None = None,
) -> dict[str, Any]:
    stable_key = f"{reference_type}:{reference}".lower()
    return {
        "id": hashlib.sha256(stable_key.encode("utf-8")).hexdigest()[:16],
        "reference_type": reference_type,
        "reference": reference,
        "slug": slug,
        "display_name": display_name[:255],
        "source_field": source_field,
        "source_text_sha256": hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
        "source_text_length": len(source_text),
        "url": url,
        "stable_key": stable_key,
    }


def _dedupe_decision_refs(refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: dict[str, dict[str, Any]] = {}
    for ref in refs:
        deduped.setdefault(str(ref["stable_key"]), ref)
    return list(deduped.values())


def _github_decision_entity(
    event: IngestEventRecord,
    decision_ref: dict[str, Any],
    *,
    visibility_scope: dict[str, Any],
) -> MaterializedEntity:
    source_id = f"github-decision:{decision_ref['stable_key']}"[:255]
    return MaterializedEntity(
        id=_stable_uuid(event.tenant_id, "github", str(decision_ref["stable_key"]), "decision"),
        tenant_id=event.tenant_id,
        entity_type="decision",
        slug=str(decision_ref["slug"])[:255],
        display_name=str(decision_ref["display_name"])[:255],
        properties={
            "subtype": "github_pr_decision_reference",
            "source_system": "github",
            "reference_type": decision_ref["reference_type"],
            "reference": decision_ref["reference"],
            "source_field": decision_ref["source_field"],
            "source_text_sha256": decision_ref["source_text_sha256"],
            "source_text_length": decision_ref["source_text_length"],
        },
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
            "phase": "phase_2a_pr_companion",
        },
        source=event.source,
        source_id=source_id,
        source_ref=decision_ref.get("url") or event.source_ref,
        visibility_scope=visibility_scope,
    )


def _github_decision_edge(
    event: IngestEventRecord,
    artifact: MaterializedEntity,
    decision: MaterializedEntity,
    decision_ref: dict[str, Any],
) -> MaterializedEdge:
    edge_type = "REFERENCES_DECISION"
    source_id = f"{artifact.source_id}:{edge_type}:{decision_ref['id']}"[:255]
    return MaterializedEdge(
        id=_stable_uuid(event.tenant_id, source_id, artifact.id, decision.id, edge_type),
        tenant_id=event.tenant_id,
        from_entity_id=artifact.id,
        to_entity_id=decision.id,
        edge_type=edge_type,
        source=event.source,
        source_id=source_id,
        source_ref=artifact.source_ref,
        properties={
            "reference": decision_ref["reference"],
            "reference_type": decision_ref["reference_type"],
            "source_field": decision_ref["source_field"],
            "source_text_sha256": decision_ref["source_text_sha256"],
            "source_text_length": decision_ref["source_text_length"],
        },
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
            "phase": "phase_2a_pr_companion",
        },
    )


def _source_entity(
    event: IngestEventRecord,
    *,
    entity_type: str,
    slug_prefix: str,
    source_key: str,
    display_name: str,
    subtype: str,
    visibility_scope: dict[str, Any],
) -> MaterializedEntity:
    entity_id = _stable_uuid(event.tenant_id, event.source, source_key, entity_type)
    return MaterializedEntity(
        id=entity_id,
        tenant_id=event.tenant_id,
        entity_type=entity_type,
        slug=_slug(slug_prefix, source_key),
        display_name=display_name[:255],
        properties={"subtype": subtype, "source_event_id": event.source_event_id},
        metadata={"materialized_from": "ingest_event", "source": event.source},
        source=event.source,
        source_id=event.source_event_id,
        source_ref=event.source_ref,
        visibility_scope=visibility_scope,
    )


def _container_entity(
    event: IngestEventRecord,
    *,
    slug_prefix: str,
    source_key: str,
    display_name: str,
    subtype: str,
    visibility_scope: dict[str, Any],
    insert_only: bool = False,
) -> MaterializedEntity:
    entity_id = _stable_uuid(event.tenant_id, event.source, source_key, subtype)
    return MaterializedEntity(
        id=entity_id,
        tenant_id=event.tenant_id,
        entity_type="artifact",
        slug=_slug(slug_prefix, source_key),
        display_name=display_name[:255],
        properties={"subtype": subtype},
        metadata={"materialized_from": "ingest_event", "source": event.source},
        source=event.source,
        source_id=source_key,
        source_ref=event.source_ref,
        visibility_scope=visibility_scope,
        insert_only=insert_only,
    )


def _person_entity(event: IngestEventRecord, email: str) -> MaterializedEntity:
    normalized = normalize_email(email) or email.strip().lower()
    entity_id = _stable_uuid(event.tenant_id, "person", normalized)
    return MaterializedEntity(
        id=entity_id,
        tenant_id=event.tenant_id,
        entity_type="person",
        slug=_slug("person", normalized),
        display_name=_display_name_from_email(normalized),
        properties={
            "email": normalized,
            "source_mix": [event.source],
            "source_system": event.source,
        },
        metadata={"materialized_from": "ingest_event", "source": event.source},
        source=event.source,
        source_id=normalized,
        source_ref=event.source_ref,
    )


def _edge(
    event: IngestEventRecord,
    from_entity_id: str,
    to_entity_id: str,
    edge_type: str,
    properties: dict[str, Any],
) -> MaterializedEdge:
    edge_source_id = f"{event.source_event_id}:{edge_type}"
    return MaterializedEdge(
        id=_stable_uuid(event.tenant_id, edge_source_id, from_entity_id, to_entity_id, edge_type),
        tenant_id=event.tenant_id,
        from_entity_id=from_entity_id,
        to_entity_id=to_entity_id,
        edge_type=edge_type,
        source=event.source,
        source_id=edge_source_id,
        source_ref=event.source_ref,
        properties=properties,
        metadata={"materialized_from": "ingest_event", "source": event.source},
    )


def _circleback_participant_edge(
    event: IngestEventRecord,
    person: MaterializedEntity,
    meeting: MaterializedEntity,
    visibility_scope: dict[str, Any],
) -> MaterializedEdge:
    edge_type = "CIRCLEBACK_PARTICIPANT"
    digest = hashlib.sha256(
        f"{meeting.source_id or meeting.id}:{person.source_id or person.id}:{edge_type}".encode()
    ).hexdigest()[:32]
    source_id = f"circleback-participant-edge:{digest}"
    return MaterializedEdge(
        id=_stable_uuid(event.tenant_id, source_id, person.id, meeting.id, edge_type),
        tenant_id=event.tenant_id,
        from_entity_id=person.id,
        to_entity_id=meeting.id,
        edge_type=edge_type,
        source=event.source,
        source_id=source_id,
        source_ref=meeting.source_ref,
        properties={"visibility_scope": visibility_scope, "source_system": "circleback"},
        metadata={
            "materialized_from": "ingest_event",
            "source": event.source,
            "source_event_id": event.source_event_id,
            "phase": "phase_1_source_parity",
        },
    )


def _calendar_people(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[MaterializedEntity, ...]:
    metadata = payload.get("participant_metadata")
    emails: list[str] = []
    if isinstance(metadata, dict):
        organizer = metadata.get("organizer")
        if isinstance(organizer, dict):
            emails.extend(_email_values(organizer.get("address")))
        attendees = metadata.get("attendees")
        if isinstance(attendees, list):
            for attendee in attendees:
                if isinstance(attendee, dict):
                    emails.extend(_email_values(attendee.get("address")))
    visibility_scope = _visibility_scope(event, payload)
    emails.extend(_email_values(visibility_scope.get("organizer_email")))
    emails.extend(_email_values(visibility_scope.get("attendee_emails")))
    return tuple(_person_entity(event, email) for email in _unique_emails(emails))


def _calendar_meeting_properties(
    event: IngestEventRecord,
    payload: dict[str, Any],
    *,
    event_id: str,
    subject: str,
) -> dict[str, Any]:
    resource_data = payload.get("resource_data")
    resource = resource_data if isinstance(resource_data, dict) else {}
    starts_at = _calendar_datetime_value(payload.get("start") or resource.get("start"))
    ends_at = _calendar_datetime_value(payload.get("end") or resource.get("end"))
    organizer = _calendar_organizer(payload)
    attendees = _calendar_attendees(payload)
    properties: dict[str, Any] = {
        "id": event_id,
        "title": subject or f"Outlook meeting {event_id}",
        "subtype": "outlook_calendar_event",
        "source_system": "outlook_calendar",
        "source_event_id": event.source_event_id,
        "calendar_event_id": event_id,
        "starts_at": starts_at,
        "ends_at": ends_at,
        "duration_minutes": _duration_minutes(starts_at, ends_at),
        "attendees": attendees,
        "organizer": organizer,
        "web_link": payload.get("web_link") or resource.get("webLink") or event.source_ref,
        "source": {"calendar_event_id": event_id},
        "source_links": [
            {
                "label": "Outlook calendar event",
                "url": payload.get("web_link") or resource.get("webLink") or event.source_ref,
                "source_system": "outlook_calendar",
            }
        ],
    }
    location = resource.get("location")
    if isinstance(location, dict):
        display_name = location.get("displayName")
        if display_name:
            properties["location"] = display_name
    elif isinstance(location, str) and location:
        properties["location"] = location
    return properties


def _calendar_datetime_value(value: Any) -> str | None:
    if isinstance(value, dict):
        candidate = value.get("dateTime") or value.get("date_time")
        timezone = str(value.get("timeZone") or value.get("timezone") or "UTC")
        if isinstance(candidate, str) and candidate:
            if _has_explicit_utc_offset(candidate):
                return candidate
            if timezone.upper() == "UTC":
                return f"{candidate}Z"
            return _normalize_calendar_local_datetime(candidate, timezone)
    if isinstance(value, str) and value:
        return value
    return None


def _has_explicit_utc_offset(candidate: str) -> bool:
    suffix = candidate[-6:]
    return (
        candidate.endswith("Z")
        or "+" in suffix
        or (len(suffix) == 6 and suffix[0] == "-" and suffix[3] == ":")
    )


def _normalize_calendar_local_datetime(candidate: str, timezone: str) -> str | None:
    zone_name = _WINDOWS_TIMEZONE_ALIASES.get(timezone, timezone)
    try:
        zone = ZoneInfo(zone_name)
        naive_dt = datetime.fromisoformat(candidate)
        # Graph does not provide a fold hint for ambiguous DST wall-clock times,
        # so we make the default explicit: pick the earlier UTC offset.
        local_dt = naive_dt.replace(tzinfo=zone, fold=0)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        logger.warning(
            "calendar.datetime_tz_not_normalized",
            candidate=candidate,
            timezone=timezone,
            error=type(exc).__name__,
        )
        return f"{candidate}+00:00"
    return local_dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _duration_minutes(starts_at: str | None, ends_at: str | None) -> int:
    if not starts_at or not ends_at:
        return 30
    try:
        start = datetime.fromisoformat(starts_at.replace("Z", "+00:00"))
        end = datetime.fromisoformat(ends_at.replace("Z", "+00:00"))
    except ValueError:
        return 30
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    if end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    minutes = int((end - start).total_seconds() // 60)
    return minutes if minutes > 0 else 30


def _calendar_organizer(payload: dict[str, Any]) -> dict[str, Any]:
    metadata = payload.get("participant_metadata")
    if isinstance(metadata, dict):
        organizer = metadata.get("organizer")
        if isinstance(organizer, dict):
            email = normalize_email(str(organizer.get("address") or ""))
            return {
                "name": str(organizer.get("name") or _display_name_from_email(email or "")),
                "email": email,
            }
    return {}


def _calendar_attendees(payload: dict[str, Any]) -> list[dict[str, Any]]:
    metadata = payload.get("participant_metadata")
    attendees: list[dict[str, Any]] = []
    if isinstance(metadata, dict):
        organizer = _calendar_organizer(payload)
        if organizer.get("email"):
            attendees.append({"id": str(organizer["email"]), **organizer, "role": "organizer"})
        for attendee in metadata.get("attendees") or []:
            if not isinstance(attendee, dict):
                continue
            email = normalize_email(str(attendee.get("address") or ""))
            if not email:
                continue
            attendees.append(
                {
                    "id": email,
                    "name": str(attendee.get("name") or _display_name_from_email(email)),
                    "email": email,
                    "role": str(attendee.get("type") or "attendee"),
                }
            )
    return list({str(attendee["id"]): attendee for attendee in attendees}.values())


def _mailbox_participant_emails(payload: dict[str, Any]) -> tuple[str, ...]:
    participants = payload.get("participants")
    emails: list[str] = []
    if isinstance(participants, dict):
        emails.extend(_email_values(participants.get("all")))
    visibility_scope = payload.get("visibility_scope")
    if isinstance(visibility_scope, dict):
        emails.extend(_email_values(visibility_scope.get("participant_addresses")))
        emails.extend(_email_values(visibility_scope.get("mailbox_address")))
    return _unique_emails(emails)


def _actor_people(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> tuple[MaterializedEntity, ...]:
    actor = payload.get("actor")
    if not isinstance(actor, dict):
        return ()
    emails = _email_values(actor.get("email"))
    return tuple(_person_entity(event, email) for email in _unique_emails(emails))


def _looks_like_meeting_notes(payload: dict[str, Any]) -> bool:
    kind = str(payload.get("kind") or payload.get("subtype") or payload.get("content_type") or "")
    if kind in {"meeting", "meeting_notes", "notion_meeting_notes"}:
        return True
    has_note_body = any(
        isinstance(payload.get(key), str) and str(payload.get(key)).strip()
        for key in ("minutes", "notes", "text", "content", "body")
    )
    has_attendees = bool(payload.get("attendees"))
    has_action_items = bool(payload.get("action_items"))
    has_meeting_id = bool(payload.get("meeting_id"))
    return bool(
        has_note_body
        and (has_attendees or has_action_items or has_meeting_id)
        or has_meeting_id
        and has_attendees
    )


def _looks_like_slack_canvas_meeting(event: IngestEventRecord, payload: dict[str, Any]) -> bool:
    if payload.get("canvas_id") or payload.get("slack_canvas_id"):
        return _looks_like_meeting_notes(payload)
    event_type = event.event_type.lower()
    kind = str(payload.get("kind") or payload.get("subtype") or payload.get("content_type") or "")
    return "canvas" in event_type and kind in {"meeting", "meeting_notes", "slack_canvas"}


def _meeting_title(payload: dict[str, Any], *, fallback: str) -> str:
    for key in ("title", "subject", "name", "display_name"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


def _meeting_note_properties(
    *,
    event: IngestEventRecord,
    payload: dict[str, Any],
    meeting_id: str,
    title: str,
    subtype: str,
    source_field: str,
    source_value: str,
    source_label: str,
    source_system: str,
    source_ref: str | None,
    attendees: list[dict[str, Any]],
) -> dict[str, Any]:
    properties = {
        "id": meeting_id,
        "title": title,
        "subtype": subtype,
        "source_system": source_system,
        "source_event_id": event.source_event_id,
        "attendees": attendees,
        "content": _meeting_note_content_metadata(payload),
        "source": {source_field: source_value},
        "source_links": [
            {
                "label": source_label,
                "url": source_ref,
                "source_system": source_system,
            }
        ],
    }
    for key in ("starts_at", "ends_at", "duration_minutes", "location", "organizer", "web_link"):
        if key in payload:
            properties[key] = payload[key]
    return properties


def _circleback_meeting_id(event: IngestEventRecord, payload: dict[str, Any]) -> str:
    for key in (
        "meeting_id",
        "circleback_meeting_id",
        "recording_id",
        "session_id",
        "call_id",
        "id",
    ):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return event.source_event_id


def _unique_meeting_attendees(attendees: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: list[dict[str, Any]] = []
    seen: set[str] = set()
    for attendee in attendees:
        key = _meeting_attendee_dedupe_key(attendee)
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(attendee)
    return unique


def _meeting_attendee_dedupe_key(attendee: dict[str, Any]) -> str:
    for key in ("email", "user_id", "slack_user_id", "notion_user_id", "id", "name"):
        value = attendee.get(key)
        if isinstance(value, str) and value.strip():
            return f"{key}:{value.strip().lower()}"
    return ""


def _circleback_meeting_properties(
    *,
    event: IngestEventRecord,
    payload: dict[str, Any],
    meeting_id: str,
    title: str,
    source_ref: str | None,
    attendees: list[dict[str, Any]],
) -> dict[str, Any]:
    starts_at = _circleback_datetime_value(
        payload.get("starts_at")
        or payload.get("started_at")
        or payload.get("start_time")
        or payload.get("start")
    )
    ends_at = _circleback_datetime_value(
        payload.get("ends_at")
        or payload.get("ended_at")
        or payload.get("end_time")
        or payload.get("end")
    )
    active = _circleback_is_active(payload)
    properties: dict[str, Any] = {
        "id": meeting_id,
        "title": title,
        "subtype": "circleback_meeting",
        "source_system": "circleback",
        "source_event_id": event.source_event_id,
        "circleback_meeting_id": meeting_id,
        "starts_at": starts_at,
        "ends_at": ends_at,
        "duration_minutes": _circleback_duration_minutes(payload, starts_at, ends_at),
        "attendees": attendees,
        "content": _circleback_content_metadata(payload),
        "active": active,
        "lifecycle": _circleback_lifecycle(payload, active=active),
        "source": {"circleback_meeting_id": meeting_id},
        "source_links": [
            {
                "label": "Meeting record",
                "url": source_ref,
                "source_system": "circleback",
            }
        ],
    }
    organizer = _circleback_organizer(payload.get("organizer"))
    if organizer:
        properties["organizer"] = organizer
    for key in ("location", "workspace_id", "calendar_event_id"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            properties[key] = value.strip()
    return properties


def _circleback_organizer(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    organizer: dict[str, Any] = {}
    for key in ("id", "user_id", "name", "display_name", "email", "email_address", "address"):
        item = value.get(key)
        if isinstance(item, str) and item.strip():
            organizer[key] = item.strip()
    return organizer


def _circleback_visibility_scope(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> dict[str, Any]:
    scope = _circleback_safe_visibility_scope(_visibility_scope(event, payload))
    if scope:
        return scope
    attendees = _unique_meeting_attendees(_meeting_attendees(payload))
    participant_user_ids = [
        str(attendee["user_id"]) for attendee in attendees if attendee.get("user_id")
    ]
    attendee_emails = [
        str(attendee["email"]).lower()
        for attendee in attendees
        if isinstance(attendee.get("email"), str) and attendee.get("email")
    ]
    if participant_user_ids or attendee_emails:
        return {
            "scope": "calendar_participants",
            "participant_user_ids": participant_user_ids,
            "attendee_emails": attendee_emails,
            "source": event.source,
            "restricted": True,
        }
    return {"scope": "source_acl_unavailable", "source": event.source, "restricted": True}


def _circleback_safe_visibility_scope(value: dict[str, Any]) -> dict[str, Any]:
    if not value:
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
        items = _circleback_visibility_list(value.get(key), normalize=(key == "attendee_emails"))
        if items:
            scope[key] = items
    restricted = value.get("restricted")
    if isinstance(restricted, bool):
        scope["restricted"] = restricted
    return scope


def _circleback_visibility_list(value: Any, *, normalize: bool) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            continue
        safe_item = normalize_email(item) if normalize else item.strip()
        if safe_item:
            items.append(safe_item)
    return list(dict.fromkeys(items))


def _circleback_datetime_value(value: Any) -> str | None:
    candidate = _calendar_datetime_value(value)
    if isinstance(candidate, str) and candidate:
        return candidate
    if isinstance(value, dict):
        for key in ("iso", "timestamp", "value"):
            item = value.get(key)
            if isinstance(item, str) and item.strip():
                return item.strip()
    return None


def _circleback_duration_minutes(
    payload: dict[str, Any],
    starts_at: str | None,
    ends_at: str | None,
) -> int:
    explicit = payload.get("duration_minutes")
    if isinstance(explicit, int) and explicit > 0:
        return explicit
    if isinstance(explicit, float) and explicit > 0:
        return int(explicit)
    seconds = payload.get("duration_seconds")
    if isinstance(seconds, int | float) and seconds > 0:
        return max(1, int(seconds // 60))
    return _duration_minutes(starts_at, ends_at)


def _circleback_content_metadata(payload: dict[str, Any]) -> dict[str, Any]:
    existing = payload.get("content")
    if isinstance(existing, dict):
        return {
            "has_transcript": bool(existing.get("has_transcript", False)),
            "transcript_length": _non_negative_int(existing.get("transcript_length")),
            "has_summary": bool(existing.get("has_summary", False)),
            "summary_length": _non_negative_int(existing.get("summary_length")),
            "action_item_count": _non_negative_int(existing.get("action_item_count")),
            "decision_count": _non_negative_int(existing.get("decision_count")),
        }
    transcript = _first_string(payload, ("transcript", "transcript_text", "transcript_plaintext"))
    summary = _first_string(payload, ("summary", "notes", "minutes"))
    return {
        "has_transcript": bool(transcript),
        "transcript_length": len(transcript),
        "has_summary": bool(summary),
        "summary_length": len(summary),
        "action_item_count": len(_list_of_dicts(payload.get("action_items"))),
        "decision_count": len(_list_of_dicts(payload.get("decisions"))),
    }


def _circleback_is_active(payload: dict[str, Any]) -> bool:
    if payload.get("deleted_at") or payload.get("removed_at"):
        return False
    action = str(payload.get("action") or "").strip().lower()
    status = str(payload.get("status") or payload.get("state") or "").strip().lower()
    return action not in {"deleted", "removed"} and status not in {
        "deleted",
        "removed",
        "archived",
    }


def _circleback_lifecycle(payload: dict[str, Any], *, active: bool) -> dict[str, Any]:
    status = str(payload.get("status") or payload.get("state") or "").strip().lower()
    action = str(payload.get("action") or "").strip().lower()
    if payload.get("deleted_at") or status == "deleted" or action == "deleted":
        lifecycle_status = "deleted"
    elif payload.get("removed_at") or status == "removed" or action == "removed":
        lifecycle_status = "removed"
    elif status == "archived":
        lifecycle_status = "archived"
    else:
        lifecycle_status = "active"
    return {"active": active, "status": lifecycle_status}


def _first_string(payload: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _non_negative_int(value: Any) -> int:
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, float) and value >= 0:
        return int(value)
    return 0


def _meeting_minutes(payload: dict[str, Any]) -> str:
    for key in ("minutes", "notes", "text", "content", "body"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _meeting_note_content_metadata(payload: dict[str, Any]) -> dict[str, Any]:
    existing = payload.get("content")
    if isinstance(existing, dict):
        return {
            "has_notes": bool(existing.get("has_notes", False)),
            "notes_length": _non_negative_int(existing.get("notes_length")),
            "action_item_count": _non_negative_int(existing.get("action_item_count")),
            "decision_count": _non_negative_int(existing.get("decision_count")),
        }
    note_body = _meeting_minutes(payload)
    return {
        "has_notes": bool(note_body),
        "notes_length": len(note_body),
        "action_item_count": len(_list_of_dicts(payload.get("action_items"))),
        "decision_count": len(_list_of_dicts(payload.get("decisions"))),
    }


def _meeting_source_ref(event: IngestEventRecord, payload: dict[str, Any]) -> str | None:
    for key in ("url", "page_url", "canvas_url", "web_url", "web_link"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return event.source_ref


def _meeting_visibility_scope(event: IngestEventRecord, payload: dict[str, Any]) -> dict[str, Any]:
    scope = _visibility_scope(event, payload)
    if scope:
        return scope
    if event.source == "slack":
        channel = payload.get("channel") or event.provenance.get("channel")
        if channel:
            return {"scope": "slack_channel", "channel": channel}
    attendees = _meeting_attendees(payload)
    participant_user_ids = [
        str(attendee["user_id"]) for attendee in attendees if attendee.get("user_id")
    ]
    attendee_emails = [
        str(attendee["email"]).lower()
        for attendee in attendees
        if isinstance(attendee.get("email"), str) and attendee.get("email")
    ]
    if participant_user_ids or attendee_emails:
        return {
            "scope": "calendar_participants",
            "participant_user_ids": participant_user_ids,
            "attendee_emails": attendee_emails,
            "source": event.source,
            "restricted": True,
        }
    return {"scope": "source_acl_unavailable", "source": event.source, "restricted": True}


def _slack_message_visibility_scope(
    event: IngestEventRecord,
    payload: dict[str, Any],
) -> dict[str, Any]:
    channel = str(payload.get("channel") or event.provenance.get("channel") or "")
    channel_type = str(payload.get("channel_type") or event.provenance.get("channel_type") or "")
    user = str(payload.get("user") or "")
    if payload.get("is_dm") or channel_type == "im":
        return {
            "scope": "slack_dm",
            "channel": channel,
            "slack_user_ids": [user] if user else [],
            "restricted": True,
        }
    if payload.get("is_group_chat") or channel_type == "mpim":
        return {"scope": "slack_group_chat", "channel": channel, "restricted": True}
    if channel:
        return {"scope": "slack_channel", "channel": channel}
    return {"scope": "source_acl_unavailable", "source": "slack", "restricted": True}


def _slack_container_slug_prefix(payload: dict[str, Any]) -> str:
    channel_type = str(payload.get("channel_type") or "")
    if channel_type == "im":
        return "slack-dm"
    if channel_type == "mpim":
        return "slack-group-chat"
    return "slack-channel"


def _slack_container_subtype(payload: dict[str, Any]) -> str:
    channel_type = str(payload.get("channel_type") or "")
    if channel_type == "im":
        return "slack_dm"
    if channel_type == "mpim":
        return "slack_group_chat"
    return "slack_channel"


def _slack_container_display_name(payload: dict[str, Any], channel: str) -> str:
    channel_type = str(payload.get("channel_type") or "")
    if channel_type == "im":
        return f"Slack DM {channel}"
    if channel_type == "mpim":
        return f"Slack group chat {channel}"
    return f"Slack channel {channel}"


def _meeting_attendees(payload: dict[str, Any]) -> list[dict[str, Any]]:
    values = payload.get("attendees") or payload.get("participants") or []
    if not isinstance(values, list):
        return []
    attendees: list[dict[str, Any]] = []
    for value in values:
        attendee = _meeting_attendee(value)
        if attendee:
            attendees.append(attendee)
    return attendees


def _meeting_attendee(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        email = normalize_email(value)
        if email is not None:
            return {
                "id": _slug("person", email),
                "name": _display_name_from_email(email),
                "email": email,
            }
        name = value.strip()
        return {"id": _slug("person", name), "name": name} if name else {}
    if not isinstance(value, dict):
        return {}
    email = _first_email(value)
    name = str(value.get("name") or value.get("display_name") or "").strip()
    attendee_id = str(
        value.get("id")
        or value.get("user_id")
        or value.get("slack_user_id")
        or value.get("notion_user_id")
        or email
        or name
    ).strip()
    attendee: dict[str, Any] = {}
    if attendee_id:
        attendee["id"] = attendee_id
    if name:
        attendee["name"] = name
    elif email:
        attendee["name"] = _display_name_from_email(email)
    if email:
        attendee["email"] = email
    for key in (
        "user_id",
        "slack_user_id",
        "notion_user_id",
        "role",
        "slack_channel",
        "slack_dm_channel",
    ):
        item = value.get(key)
        if isinstance(item, str) and item.strip():
            attendee[key] = item.strip()
    return attendee


def _meeting_person_entity(
    event: IngestEventRecord,
    attendee: dict[str, Any],
) -> MaterializedEntity:
    email = attendee.get("email")
    if isinstance(email, str) and email:
        return _person_entity(event, email)
    identifier = str(attendee.get("id") or attendee.get("name") or "unknown-person")
    display_name = str(attendee.get("name") or identifier)
    entity_id = _stable_uuid(event.tenant_id, "person", event.source, identifier)
    properties = {
        "source_mix": [event.source],
        "source_system": event.source,
    }
    for key in ("slack_user_id", "notion_user_id"):
        value = attendee.get(key)
        if isinstance(value, str) and value:
            properties[key] = value
    return MaterializedEntity(
        id=entity_id,
        tenant_id=event.tenant_id,
        entity_type="person",
        slug=_slug("person", identifier),
        display_name=display_name[:255],
        properties=properties,
        metadata={"materialized_from": "ingest_event", "source": event.source},
        source=event.source,
        source_id=identifier,
        source_ref=event.source_ref,
    )


def _first_email(value: dict[str, Any]) -> str | None:
    for key in ("email", "email_address", "address"):
        emails = _email_values(value.get(key))
        if emails:
            return emails[0]
    email_address = value.get("emailAddress")
    if isinstance(email_address, dict):
        emails = _email_values(email_address.get("address"))
        if emails:
            return emails[0]
    return None


def _list_of_dicts(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    items: list[dict[str, Any]] = []
    for item in value:
        if isinstance(item, dict):
            items.append(dict(item))
        elif isinstance(item, str) and item.strip():
            items.append({"title": item.strip()})
    return items


def _visibility_scope(event: IngestEventRecord, payload: dict[str, Any]) -> dict[str, Any]:
    value = payload.get("visibility_scope")
    if isinstance(value, dict):
        return value
    value = event.provenance.get("visibility_scope")
    return value if isinstance(value, dict) else {}


def _email_values(value: Any) -> list[str]:
    if isinstance(value, str):
        normalized = normalize_email(value)
        return [normalized] if normalized is not None else []
    if isinstance(value, list):
        emails: list[str] = []
        for item in value:
            emails.extend(_email_values(item))
        return emails
    return []


def _unique_emails(values: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value for value in values if value))


def _display_name_from_email(email: str) -> str:
    local = email.split("@", 1)[0]
    words = [word for word in re.split(r"[._+-]+", local) if word]
    return " ".join(word.capitalize() for word in words) or email


def _slug(prefix: str, value: str) -> str:
    normalized = _SLUG_RE.sub("-", value.lower()).strip("-")
    if not normalized:
        normalized = "unknown"
    slug = f"{prefix}-{normalized}"
    return slug[:255].rstrip("-")


def _stable_uuid(*parts: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, "\x1f".join(parts)))


def _json_dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)
