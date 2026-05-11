"""Tests for Outlook mailbox backfill seam."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

import pytest

from neura.ingest.models import IngestEventDraft
from neura.outlook_mailbox.backfill import (
    OutlookMailboxBackfillPartition,
    OutlookMailboxBackfillRunner,
    OutlookMailboxGraphBackfillClient,
)


@dataclass
class FetchCall:
    partition: OutlookMailboxBackfillPartition
    limit: int
    received_since: datetime
    full_mailbox: bool


class FakeOutlookMailboxClient:
    def __init__(self, messages: list[dict]) -> None:
        self.messages = messages
        self.calls: list[FetchCall] = []

    async def fetch_messages(
        self,
        partition: OutlookMailboxBackfillPartition,
        *,
        limit: int,
        received_since: datetime,
        full_mailbox: bool,
    ) -> list[dict]:
        self.calls.append(
            FetchCall(
                partition=partition,
                limit=limit,
                received_since=received_since,
                full_mailbox=full_mailbox,
            )
        )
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
async def test_outlook_mailbox_backfill_dry_run_defaults_to_last_90_days() -> None:
    client = FakeOutlookMailboxClient(
        [
            {
                "id": "message-1",
                "conversationId": "conversation-1",
                "receivedDateTime": "2026-05-01T12:00:00Z",
                "from": {"emailAddress": {"address": "lead@example.com"}},
                "toRecipients": [{"emailAddress": {"address": "owner@example.com"}}],
            }
        ]
    )
    repo = RecordingRepository()
    now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    runner = OutlookMailboxBackfillRunner(client, repo, now_fn=lambda: now)

    summary = await runner.run(
        [
            OutlookMailboxBackfillPartition(
                mailbox_user_id="mailbox-user-1",
                mailbox_address="owner@example.com",
            )
        ],
        dry_run=True,
        limit=10,
    )

    assert summary.to_dict() == {
        "source": "outlook_mailbox",
        "dry_run": True,
        "full_mailbox": False,
        "partitions": 1,
        "fetched_events": 1,
        "enqueued_events": 0,
        "received_since": "2026-02-09T12:00:00Z",
        "event_ids": ["outlook_mailbox:backfill:mailbox-user-1:message-1"],
    }
    assert repo.rows == []
    assert client.calls[0].received_since == datetime(2026, 2, 9, 12, 0, tzinfo=UTC)
    assert client.calls[0].full_mailbox is False


@pytest.mark.asyncio
async def test_outlook_mailbox_backfill_can_enqueue_full_mailbox_opt_in() -> None:
    client = FakeOutlookMailboxClient(
        [
            {
                "id": "message-1",
                "conversationId": "conversation-1",
                "sender": {"emailAddress": {"address": "lead@example.com"}},
                "toRecipients": [{"emailAddress": {"address": "owner@example.com"}}],
                "flag": {"flagStatus": "flagged"},
            }
        ]
    )
    repo = RecordingRepository()
    runner = OutlookMailboxBackfillRunner(client, repo, tenant_id="tenant-1")

    summary = await runner.run(
        [
            OutlookMailboxBackfillPartition(
                mailbox_user_id="mailbox-user-1",
                mailbox_address="owner@example.com",
            )
        ],
        dry_run=False,
        limit=10,
        full_mailbox=True,
    )

    assert summary.fetched_events == 1
    assert summary.enqueued_events == 1
    assert client.calls[0].full_mailbox is True
    assert repo.rows[0].tenant_id == "tenant-1"
    assert repo.rows[0].source == "outlook_mailbox"
    assert repo.rows[0].source_ref == "users/mailbox-user-1/messages/message-1"
    assert repo.rows[0].provenance["visibility_scope"] == {
        "scope": "outlook_mailbox",
        "source": "outlook_mailbox",
        "mailbox_user_id": "mailbox-user-1",
        "mailbox_address": "owner@example.com",
        "participant_addresses": ["lead@example.com", "owner@example.com"],
        "restricted": True,
    }


@pytest.mark.asyncio
async def test_outlook_mailbox_backfill_requires_repository_when_not_dry_run() -> None:
    runner = OutlookMailboxBackfillRunner(FakeOutlookMailboxClient([]))

    with pytest.raises(ValueError, match="repository is required"):
        await runner.run(
            [OutlookMailboxBackfillPartition(mailbox_user_id="mailbox-user-1")],
            dry_run=False,
        )


@pytest.mark.asyncio
async def test_graph_client_default_queries_sent_flagged_and_recent_messages() -> None:
    client = OutlookMailboxGraphBackfillClient(
        access_token="test-token",
        base_url="https://graph.example.test/v1.0",
    )

    requests = client._requests(  # noqa: SLF001 - query planning is the seam under test.
        OutlookMailboxBackfillPartition(mailbox_user_id="mailbox-user-1"),
        datetime(2026, 2, 9, 12, 0, tzinfo=UTC),
        full_mailbox=False,
    )
    await client.aclose()

    assert [url for url, _params in requests] == [
        "https://graph.example.test/v1.0/users/mailbox-user-1/mailFolders/sentitems/messages",
        "https://graph.example.test/v1.0/users/mailbox-user-1/messages",
        "https://graph.example.test/v1.0/users/mailbox-user-1/messages",
    ]
    assert requests[1][1]["$filter"] == "flag/flagStatus eq 'flagged'"
    assert requests[2][1]["$filter"] == "receivedDateTime ge 2026-02-09T12:00:00Z"


@pytest.mark.asyncio
async def test_graph_client_full_mailbox_opt_in_widens_to_all_messages() -> None:
    client = OutlookMailboxGraphBackfillClient(
        access_token="test-token",
        base_url="https://graph.example.test/v1.0",
    )

    requests = client._requests(  # noqa: SLF001 - query planning is the seam under test.
        OutlookMailboxBackfillPartition(mailbox_user_id="mailbox-user-1"),
        datetime(2026, 2, 9, 12, 0, tzinfo=UTC),
        full_mailbox=True,
    )
    await client.aclose()

    assert requests == [
        (
            "https://graph.example.test/v1.0/users/mailbox-user-1/messages",
            {
                "$select": (
                    "id,conversationId,internetMessageId,receivedDateTime,sentDateTime,"
                    "from,sender,toRecipients,ccRecipients,bccRecipients,subject,webLink,flag"
                ),
                "$orderby": "receivedDateTime desc",
            },
        )
    ]
