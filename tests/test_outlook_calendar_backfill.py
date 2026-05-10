"""Tests for Outlook Calendar backfill seam."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from neura.ingest.models import IngestEventDraft
from neura.outlook.calendar_backfill import (
    OutlookCalendarBackfillRunner,
    OutlookCalendarBackfillWindow,
)


class FakeOutlookCalendarClient:
    def __init__(self, events: list[dict]) -> None:
        self.events = events
        self.windows: list[OutlookCalendarBackfillWindow] = []

    async def fetch_events(
        self,
        window: OutlookCalendarBackfillWindow,
        *,
        limit: int,
    ) -> list[dict]:
        self.windows.append(window)
        return self.events[:limit]

    async def aclose(self) -> None:
        return None


class RecordingRepository:
    def __init__(self) -> None:
        self.rows: list[IngestEventDraft] = []

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventDraft:
        self.rows.append(event)
        return event


@pytest.mark.asyncio
async def test_outlook_calendar_backfill_dry_run_defaults_to_last_90_days() -> None:
    now = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    client = FakeOutlookCalendarClient(
        [
            {
                "id": "event-1",
                "subject": "Planning",
                "lastModifiedDateTime": "2026-05-10T11:00:00Z",
            }
        ]
    )
    repo = RecordingRepository()
    runner = OutlookCalendarBackfillRunner(client, repo)

    summary = await runner.run(
        OutlookCalendarBackfillWindow(user_id="user-1", now=now),
        dry_run=True,
        limit=10,
    )

    assert summary.to_dict() == {
        "source": "outlook_calendar",
        "dry_run": True,
        "user_id": "user-1",
        "full_history": False,
        "window_start": "2026-02-09T12:00:00Z",
        "window_end": "2026-05-10T12:00:00Z",
        "fetched_events": 1,
        "enqueued_events": 0,
        "event_ids": ["outlook_calendar:backfill:user-1:event-1:2026-05-10T11:00:00Z"],
    }
    assert repo.rows == []
    assert client.windows[0].resolved_start_at() == datetime(2026, 2, 9, 12, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_outlook_calendar_backfill_full_history_opt_in_has_no_window() -> None:
    client = FakeOutlookCalendarClient([{"id": "event-1", "changeKey": "ck-1"}])
    runner = OutlookCalendarBackfillRunner(client)

    summary = await runner.run(
        OutlookCalendarBackfillWindow(user_id="user-1", full_history=True),
        dry_run=True,
        limit=10,
    )

    assert summary.full_history is True
    assert summary.window_start is None
    assert summary.window_end is None
    assert summary.event_ids == ["outlook_calendar:backfill:user-1:event-1:ck-1"]


@pytest.mark.asyncio
async def test_outlook_calendar_backfill_can_enqueue_participant_scoped_events() -> None:
    client = FakeOutlookCalendarClient(
        [
            {
                "id": "event-1",
                "organizer": {"emailAddress": {"address": "owner@abhirupghosh.com"}},
                "attendees": [{"emailAddress": {"address": "guest@abhirupghosh.com"}}],
            }
        ]
    )
    repo = RecordingRepository()
    runner = OutlookCalendarBackfillRunner(client, repo, tenant_id="tenant-1")

    summary = await runner.run(
        OutlookCalendarBackfillWindow(user_id="user-1"),
        dry_run=False,
        limit=10,
    )

    assert summary.fetched_events == 1
    assert summary.enqueued_events == 1
    assert repo.rows[0].tenant_id == "tenant-1"
    assert repo.rows[0].source_ref == "users/user-1/events/event-1"
    assert repo.rows[0].provenance["participant_metadata"] == {
        "organizer": {"name": "", "address": "owner@abhirupghosh.com"},
        "attendees": [
            {
                "name": "",
                "address": "guest@abhirupghosh.com",
                "type": "",
                "response_status": {},
            }
        ],
    }
    assert repo.rows[0].provenance["visibility_scope"]["scope"] == "calendar_participants"
    assert repo.rows[0].provenance["visibility_scope"]["attendee_emails"] == ["guest@abhirupghosh.com"]


@pytest.mark.asyncio
async def test_outlook_calendar_backfill_requires_repository_when_not_dry_run() -> None:
    runner = OutlookCalendarBackfillRunner(FakeOutlookCalendarClient([]))

    with pytest.raises(ValueError, match="repository is required"):
        await runner.run(OutlookCalendarBackfillWindow(user_id="user-1"), dry_run=False)
