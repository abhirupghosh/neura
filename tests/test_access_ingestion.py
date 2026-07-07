"""Tests for Slack and Notion access discovery ingestion runners."""

from __future__ import annotations

import httpx
import pytest

from neura.notion.ingestion import NotionIngestionRunner, ScopedNotionPageClient
from neura.slack.ingestion import SlackAccessDiscoveryRunner


class RecordingIngestRepository:
    def __init__(self) -> None:
        self.rows = []

    async def enqueue_event(self, event):
        self.rows.append(event)
        return event


class FakeNotionClient:
    async def iter_accessible_pages(self):
        return [
            {
                "id": "page-1",
                "url": "https://notion.so/page-1",
                "workspace_id": "ws-1",
                "properties": {
                    "Name": {
                        "type": "title",
                        "title": [{"plain_text": "Product plan"}],
                    }
                },
            },
            {
                "id": "page-2",
                "url": "https://notion.so/page-2",
                "workspace_id": "ws-1",
                "properties": {
                    "Name": {
                        "type": "title",
                        "title": [{"plain_text": "Customer notes"}],
                    }
                },
            },
        ]

    async def list_block_children(self, block_id: str):
        return [
            {
                "type": "paragraph",
                "paragraph": {"rich_text": [{"plain_text": f"Body for {block_id}"}]},
            }
        ]


class FakeSlackClient:
    def __init__(self) -> None:
        self.calls = 0

    async def conversations_list(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return {
                "channels": [
                    {"id": "C1", "name": "general", "is_member": True},
                    {"id": "C2", "name": "not-joined", "is_member": False},
                ],
                "response_metadata": {"next_cursor": "next"},
            }
        return {
            "channels": [
                {"id": "D1", "user": "U1", "is_im": True},
                {"id": "G1", "name": "mpdm-neura", "is_mpim": True},
            ],
            "response_metadata": {"next_cursor": ""},
        }


@pytest.mark.asyncio
async def test_notion_ingestion_runner_enqueues_every_accessible_page() -> None:
    repo = RecordingIngestRepository()
    summary = await NotionIngestionRunner(FakeNotionClient(), repo).run_once()

    assert summary.pages_seen == 2
    assert summary.pages_enqueued == 2
    assert [page["title"] for page in summary.accessible_pages] == [
        "Product plan",
        "Customer notes",
    ]
    assert [row.source_event_id for row in repo.rows] == [
        "notion:ws-1:page-1",
        "notion:ws-1:page-2",
    ]
    assert repo.rows[0].payload["normalized_event"]["payload"]["text"] == "Body for page-1"


@pytest.mark.asyncio
async def test_notion_ingestion_runner_tags_source_refresh_content_events() -> None:
    repo = RecordingIngestRepository()
    provenance_extra = {
        "data_classification": "selected_source_content",
        "content_scope": "selected_page_ids",
        "source_refresh_request": {"source_event_id": "request-1"},
    }

    await NotionIngestionRunner(FakeNotionClient(), repo).run_once(
        provenance_extra=provenance_extra
    )

    assert repo.rows[0].provenance["data_classification"] == "selected_source_content"
    assert repo.rows[0].provenance["content_scope"] == "selected_page_ids"
    assert repo.rows[0].provenance["source_refresh_request"] == {"source_event_id": "request-1"}


@pytest.mark.asyncio
async def test_scoped_notion_page_client_raises_on_selected_page_fetch_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"object": "error"}, request=request)

    client = ScopedNotionPageClient(
        notion_token="token",
        workspace_id="ws-1",
        page_ids=["page-1"],
    )
    await client._inner._client.aclose()  # noqa: SLF001
    client._inner._client = httpx.AsyncClient(  # noqa: SLF001
        base_url="https://api.notion.com/v1",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(httpx.HTTPStatusError):
        await client.iter_accessible_pages()

    await client.aclose()


@pytest.mark.asyncio
async def test_slack_access_discovery_reports_dm_group_and_joined_channels() -> None:
    summary = await SlackAccessDiscoveryRunner(FakeSlackClient()).run_once()

    assert summary.conversations_seen == 4
    assert summary.ingestible_conversations == 3
    assert summary.ingestible_conversation_types == {
        "direct": 1,
        "multi_party": 1,
        "public_channel": 1,
    }
    assert summary.truncated is False
    assert "C1" not in str(summary.to_dict())
    assert "joined" not in str(summary.to_dict())


@pytest.mark.asyncio
async def test_slack_access_discovery_honors_conversation_cap() -> None:
    client = FakeSlackClient()
    summary = await SlackAccessDiscoveryRunner(client).run_once(max_conversations=1)

    assert summary.conversations_seen == 1
    assert summary.ingestible_conversations == 1
    assert summary.ingestible_conversation_types == {"public_channel": 1}
    assert summary.truncated is True
    assert client.calls == 1
