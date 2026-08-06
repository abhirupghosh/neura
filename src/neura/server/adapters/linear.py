"""Historical Linear webhook → ingest adapter.

Phase D removed the live Linear product surface (``POST /webhook/linear``
and ``api_linear``). This module remains so the materializer can still
replay historical Linear ingest events and unit tests can build drafts.
It is not registered as a live webhook route.
"""

from __future__ import annotations

from typing import Any

from neura.flows.base import NormalizedEvent
from neura.ingest.models import IngestEventDraft, payload_fingerprint, stable_event_id


def parse_linear_webhook(payload: dict[str, Any]) -> NormalizedEvent:
    """Parse a Linear webhook delivery into a NormalizedEvent.

    Handles:
      - Issue create / update events (``type == "Issue"``)
      - Comment create events (``type == "Comment"``)
      - Project update events (``type == "Project"``)

    Args:
        payload: The raw JSON body from a Linear webhook POST.

    Returns:
        A NormalizedEvent with ``source="linear"``.
    """
    action = payload.get("action", "")
    data_type = payload.get("type", "unknown")
    data = payload.get("data", {})

    # Derive a meaningful event_type from the Linear object type
    event_type = _linear_type_to_event_type(data_type)

    # Extract repo/organization context from the team or organization
    team = data.get("team", {})
    organization = payload.get("organizationId", "")

    return NormalizedEvent(
        source="linear",
        event_type=event_type,
        action=action,
        repo_owner=organization,
        repo_name=team.get("key", ""),
        payload={
            "id": data.get("id", ""),
            "title": data.get("title", ""),
            "description": data.get("description", ""),
            "state": data.get("state", {}),
            "assignee": data.get("assignee", {}),
            "priority": data.get("priority", 0),
            "team_id": team.get("id", ""),
            "team_key": team.get("key", ""),
            "labels": data.get("labels", []),
            "url": data.get("url", ""),
            "creator_id": data.get("creatorId", ""),
            "data_type": data_type,
            "raw": payload,
        },
    )


def build_linear_ingest_event(
    payload: dict[str, Any],
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> IngestEventDraft:
    """Build the org-brain ingest queue row for a Linear webhook signal."""
    normalized = normalized or parse_linear_webhook(payload)
    data = payload.get("data", {})
    source_event_id = _linear_source_event_id(payload)
    source_ref = data.get("url") or stable_event_id(
        "linear",
        payload.get("organizationId", ""),
        payload.get("type", ""),
        data.get("id", ""),
    )
    return IngestEventDraft(
        tenant_id=tenant_id,
        source="linear",
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=normalized.event_type,
        payload={
            "normalized_event": normalized.model_dump(mode="json"),
            "raw_event": payload,
        },
        provenance={
            "adapter": "linear",
            "source_event_id": source_event_id,
            "source_ref": source_ref,
            "organization_id": payload.get("organizationId", ""),
            "data_id": data.get("id", ""),
            "data_type": payload.get("type", ""),
        },
    )


async def record_linear_ingest_event(
    payload: dict[str, Any],
    repository: Any,
    *,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
) -> Any:
    """Write a Linear signal to ``ingest_events`` using the supplied repository."""
    return await repository.enqueue_event(
        build_linear_ingest_event(payload, normalized=normalized, tenant_id=tenant_id)
    )


def _linear_type_to_event_type(data_type: str) -> str:
    """Map Linear's ``type`` field to a normalized event type string."""
    mapping = {
        "Issue": "issue",
        "Comment": "comment",
        "Project": "project",
        "Cycle": "cycle",
        "IssueLabel": "label",
    }
    return mapping.get(data_type, data_type.lower())


def _linear_source_event_id(payload: dict[str, Any]) -> str:
    explicit_id = payload.get("webhookId") or payload.get("id")
    if explicit_id:
        return str(explicit_id)
    data = payload.get("data", {})
    parts = (
        payload.get("organizationId", ""),
        payload.get("type", ""),
        payload.get("action", ""),
        data.get("id", ""),
        payload.get("webhookTimestamp") or data.get("updatedAt") or data.get("createdAt"),
    )
    if any(parts):
        return stable_event_id("linear", *parts)
    return payload_fingerprint("linear", payload)
