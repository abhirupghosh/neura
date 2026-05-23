"""Tests for Slack and Notion access discovery ingestion runners."""

from __future__ import annotations

import pytest

from neura.notion.ingestion import NotionIngestionRunner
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
async def test_slack_access_discovery_reports_dm_group_and_joined_channels() -> None:
    summary = await SlackAccessDiscoveryRunner(FakeSlackClient()).run_once()

    assert summary.conversations_seen == 4
    assert [item["id"] for item in summary.ingestible_conversations] == ["C1", "D1", "G1"]
    assert summary.ingestible_conversations[1]["is_im"] is True
    assert summary.ingestible_conversations[2]["is_mpim"] is True
