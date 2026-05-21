"""Tests for the Notion ingest adapter."""

from __future__ import annotations

import pytest

from neura.server.adapters.notion import (
    build_notion_ingest_event,
    parse_notion_page,
    record_notion_ingest_event,
)


class RecordingIngestRepository:
    def __init__(self) -> None:
        self.rows = []

    async def enqueue_event(self, event):
        self.rows.append(event)
        return event


def test_parse_notion_page_extracts_title_and_block_text() -> None:
    page = _page()
    blocks = [
        {
            "type": "paragraph",
            "paragraph": {"rich_text": [{"plain_text": "Customer context"}]},
        },
        {
            "type": "heading_2",
            "heading_2": {"rich_text": [{"plain_text": "Decisions"}]},
        },
    ]

    event = parse_notion_page(page, blocks=blocks)

    assert event.source == "notion"
    assert event.event_type == "page_accessible"
    assert event.action == "discovered"
    assert event.payload["page_id"] == "page-1"
    assert event.payload["title"] == "Roadmap"
    assert event.payload["text"] == "Customer context\nDecisions"
    assert event.payload["visibility_scope"] == {
        "scope": "notion_integration_access",
        "workspace_id": "ws-1",
        "page_id": "page-1",
        "restricted": True,
    }


def test_build_notion_ingest_event_wraps_normalized_event_and_provenance() -> None:
    draft = build_notion_ingest_event(_page())

    assert draft.source == "notion"
    assert draft.source_event_id == "notion:ws-1:page-1"
    assert draft.source_ref == "https://notion.so/page-1"
    assert draft.event_type == "page_accessible"
    assert draft.payload["normalized_event"]["payload"]["title"] == "Roadmap"
    assert draft.provenance["workspace_id"] == "ws-1"
    assert draft.provenance["page_id"] == "page-1"


@pytest.mark.asyncio
async def test_record_notion_ingest_event_uses_repository() -> None:
    repo = RecordingIngestRepository()

    await record_notion_ingest_event(_page(), repo)

    assert len(repo.rows) == 1
    assert repo.rows[0].source == "notion"


def _page() -> dict:
    return {
        "id": "page-1",
        "url": "https://notion.so/page-1",
        "workspace_id": "ws-1",
        "last_edited_time": "2026-05-20T12:00:00Z",
        "properties": {
            "Name": {
                "type": "title",
                "title": [{"plain_text": "Roadmap"}],
            }
        },
    }
