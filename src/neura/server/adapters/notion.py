"""Notion page adapter for org-brain ingestion."""

from __future__ import annotations

from typing import Any

from neura.events.normalized import NormalizedEvent
from neura.ingest.models import IngestEventDraft, payload_fingerprint, stable_event_id


def parse_notion_page(
    page: dict[str, Any],
    *,
    blocks: list[dict[str, Any]] | None = None,
) -> NormalizedEvent:
    """Parse a Notion page object into a normalized ingest event."""
    page_id = str(page.get("id") or "")
    title = _page_title(page)
    url = str(page.get("url") or "")
    workspace_id = str(page.get("workspace_id") or "")
    parent = page.get("parent") if isinstance(page.get("parent"), dict) else {}
    return NormalizedEvent(
        source="notion",
        event_type="page_accessible",
        action="discovered",
        payload={
            "page_id": page_id,
            "title": title,
            "url": url,
            "workspace_id": workspace_id,
            "parent": parent,
            "last_edited_time": page.get("last_edited_time"),
            "created_time": page.get("created_time"),
            "archived": bool(page.get("archived", False)),
            "in_trash": bool(page.get("in_trash", False)),
            "text": _blocks_text(blocks or []),
            "blocks": blocks or [],
            "visibility_scope": {
                "scope": "notion_integration_access",
                "workspace_id": workspace_id,
                "page_id": page_id,
                "restricted": True,
            },
        },
    )


def build_notion_ingest_event(
    page: dict[str, Any],
    *,
    blocks: list[dict[str, Any]] | None = None,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
    provenance_extra: dict[str, Any] | None = None,
) -> IngestEventDraft:
    """Build the org-brain ingest queue row for an accessible Notion page."""
    normalized = normalized or parse_notion_page(page, blocks=blocks)
    page_id = str(page.get("id") or normalized.payload.get("page_id") or "")
    workspace_id = str(page.get("workspace_id") or normalized.payload.get("workspace_id") or "")
    source_event_id = stable_event_id("notion", workspace_id, page_id)
    if not page_id:
        source_event_id = payload_fingerprint("notion", page)
    source_ref = str(page.get("url") or normalized.payload.get("url") or source_event_id)
    provenance = {
        "adapter": "notion",
        "source_event_id": source_event_id,
        "source_ref": source_ref,
        "workspace_id": workspace_id,
        "page_id": page_id,
        "visibility_scope": normalized.payload.get("visibility_scope", {}),
    }
    if provenance_extra:
        provenance.update(provenance_extra)
    return IngestEventDraft(
        tenant_id=tenant_id,
        source="notion",
        source_event_id=source_event_id,
        source_ref=source_ref,
        event_type=normalized.event_type,
        payload={
            "normalized_event": normalized.model_dump(mode="json"),
            "raw_event": page,
        },
        provenance=provenance,
    )


async def record_notion_ingest_event(
    page: dict[str, Any],
    repository: Any,
    *,
    blocks: list[dict[str, Any]] | None = None,
    normalized: NormalizedEvent | None = None,
    tenant_id: str = "platform",
    provenance_extra: dict[str, Any] | None = None,
) -> Any:
    """Write a Notion page signal to ``ingest_events`` using the supplied repository."""
    return await repository.enqueue_event(
        build_notion_ingest_event(
            page,
            blocks=blocks,
            normalized=normalized,
            tenant_id=tenant_id,
            provenance_extra=provenance_extra,
        )
    )


def _page_title(page: dict[str, Any]) -> str:
    properties = page.get("properties")
    if not isinstance(properties, dict):
        return str(page.get("title") or page.get("id") or "Untitled")
    for value in properties.values():
        if not isinstance(value, dict) or value.get("type") != "title":
            continue
        title = _rich_text_plain(value.get("title"))
        if title:
            return title
    return str(page.get("title") or page.get("id") or "Untitled")


def _blocks_text(blocks: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for block in blocks:
        block_type = str(block.get("type") or "")
        value = block.get(block_type)
        if isinstance(value, dict):
            text = _rich_text_plain(value.get("rich_text"))
            if text:
                lines.append(text)
    return "\n".join(lines)


def _rich_text_plain(value: Any) -> str:
    if not isinstance(value, list):
        return ""
    return "".join(
        str(item.get("plain_text") or "") for item in value if isinstance(item, dict)
    ).strip()
