"""Minimal Phase 1 source-event materialization for org-brain E2E gates."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from neura.db.connection import translate_placeholders
from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql
from neura.db.tenant_context import with_tenant
from neura.identity.models import normalize_email
from neura.ingest.models import IngestEventRecord

PHASE_1_MATERIALIZED_SOURCES = frozenset(
    {"teams", "outlook_calendar", "outlook_mailbox", "figma", "railway"}
)
_NAMESPACE = uuid.UUID("399c5f28-8d72-4e62-9be7-7091d8372367")
_SLUG_RE = re.compile(r"[^a-z0-9]+")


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
        await self._execute_materializer_query(
            upsert_sql(
                table="entities",
                insert_columns=columns,
                conflict_columns=("tenant_id", "entity_type", "slug"),
                update_columns=(
                    "display_name",
                    "properties",
                    "metadata",
                    "source",
                    "source_id",
                    "source_ref",
                    "visibility_scope",
                    "compiled_truth_dirty",
                ),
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
    if event.source == "figma":
        return _figma_rows(event, payload)
    if event.source == "railway":
        return _railway_rows(event, payload)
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
    meeting = _source_entity(
        event,
        entity_type="meeting",
        slug_prefix="outlook-meeting",
        source_key=event_id,
        display_name=subject or f"Outlook meeting {event_id}",
        subtype="outlook_calendar_event",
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
