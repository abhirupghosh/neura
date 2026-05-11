"""Tests for the Outlook Calendar ingest adapter."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.config import get_settings
from neura.ingest.models import IngestEventDraft
from neura.server.adapters.outlook_calendar import (
    build_outlook_calendar_ingest_event,
    parse_outlook_calendar_notification,
    record_outlook_calendar_ingest_event,
)
from neura.server.app import router as webhook_router


class RecordingIngestRepository:
    def __init__(self) -> None:
        self.rows: list[IngestEventDraft] = []

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventDraft:
        self.rows.append(event)
        return event


class AppContext:
    def __init__(self, repo: RecordingIngestRepository) -> None:
        self.ingest_event_repo = repo
        self.db_pool = None


def _enable_graph_client_state(monkeypatch) -> str:
    get_settings.cache_clear()
    monkeypatch.setenv("MICROSOFT_GRAPH_WEBHOOK_CLIENT_STATE", "test-client-state")
    return "test-client-state"


def test_parse_calendar_notification_uses_participant_visibility() -> None:
    notification = {
        "subscriptionId": "sub-1",
        "changeType": "updated",
        "tenantId": "ms-tenant-1",
        "resource": "users/user-1/events/event-1",
        "resourceData": {
            "@odata.type": "#Microsoft.Graph.Event",
            "id": "event-1",
            "@odata.etag": "W/etag-1",
            "lastModifiedDateTime": "2026-05-10T12:00:00Z",
            "organizer": {"emailAddress": {"address": "organizer@abhirupghosh.com"}},
            "attendees": [
                {"emailAddress": {"address": "Sapna@abhirupghosh.com"}},
                {"emailAddress": {"address": "abhirup@abhirupghosh.com"}},
            ],
        },
    }

    event = parse_outlook_calendar_notification(notification)

    assert event.source == "outlook_calendar"
    assert event.event_type == "calendar_event"
    assert event.action == "updated"
    assert event.repo_owner == "ms-tenant-1"
    assert event.repo_name == "user/user-1"
    assert event.sender == "organizer@abhirupghosh.com"
    assert event.payload["event_id"] == "event-1"
    assert event.payload["source_revision"] == "W/etag-1"
    assert event.payload["participant_metadata"] == {
        "organizer": {"name": "", "address": "organizer@abhirupghosh.com"},
        "attendees": [
            {
                "name": "",
                "address": "abhirup@abhirupghosh.com",
                "type": "",
                "response_status": {},
            },
            {
                "name": "",
                "address": "sapna@abhirupghosh.com",
                "type": "",
                "response_status": {},
            },
        ],
    }
    assert event.payload["visibility_scope"] == {
        "scope": "calendar_participants",
        "source": "outlook_calendar",
        "event_id": "event-1",
        "calendar_owner_id": "user-1",
        "organizer_email": "organizer@abhirupghosh.com",
        "attendee_emails": ["abhirup@abhirupghosh.com", "sapna@abhirupghosh.com"],
        "participant_user_ids": ["user-1"],
        "participant_resolution": "complete",
        "restricted": True,
    }


def test_parse_calendar_notification_without_attendees_stays_restricted() -> None:
    notification = {
        "subscriptionId": "sub-1",
        "changeType": "created",
        "tenantId": "ms-tenant-1",
        "resource": "users/user-1/events/event-1",
        "resourceData": {"id": "event-1", "@odata.type": "#Microsoft.Graph.Event"},
    }

    event = parse_outlook_calendar_notification(notification)

    assert event.payload["visibility_scope"] == {
        "scope": "calendar_participants",
        "source": "outlook_calendar",
        "event_id": "event-1",
        "calendar_owner_id": "user-1",
        "organizer_email": "",
        "attendee_emails": [],
        "participant_user_ids": ["user-1"],
        "participant_resolution": "pending",
        "restricted": True,
    }


def test_build_outlook_calendar_ingest_event_wraps_raw_event_and_provenance() -> None:
    notification = {
        "subscriptionId": "sub-1",
        "changeType": "created",
        "resource": "users/user-1/events/event-1",
        "resourceData": {
            "id": "event-1",
            "@odata.type": "#Microsoft.Graph.Event",
            "@odata.etag": "etag-1",
        },
    }

    row = build_outlook_calendar_ingest_event(notification)

    assert row.tenant_id == "platform"
    assert row.source == "outlook_calendar"
    assert row.event_type == "calendar_event"
    assert row.source_event_id == (
        "outlook_calendar:sub-1:created:users/user-1/events/event-1:event-1:etag-1"
    )
    assert row.payload["normalized_event"]["source"] == "outlook_calendar"
    assert row.payload["raw_event"] is notification
    assert row.provenance["adapter"] == "outlook_calendar"
    assert row.provenance["visibility_scope"]["scope"] == "calendar_participants"


async def test_record_outlook_calendar_ingest_event_uses_repository() -> None:
    repo = RecordingIngestRepository()
    notification = {
        "subscriptionId": "sub-1",
        "changeType": "created",
        "resource": "users/user-1/events/event-1",
        "resourceData": {"id": "event-1"},
    }

    await record_outlook_calendar_ingest_event(notification, repo)

    assert len(repo.rows) == 1
    assert repo.rows[0].source == "outlook_calendar"


def test_outlook_calendar_webhook_validation_token_returns_plain_text() -> None:
    app = FastAPI()
    app.include_router(webhook_router)
    client = TestClient(app)

    response = client.post("/webhook/outlook/calendar?validationToken=abc123")

    assert response.status_code == 200
    assert response.text == "abc123"
    assert response.headers["content-type"].startswith("text/plain")


def test_outlook_calendar_webhook_queues_each_notification(monkeypatch) -> None:
    client_state = _enable_graph_client_state(monkeypatch)
    repo = RecordingIngestRepository()
    app = FastAPI()
    app.state.ctx = AppContext(repo)
    app.include_router(webhook_router)
    client = TestClient(app)

    response = client.post(
        "/webhook/outlook/calendar",
        json={
            "value": [
                {
                    "subscriptionId": "sub-1",
                    "clientState": client_state,
                    "changeType": "created",
                    "resource": "users/user-1/events/event-1",
                    "resourceData": {"id": "event-1"},
                },
                {
                    "subscriptionId": "sub-2",
                    "clientState": client_state,
                    "changeType": "updated",
                    "resource": "users/user-2/events/event-2",
                    "resourceData": {"id": "event-2", "@odata.etag": "etag-2"},
                },
            ]
        },
    )

    assert response.status_code == 200
    assert response.json() == {"status": "accepted", "source": "outlook_calendar", "queued": 2}
    assert [row.source for row in repo.rows] == ["outlook_calendar", "outlook_calendar"]
    assert repo.rows[0].provenance["visibility_scope"]["scope"] == "calendar_participants"
    assert repo.rows[1].provenance["visibility_scope"]["calendar_owner_id"] == "user-2"
