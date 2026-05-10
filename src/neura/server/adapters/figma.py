"""Figma polling event adapter."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from neura.events.normalized import NormalizedEvent
from neura.ingest.models import IngestEventDraft, payload_fingerprint, stable_event_id

FigmaEventKind = Literal["file", "comment", "version", "update"]


def parse_figma_event(
    event: dict[str, Any],
    *,
    kind: FigmaEventKind,
    team_id: str | None = None,
    project_id: str | None = None,
    file_key: str | None = None,
) -> NormalizedEvent:
    """Parse a polled Figma resource into a normalized org-brain event."""
    ids = _figma_ids(
        event,
        kind=kind,
        team_id=team_id,
        project_id=project_id,
        file_key=file_key,
    )
    actor = _figma_actor(event)
    updated_at = _figma_updated_at(event, kind=kind)
    source_ref = _figma_source_ref(kind, ids)
    visibility_scope = _figma_visibility_scope(ids)

    payload = {
        "team_id": ids.get("team_id", ""),
        "project_id": ids.get("project_id", ""),
        "file_key": ids.get("file_key", ""),
        "node_id": ids.get("node_id", ""),
        "comment_id": ids.get("comment_id", ""),
        "version_id": ids.get("version_id", ""),
        "source_ref": source_ref,
        "updated_at": updated_at.isoformat(),
        "actor": actor,
        "visibility_scope": visibility_scope,
        "resource": event,
    }

    return NormalizedEvent(
        source="figma",
        event_type=f"figma_{kind}",
        action=_figma_action(event, kind=kind),
        repo_owner=ids.get("team_id", ""),
        repo_name=_figma_partition_name(ids),
        sender=str(actor.get("id") or actor.get("handle") or ""),
        payload=payload,
        timestamp=updated_at,
    )


def build_figma_ingest_event(
    event: dict[str, Any],
    *,
    kind: FigmaEventKind,
    normalized: NormalizedEvent | None = None,
    team_id: str | None = None,
    project_id: str | None = None,
    file_key: str | None = None,
    tenant_id: str = "platform",
) -> IngestEventDraft:
    """Build the org-brain ingest queue row for a polled Figma resource."""
    normalized = normalized or parse_figma_event(
        event,
        kind=kind,
        team_id=team_id,
        project_id=project_id,
        file_key=file_key,
    )
    ids = normalized.payload
    source_event_id = _figma_source_event_id(event, kind=kind, normalized=normalized)
    source_ref = str(ids.get("source_ref") or source_event_id)
    visibility_scope = normalized.payload.get("visibility_scope", {})
    return IngestEventDraft(
        tenant_id=tenant_id,
        source="figma",
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=normalized.event_type,
        payload={
            "normalized_event": normalized.model_dump(mode="json"),
            "raw_event": event,
        },
        provenance={
            "adapter": "figma",
            "source_event_id": source_event_id,
            "source_ref": source_ref,
            "team_id": ids.get("team_id", ""),
            "project_id": ids.get("project_id", ""),
            "file_key": ids.get("file_key", ""),
            "node_id": ids.get("node_id", ""),
            "comment_id": ids.get("comment_id", ""),
            "version_id": ids.get("version_id", ""),
            "updated_at": ids.get("updated_at", ""),
            "actor": ids.get("actor", {}),
            "visibility_scope": visibility_scope,
        },
    )


async def record_figma_ingest_event(
    event: dict[str, Any],
    repository: Any,
    *,
    kind: FigmaEventKind,
    normalized: NormalizedEvent | None = None,
    team_id: str | None = None,
    project_id: str | None = None,
    file_key: str | None = None,
    tenant_id: str = "platform",
) -> Any:
    """Write a polled Figma resource to ``ingest_events`` using the supplied repository."""
    return await repository.enqueue_event(
        build_figma_ingest_event(
            event,
            kind=kind,
            normalized=normalized,
            team_id=team_id,
            project_id=project_id,
            file_key=file_key,
            tenant_id=tenant_id,
        )
    )


def _figma_ids(
    event: dict[str, Any],
    *,
    kind: FigmaEventKind,
    team_id: str | None = None,
    project_id: str | None = None,
    file_key: str | None = None,
) -> dict[str, str]:
    ids = {
        "team_id": team_id or event.get("team_id") or event.get("teamId"),
        "project_id": project_id or event.get("project_id") or event.get("projectId"),
        "file_key": file_key or event.get("file_key") or event.get("fileKey") or event.get("key"),
        "node_id": event.get("node_id") or event.get("nodeId"),
        "comment_id": event.get("comment_id")
        or event.get("commentId")
        or (event.get("id") if kind == "comment" else None),
        "version_id": event.get("version_id") or event.get("versionId"),
    }

    if not ids["version_id"] and kind == "version":
        ids["version_id"] = event.get("id")

    return {key: str(value) for key, value in ids.items() if value not in (None, "")}


def _figma_actor(event: dict[str, Any]) -> dict[str, Any]:
    user = event.get("user") or event.get("actor") or event.get("created_by")
    if not isinstance(user, dict):
        return {}
    return {
        "id": str(user.get("id") or ""),
        "handle": str(user.get("handle") or user.get("name") or ""),
        "email": str(user.get("email") or ""),
    }


def _figma_updated_at(event: dict[str, Any], *, kind: FigmaEventKind) -> datetime:
    candidate_keys = {
        "file": ("last_modified", "lastModified", "updated_at", "updatedAt", "created_at"),
        "update": ("last_modified", "lastModified", "updated_at", "updatedAt", "created_at"),
        "comment": ("updated_at", "updatedAt", "resolved_at", "resolvedAt", "created_at"),
        "version": ("created_at", "createdAt", "updated_at", "updatedAt"),
    }[kind]
    for key in candidate_keys:
        timestamp = _parse_datetime(event.get(key))
        if timestamp is not None:
            return timestamp
    return datetime.now(UTC)


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        timestamp = value
    elif isinstance(value, str) and value:
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None

    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=UTC)
    return timestamp.astimezone(UTC)


def _figma_visibility_scope(ids: dict[str, str]) -> dict[str, Any]:
    file_key = ids.get("file_key")
    if file_key:
        return {
            "scope": "figma_file",
            "source": "figma",
            "team_id": ids.get("team_id", ""),
            "project_id": ids.get("project_id", ""),
            "file_key": file_key,
            "restricted": True,
        }

    project_id = ids.get("project_id")
    if project_id:
        return {
            "scope": "figma_project",
            "source": "figma",
            "team_id": ids.get("team_id", ""),
            "project_id": project_id,
            "restricted": True,
        }

    team_id = ids.get("team_id")
    if team_id:
        return {
            "scope": "figma_team",
            "source": "figma",
            "team_id": team_id,
            "restricted": True,
        }

    return {"scope": "figma_unknown", "source": "figma", "restricted": True}


def _figma_source_ref(kind: FigmaEventKind, ids: dict[str, str]) -> str:
    file_key = ids.get("file_key")
    if kind == "comment" and file_key:
        return f"figma/files/{file_key}/comments/{ids.get('comment_id', '')}"
    if kind == "version" and file_key:
        return f"figma/files/{file_key}/versions/{ids.get('version_id', '')}"
    if file_key:
        return f"figma/files/{file_key}"
    if ids.get("project_id"):
        return f"figma/projects/{ids['project_id']}"
    if ids.get("team_id"):
        return f"figma/teams/{ids['team_id']}"
    return stable_event_id("figma", kind)


def _figma_partition_name(ids: dict[str, str]) -> str:
    if ids.get("file_key"):
        return f"file/{ids['file_key']}"
    if ids.get("project_id"):
        return f"project/{ids['project_id']}"
    if ids.get("team_id"):
        return f"team/{ids['team_id']}"
    return "unknown"


def _figma_action(event: dict[str, Any], *, kind: FigmaEventKind) -> str:
    if kind == "comment" and event.get("resolved_at"):
        return "resolved"
    if kind == "version":
        return "created"
    if kind == "update":
        return "updated"
    return str(event.get("action") or "polled")


def _figma_source_event_id(
    event: dict[str, Any],
    *,
    kind: FigmaEventKind,
    normalized: NormalizedEvent,
) -> str:
    payload = normalized.payload
    updated_at = payload.get("updated_at", "")
    if kind == "comment" and payload.get("comment_id"):
        return stable_event_id(
            "figma",
            "comment",
            payload.get("file_key"),
            payload.get("comment_id"),
            updated_at,
        )
    if kind == "version" and payload.get("version_id"):
        return stable_event_id(
            "figma",
            "version",
            payload.get("file_key"),
            payload.get("version_id"),
        )
    if kind in {"file", "update"} and payload.get("file_key"):
        return stable_event_id("figma", kind, payload.get("file_key"), updated_at)
    return payload_fingerprint("figma", event)
