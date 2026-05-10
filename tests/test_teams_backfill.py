"""Tests for Microsoft Teams backfill seam."""

from __future__ import annotations

import pytest

from neura.ingest.models import IngestEventDraft
from neura.teams.backfill import TeamsBackfillPartition, TeamsBackfillRunner


class FakeTeamsClient:
    def __init__(self, messages: list[dict]) -> None:
        self.messages = messages
        self.partitions: list[TeamsBackfillPartition] = []

    async def fetch_messages(
        self,
        partition: TeamsBackfillPartition,
        *,
        limit: int,
    ) -> list[dict]:
        self.partitions.append(partition)
        return self.messages[:limit]

    async def aclose(self) -> None:
        return None


class RecordingRepository:
    def __init__(self) -> None:
        self.rows: list[IngestEventDraft] = []

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventDraft:
        self.rows.append(event)
        return event


@pytest.mark.asyncio
async def test_teams_backfill_dry_run_fetches_messages_without_enqueueing() -> None:
    client = FakeTeamsClient(
        [
            {
                "id": "message-1",
                "createdDateTime": "2026-05-10T12:00:00Z",
                "body": {"content": "hello"},
            }
        ]
    )
    repo = RecordingRepository()
    runner = TeamsBackfillRunner(client, repo)

    summary = await runner.run(
        [TeamsBackfillPartition(chat_id="chat-1")],
        dry_run=True,
        limit=10,
    )

    assert summary.to_dict() == {
        "source": "teams",
        "dry_run": True,
        "partitions": 1,
        "fetched_events": 1,
        "enqueued_events": 0,
        "event_ids": ["teams:backfill:chat-1:message-1"],
    }
    assert repo.rows == []
    assert client.partitions[0].chat_id == "chat-1"


@pytest.mark.asyncio
async def test_teams_backfill_can_enqueue_channel_messages() -> None:
    client = FakeTeamsClient([{"id": "message-1", "from": {"user": {"id": "user-1"}}}])
    repo = RecordingRepository()
    runner = TeamsBackfillRunner(client, repo, tenant_id="tenant-1")

    summary = await runner.run(
        [TeamsBackfillPartition(team_id="team-1", channel_id="channel-1")],
        dry_run=False,
        limit=10,
    )

    assert summary.fetched_events == 1
    assert summary.enqueued_events == 1
    assert repo.rows[0].tenant_id == "tenant-1"
    assert repo.rows[0].source_ref == "teams/team-1/channels/channel-1/messages/message-1"
    assert repo.rows[0].provenance["visibility_scope"]["scope"] == "teams_channel"


@pytest.mark.asyncio
async def test_teams_backfill_requires_repository_when_not_dry_run() -> None:
    runner = TeamsBackfillRunner(FakeTeamsClient([]))

    with pytest.raises(ValueError, match="repository is required"):
        await runner.run([TeamsBackfillPartition(chat_id="chat-1")], dry_run=False)
