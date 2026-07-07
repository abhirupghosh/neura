"""Focused Phase 1 webhook ingest materialization tests."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from neura.events.normalized import NormalizedEvent
from neura.ingest.materializer import _WINDOWS_TIMEZONE_ALIASES, SourceEventMaterializer
from neura.ingest.models import IngestEventDraft, IngestEventRecord
from neura.server.adapters.circleback import build_circleback_ingest_event
from neura.server.adapters.figma import build_figma_ingest_event
from neura.server.adapters.github import build_github_ingest_event
from neura.server.adapters.linear import build_linear_ingest_event
from neura.server.adapters.notion import build_notion_ingest_event
from neura.server.adapters.outlook_calendar import build_outlook_calendar_ingest_event
from neura.server.adapters.outlook_mailbox import build_outlook_mailbox_ingest_event
from neura.server.adapters.railway import build_railway_ingest_event
from neura.server.adapters.slack import build_slack_ingest_event
from neura.server.adapters.teams import build_teams_ingest_event
from neura.server.app import _safe_enqueue_ingest_event


class RecordingDb:
    dialect = "postgres"

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.pool = _RecordingPool(self)

    async def execute(self, query: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        return []


class _RecordingPool:
    def __init__(self, db: RecordingDb) -> None:
        self._db = db

    def acquire(self) -> _RecordingAcquire:
        return _RecordingAcquire(_RecordingConn(self._db))


class _RecordingAcquire:
    def __init__(self, conn: _RecordingConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _RecordingConn:
        return self._conn

    async def __aexit__(self, *args: Any) -> None:
        return None


class _RecordingTransaction:
    def __init__(self, conn: _RecordingConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _RecordingTransaction:
        self._conn.in_transaction = True
        return self

    async def __aexit__(self, *args: Any) -> None:
        self._conn.in_transaction = False


class _RecordingConn:
    def __init__(self, db: RecordingDb) -> None:
        self._db = db
        self.in_transaction = False

    def transaction(self) -> _RecordingTransaction:
        return _RecordingTransaction(self)

    def is_in_transaction(self) -> bool:
        return self.in_transaction

    async def fetchval(self, _query: str, *_args: Any) -> None:
        return None

    async def execute(self, query: str, *args: Any) -> None:
        self._db.calls.append((query, args))


class RecordingPostgresDb(RecordingDb):
    dialect = "postgres"


class RecordingPostgresConn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def execute(self, query: str, *args: Any) -> None:
        self.calls.append((query, args))


class DuplicateIngestRepository:
    def __init__(self, db: RecordingDb) -> None:
        self._db = db

    async def enqueue_event(self, event: IngestEventDraft) -> None:
        return None


class SuccessfulIngestRepository:
    def __init__(self, db: RecordingDb) -> None:
        self._db = db

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventRecord:
        return _record(event)


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_teams_entities_and_edge() -> None:
    db = RecordingDb()
    draft = build_teams_ingest_event(
        {
            "subscriptionId": "sub-1",
            "changeType": "created",
            "resource": "teams('team-1')/channels('channel-1')/messages('message-1')",
            "resourceData": {"id": "message-1", "@odata.type": "#Microsoft.Graph.chatMessage"},
            "membershipType": "private",
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    assert [args[2] for args in entities] == ["artifact", "artifact"]
    assert {json.loads(args[6])["subtype"] for args in entities} == {
        "teams_channel",
        "teams_message",
    }
    assert edges[0][4] == "TEAMS_MESSAGE_IN"


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_calendar_meeting_people_and_edges() -> None:
    db = RecordingDb()
    draft = build_outlook_calendar_ingest_event(
        {
            "subscriptionId": "sub-1",
            "changeType": "created",
            "resource": "users/sapna-g/events/event-1",
            "resourceData": {
                "id": "event-1",
                "@odata.type": "#Microsoft.Graph.Event",
                "subject": "Launch review",
                "start": {"dateTime": "2030-01-01T18:00:00", "timeZone": "UTC"},
                "end": {"dateTime": "2030-01-01T18:30:00", "timeZone": "UTC"},
                "webLink": "https://outlook.office.com/calendar/item/event-1",
                "organizer": {"emailAddress": {"address": "Sapna@Neura.ai"}},
                "attendees": [
                    {"emailAddress": {"address": "abhirup@abhirupghosh.com"}},
                    {"emailAddress": {"address": "codex-e2e@abhirupghosh.com"}},
                ],
            },
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    assert [args[2] for args in entities].count("meeting") == 1
    assert [args[2] for args in entities].count("person") == 3
    meeting = next(args for args in entities if args[2] == "meeting")
    properties = json.loads(meeting[6])
    assert properties["starts_at"] == "2030-01-01T18:00:00Z"
    assert properties["ends_at"] == "2030-01-01T18:30:00Z"
    assert properties["duration_minutes"] == 30
    assert properties["web_link"] == "https://outlook.office.com/calendar/item/event-1"
    assert [attendee["email"] for attendee in properties["attendees"]] == [
        "sapna@abhirupghosh.com",
        "abhirup@abhirupghosh.com",
        "codex-e2e@abhirupghosh.com",
    ]
    assert {args[4] for args in edges} == {"CALENDAR_INVITEE"}
    assert len(edges) == 3


def test_circleback_ingest_event_drops_raw_meeting_content() -> None:
    draft = build_circleback_ingest_event(
        {
            "id": "circleback-meeting-1",
            "title": "Customer discovery",
            "url": "https://meetings.example/circleback-meeting-1",
            "started_at": "2030-01-01T18:00:00Z",
            "ended_at": "2030-01-01T18:30:00Z",
            "participants": [{"name": "Sapna Gupta", "email": "sapna@abhirupghosh.com"}],
            "transcript": "SECRET transcript should not persist",
            "summary": "SECRET summary should not persist",
            "action_items": [{"title": "SECRET action should not persist"}],
            "decisions": [{"title": "SECRET decision should not persist"}],
            "visibility_scope": {
                "scope": "calendar_participants",
                "attendee_emails": ["sapna@abhirupghosh.com"],
                "restricted": True,
                "token": "SECRET visibility token should not persist",
            },
        }
    )

    serialized = json.dumps(draft.payload, sort_keys=True)
    assert "SECRET transcript should not persist" not in serialized
    assert "SECRET summary should not persist" not in serialized
    assert "SECRET action should not persist" not in serialized
    assert "SECRET decision should not persist" not in serialized
    assert "SECRET visibility token should not persist" not in serialized
    normalized_payload = draft.payload["normalized_event"]["payload"]
    assert normalized_payload["content"] == {
        "has_transcript": True,
        "transcript_length": len("SECRET transcript should not persist"),
        "has_summary": True,
        "summary_length": len("SECRET summary should not persist"),
        "action_item_count": 1,
        "decision_count": 1,
    }
    assert normalized_payload["visibility_scope"] == {
        "scope": "calendar_participants",
        "attendee_emails": ["sapna@abhirupghosh.com"],
        "restricted": True,
    }


def test_circleback_ingest_event_sanitizes_supplied_normalized_payload() -> None:
    normalized = NormalizedEvent(
        source="circleback",
        event_type="meeting",
        action="upsert",
        payload={
            "meeting_id": "circleback-normalized-1",
            "title": "Normalized customer discovery",
            "transcript": "SECRET normalized transcript should not persist",
            "summary": "SECRET normalized summary should not persist",
            "action_items": [{"title": "SECRET normalized action should not persist"}],
            "decisions": [{"title": "SECRET normalized decision should not persist"}],
            "participants": [{"name": "Sapna Gupta", "email": "sapna@abhirupghosh.com"}],
        },
    )

    draft = build_circleback_ingest_event({}, normalized=normalized)

    serialized = json.dumps(draft.payload, sort_keys=True)
    assert "SECRET normalized transcript should not persist" not in serialized
    assert "SECRET normalized summary should not persist" not in serialized
    assert "SECRET normalized action should not persist" not in serialized
    assert "SECRET normalized decision should not persist" not in serialized
    payload = draft.payload["normalized_event"]["payload"]
    assert payload["meeting_id"] == "circleback-normalized-1"
    assert payload["content"] == {
        "has_transcript": True,
        "transcript_length": len("SECRET normalized transcript should not persist"),
        "has_summary": True,
        "summary_length": len("SECRET normalized summary should not persist"),
        "action_item_count": 1,
        "decision_count": 1,
    }


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_circleback_meeting_metadata_only() -> None:
    db = RecordingDb()
    draft = build_circleback_ingest_event(
        {
            "id": "circleback-meeting-1",
            "title": "Customer discovery",
            "url": "https://meetings.example/circleback-meeting-1",
            "started_at": "2030-01-01T18:00:00Z",
            "ended_at": "2030-01-01T18:30:00Z",
            "participants": [
                {"name": "Sapna Gupta", "email": "Sapna@Neura.ai", "role": "host"},
                {"name": "Sapna Gupta", "email": "sapna@abhirupghosh.com", "role": "host"},
                {"name": "Abhirup", "email": "abhirup@abhirupghosh.com", "role": "attendee"},
            ],
            "transcript": "SECRET transcript should not persist",
            "summary": "SECRET summary should not persist",
            "action_items": [{"title": "SECRET action should not persist"}],
            "decisions": [{"title": "SECRET decision should not persist"}],
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    meeting = next(args for args in entities if args[2] == "meeting")
    properties = json.loads(meeting[6])
    visibility_scope = json.loads(meeting[11])
    assert [args[2] for args in entities].count("meeting") == 1
    assert [args[2] for args in entities].count("person") == 2
    assert meeting[8] == "circleback"
    assert meeting[9] == "circleback-meeting-1"
    assert meeting[10] == "https://meetings.example/circleback-meeting-1"
    assert properties["subtype"] == "circleback_meeting"
    assert properties["title"] == "Customer discovery"
    assert properties["starts_at"] == "2030-01-01T18:00:00Z"
    assert properties["ends_at"] == "2030-01-01T18:30:00Z"
    assert properties["duration_minutes"] == 30
    assert properties["content"] == {
        "has_transcript": True,
        "transcript_length": len("SECRET transcript should not persist"),
        "has_summary": True,
        "summary_length": len("SECRET summary should not persist"),
        "action_item_count": 1,
        "decision_count": 1,
    }
    assert [attendee["email"] for attendee in properties["attendees"]] == [
        "sapna@abhirupghosh.com",
        "abhirup@abhirupghosh.com",
    ]
    assert properties["source"] == {"circleback_meeting_id": "circleback-meeting-1"}
    assert properties["source_links"][0]["label"] == "Meeting record"
    assert visibility_scope == {
        "scope": "calendar_participants",
        "participant_user_ids": [],
        "attendee_emails": ["sapna@abhirupghosh.com", "abhirup@abhirupghosh.com"],
        "source": "circleback",
        "restricted": True,
    }
    assert {args[4] for args in edges} == {"CIRCLEBACK_PARTICIPANT"}
    assert len(edges) == 2
    assert all(args[7].startswith("circleback-participant-edge:") for args in edges)
    serialized = json.dumps([json.loads(args[6]) for args in entities])
    assert "SECRET transcript should not persist" not in serialized
    assert "SECRET summary should not persist" not in serialized
    assert "SECRET action should not persist" not in serialized
    assert "SECRET decision should not persist" not in serialized
    assert "action_items" not in properties
    assert "decisions" not in properties
    assert "minutes" not in properties


@pytest.mark.asyncio
async def test_phase_1_materializer_marks_deleted_circleback_meeting_inactive() -> None:
    db = RecordingDb()
    draft = build_circleback_ingest_event(
        {
            "id": "circleback-meeting-deleted",
            "title": "Removed meeting",
            "status": "deleted",
            "deleted_at": "2030-01-02T00:00:00Z",
            "participants": [{"name": "Sapna Gupta", "email": "sapna@abhirupghosh.com"}],
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    meeting = next(args for args in _entity_args(db) if args[2] == "meeting")
    properties = json.loads(meeting[6])
    assert properties["active"] is False
    assert properties["lifecycle"] == {"active": False, "status": "deleted"}


@pytest.mark.asyncio
async def test_phase_1_materializer_sanitizes_circleback_visibility_scope() -> None:
    db = RecordingDb()
    draft = IngestEventDraft(
        source="circleback",
        source_event_id="circleback-meeting-visibility",
        source_ref="https://meetings.example/circleback-meeting-visibility",
        event_type="meeting",
        payload={
            "normalized_event": {
                "payload": {
                    "meeting_id": "circleback-meeting-visibility",
                    "title": "Scoped meeting",
                    "visibility_scope": {
                        "scope": "calendar_participants",
                        "attendee_emails": ["Sapna@Neura.ai"],
                        "restricted": True,
                        "token": "SECRET visibility token should not persist",
                    },
                    "participants": [{"email": "sapna@abhirupghosh.com"}],
                }
            }
        },
        provenance={"adapter": "circleback"},
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    meeting = next(args for args in _entity_args(db) if args[2] == "meeting")
    visibility_scope = json.loads(meeting[11])
    assert visibility_scope == {
        "scope": "calendar_participants",
        "attendee_emails": ["sapna@abhirupghosh.com"],
        "restricted": True,
    }
    assert "SECRET visibility token should not persist" not in json.dumps(
        [json.loads(args[9]) for args in _edge_args(db)]
    )


@pytest.mark.asyncio
async def test_phase_1_materializer_normalizes_outlook_windows_timezone() -> None:
    db = RecordingDb()
    draft = build_outlook_calendar_ingest_event(
        {
            "subscriptionId": "sub-1",
            "changeType": "created",
            "resource": "users/sapna-g/events/event-1",
            "resourceData": {
                "id": "event-1",
                "@odata.type": "#Microsoft.Graph.Event",
                "subject": "Eastern review",
                "start": {
                    "dateTime": "2030-06-01T10:00:00.0000000",
                    "timeZone": "Eastern Standard Time",
                },
                "end": {
                    "dateTime": "2030-06-01T10:45:00.0000000",
                    "timeZone": "Eastern Standard Time",
                },
            },
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    meeting = next(args for args in _entity_args(db) if args[2] == "meeting")
    properties = json.loads(meeting[6])
    assert properties["starts_at"] == "2030-06-01T14:00:00Z"
    assert properties["ends_at"] == "2030-06-01T14:45:00Z"
    assert properties["duration_minutes"] == 45


@pytest.mark.asyncio
async def test_phase_1_materializer_preserves_negative_utc_offset() -> None:
    db = RecordingDb()
    draft = build_outlook_calendar_ingest_event(
        {
            "subscriptionId": "sub-1",
            "changeType": "created",
            "resource": "users/sapna-g/events/event-1",
            "resourceData": {
                "id": "event-1",
                "@odata.type": "#Microsoft.Graph.Event",
                "subject": "Explicit offset review",
                "start": {
                    "dateTime": "2030-06-01T10:00:00-05:00",
                    "timeZone": "Eastern Standard Time",
                },
                "end": {
                    "dateTime": "2030-06-01T10:45:00-05:00",
                    "timeZone": "Eastern Standard Time",
                },
            },
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    meeting = next(args for args in _entity_args(db) if args[2] == "meeting")
    properties = json.loads(meeting[6])
    assert properties["starts_at"] == "2030-06-01T10:00:00-05:00"
    assert properties["ends_at"] == "2030-06-01T10:45:00-05:00"
    assert properties["duration_minutes"] == 45


@pytest.mark.parametrize(
    ("timezone", "expected_start"),
    [
        ("AUS Eastern Standard Time", "2030-06-01T00:00:00Z"),
        ("Singapore Standard Time", "2030-06-01T02:00:00Z"),
        ("Romance Standard Time", "2030-06-01T08:00:00Z"),
        ("Tokyo Standard Time", "2030-06-01T01:00:00Z"),
    ],
)
@pytest.mark.asyncio
async def test_phase_1_materializer_normalizes_common_outlook_timezones(
    timezone: str, expected_start: str
) -> None:
    db = RecordingDb()
    draft = build_outlook_calendar_ingest_event(
        {
            "subscriptionId": "sub-1",
            "changeType": "created",
            "resource": "users/sapna-g/events/event-1",
            "resourceData": {
                "id": "event-1",
                "@odata.type": "#Microsoft.Graph.Event",
                "subject": f"{timezone} review",
                "start": {
                    "dateTime": "2030-06-01T10:00:00.0000000",
                    "timeZone": timezone,
                },
                "end": {
                    "dateTime": "2030-06-01T10:45:00.0000000",
                    "timeZone": timezone,
                },
            },
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    meeting = next(args for args in _entity_args(db) if args[2] == "meeting")
    properties = json.loads(meeting[6])
    assert properties["starts_at"] == expected_start
    assert properties["duration_minutes"] == 45


@pytest.mark.asyncio
async def test_phase_1_materializer_uses_earlier_offset_for_ambiguous_dst_time() -> None:
    db = RecordingDb()
    draft = build_outlook_calendar_ingest_event(
        {
            "subscriptionId": "sub-1",
            "changeType": "created",
            "resource": "users/sapna-g/events/event-1",
            "resourceData": {
                "id": "event-1",
                "@odata.type": "#Microsoft.Graph.Event",
                "subject": "DST fold review",
                "start": {
                    "dateTime": "2024-11-03T01:30:00",
                    "timeZone": "Eastern Standard Time",
                },
                "end": {
                    "dateTime": "2024-11-03T02:15:00",
                    "timeZone": "Eastern Standard Time",
                },
            },
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    meeting = next(args for args in _entity_args(db) if args[2] == "meeting")
    properties = json.loads(meeting[6])
    assert properties["starts_at"] == "2024-11-03T05:30:00Z"


def test_phase_1_windows_timezone_aliases_are_valid_zoneinfo_names() -> None:
    for zone_name in _WINDOWS_TIMEZONE_ALIASES.values():
        ZoneInfo(zone_name)


@pytest.mark.asyncio
async def test_phase_1_materializer_marks_unknown_outlook_timezone_explicitly() -> None:
    db = RecordingDb()
    draft = build_outlook_calendar_ingest_event(
        {
            "subscriptionId": "sub-1",
            "changeType": "created",
            "resource": "users/sapna-g/events/event-1",
            "resourceData": {
                "id": "event-1",
                "@odata.type": "#Microsoft.Graph.Event",
                "subject": "Unknown zone review",
                "start": {
                    "dateTime": "2030-06-01T10:00:00.0000000",
                    "timeZone": "Contoso Standard Time",
                },
                "end": {
                    "dateTime": "2030-06-01T10:45:00.0000000",
                    "timeZone": "Contoso Standard Time",
                },
            },
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    meeting = next(args for args in _entity_args(db) if args[2] == "meeting")
    properties = json.loads(meeting[6])
    assert properties["starts_at"] == "2030-06-01T10:00:00.0000000+00:00"
    assert properties["ends_at"] == "2030-06-01T10:45:00.0000000+00:00"
    assert properties["duration_minutes"] == 45


@pytest.mark.asyncio
async def test_phase_3_materializer_creates_notion_meeting_metadata_without_raw_notes() -> None:
    db = RecordingDb()
    minutes = "Decision: keep write-back gated.\nTODO: Sapna to ship resolver."
    draft = IngestEventDraft(
        source="notion",
        source_event_id="notion-page-1",
        source_ref="https://notion.so/platform/notion-page-1",
        event_type="page_updated",
        payload={
            "normalized_event": {
                "payload": {
                    "page_id": "notion-page-1",
                    "title": "Identity resolver design review",
                    "minutes": minutes,
                    "action_items": [{"title": "SECRET action should not persist"}],
                    "decisions": [{"title": "SECRET decision should not persist"}],
                    "attendees": [
                        {"name": "Sapna Gupta", "email": "sapna@abhirupghosh.com"},
                        {"name": "Priya Shah", "email": "priya@acme.example"},
                    ],
                }
            }
        },
        provenance={"adapter": "notion"},
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    serialized_rows = json.dumps({"entities": entities, "edges": edges})
    meeting = next(args for args in entities if args[2] == "meeting")
    properties = json.loads(meeting[6])
    visibility_scope = json.loads(meeting[11])
    assert meeting[8] == "notion"
    assert meeting[9] == "notion-page-1"
    assert meeting[10] == "https://notion.so/platform/notion-page-1"
    assert properties["subtype"] == "notion_meeting_notes"
    assert properties["content"] == {
        "has_notes": True,
        "notes_length": len(minutes),
        "action_item_count": 1,
        "decision_count": 1,
    }
    assert "minutes" not in properties
    assert "action_items" not in properties
    assert "decisions" not in properties
    assert "SECRET action should not persist" not in serialized_rows
    assert "SECRET decision should not persist" not in serialized_rows
    assert "Decision: keep write-back gated" not in serialized_rows
    assert "TODO: Sapna to ship resolver." not in serialized_rows
    assert [attendee["email"] for attendee in properties["attendees"]] == [
        "sapna@abhirupghosh.com",
        "priya@acme.example",
    ]
    assert properties["source"] == {"notion_page_id": "notion-page-1"}
    assert properties["source_links"][0]["source_system"] == "notion"
    assert visibility_scope == {
        "scope": "calendar_participants",
        "participant_user_ids": [],
        "attendee_emails": ["sapna@abhirupghosh.com", "priya@acme.example"],
        "source": "notion",
        "restricted": True,
    }
    assert [args[2] for args in entities].count("person") == 2
    assert {args[4] for args in edges} == {"ATTENDED"}


@pytest.mark.asyncio
async def test_phase_3_materializer_preserves_sanitized_meeting_content_metadata() -> None:
    db = RecordingDb()
    draft = IngestEventDraft(
        source="notion",
        source_event_id="notion-page-2",
        source_ref="https://notion.so/platform/notion-page-2",
        event_type="page_updated",
        payload={
            "normalized_event": {
                "payload": {
                    "page_id": "notion-page-2",
                    "title": "Sanitized meeting metadata",
                    "kind": "meeting_notes",
                    "content": {
                        "has_notes": True,
                        "notes_length": 87.8,
                        "action_item_count": 2,
                        "decision_count": 1,
                        "raw_notes": "SECRET sanitized payload extra should not persist",
                    },
                    "url": "https://notion.so/platform/notion-page-2",
                }
            }
        },
        provenance={"adapter": "notion"},
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    serialized_rows = json.dumps({"entities": entities, "edges": _edge_args(db)})
    meeting = next(args for args in entities if args[2] == "meeting")
    properties = json.loads(meeting[6])
    assert properties["content"] == {
        "has_notes": True,
        "notes_length": 87,
        "action_item_count": 2,
        "decision_count": 1,
    }
    assert "raw_notes" not in properties["content"]
    assert "SECRET sanitized payload extra should not persist" not in serialized_rows


@pytest.mark.asyncio
async def test_phase_3_materializer_keeps_notion_action_tracker_as_page_artifact() -> None:
    db = RecordingDb()
    draft = IngestEventDraft(
        source="notion",
        source_event_id="notion-page-2",
        source_ref="https://notion.so/platform/notion-page-2",
        event_type="page_updated",
        payload={
            "normalized_event": {
                "payload": {
                    "page_id": "notion-page-2",
                    "title": "Launch action tracker",
                    "attendees": [{"name": "Sapna Gupta", "email": "sapna@abhirupghosh.com"}],
                    "action_items": [{"title": "Confirm release checklist"}],
                }
            }
        },
        provenance={"adapter": "notion"},
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    assert _edge_args(db) == []
    assert [args[2] for args in entities] == ["artifact"]
    assert json.loads(entities[0][6])["subtype"] == "notion_page"


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_notion_page_artifact_for_accessible_page() -> None:
    db = RecordingDb()
    draft = build_notion_ingest_event(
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
            "parent": {"type": "database_id", "database_id": "database-1"},
        },
        blocks=[
            {
                "type": "paragraph",
                "paragraph": {"rich_text": [{"plain_text": "All shared page text."}]},
            }
        ],
    )
    raw_payload = draft.payload["normalized_event"]["payload"]
    assert raw_payload["text"] == "All shared page text."
    assert raw_payload["blocks"][0]["type"] == "paragraph"

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    artifact = next(args for args in entities if args[2] == "artifact")
    properties = json.loads(artifact[6])
    visibility_scope = json.loads(artifact[11])
    assert artifact[8] == "notion"
    assert artifact[9] == "notion:ws-1:page-1"
    assert properties["subtype"] == "notion_page"
    assert properties["page_id"] == "page-1"
    assert properties["active"] is True
    assert properties["lifecycle"] == {"active": True, "status": "active"}
    assert properties["content"] == {
        "has_text": True,
        "text_length": len("All shared page text."),
        "block_count": 1,
        "block_types": ["paragraph"],
    }
    assert properties["parent"] == {"type": "database_id", "database_id": "database-1"}
    assert "text" not in properties
    assert "blocks" not in properties
    assert visibility_scope["scope"] == "notion_integration_access"


@pytest.mark.asyncio
async def test_phase_1_materializer_marks_archived_notion_page_inactive_without_body() -> None:
    db = RecordingDb()
    draft = build_notion_ingest_event(
        {
            "id": "page-archived",
            "url": "https://notion.so/page-archived",
            "workspace_id": "ws-1",
            "archived": True,
            "properties": {
                "Name": {
                    "type": "title",
                    "title": [{"plain_text": "Archived research"}],
                }
            },
        },
        blocks=[
            {
                "type": "paragraph",
                "paragraph": {"rich_text": [{"plain_text": "Archived body"}]},
            }
        ],
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    artifact = next(args for args in _entity_args(db) if args[2] == "artifact")
    properties = json.loads(artifact[6])
    assert properties["active"] is False
    assert properties["lifecycle"] == {"active": False, "status": "archived"}
    assert properties["content"]["has_text"] is True
    assert properties["content"]["text_length"] == len("Archived body")
    assert "text" not in properties
    assert "blocks" not in properties


@pytest.mark.asyncio
async def test_phase_1_materializer_marks_trashed_notion_page_inactive_without_body() -> None:
    db = RecordingDb()
    draft = build_notion_ingest_event(
        {
            "id": "page-trashed",
            "url": "https://notion.so/page-trashed",
            "workspace_id": "ws-1",
            "in_trash": True,
            "properties": {
                "Name": {
                    "type": "title",
                    "title": [{"plain_text": "Trashed research"}],
                }
            },
        },
        blocks=[
            {
                "type": "paragraph",
                "paragraph": {"rich_text": [{"plain_text": "Trashed body"}]},
            }
        ],
    )
    assert draft.payload["normalized_event"]["payload"]["in_trash"] is True

    await SourceEventMaterializer(db).materialize(_record(draft))

    artifact = next(args for args in _entity_args(db) if args[2] == "artifact")
    properties = json.loads(artifact[6])
    assert properties["active"] is False
    assert properties["lifecycle"] == {"active": False, "status": "trashed"}
    assert properties["content"]["has_text"] is True
    assert properties["content"]["text_length"] == len("Trashed body")
    assert "text" not in properties
    assert "blocks" not in properties


@pytest.mark.asyncio
async def test_phase_3_materializer_creates_slack_canvas_meeting_with_channel_scope() -> None:
    db = RecordingDb()
    note_text = "TODO: Priya to confirm procurement owner."
    draft = IngestEventDraft(
        source="slack",
        source_event_id="canvas-1",
        source_ref="https://neuraworkspace.slack.com/docs/T0/F0/canvas-1",
        event_type="canvas_updated",
        payload={
            "normalized_event": {
                "payload": {
                    "canvas_id": "canvas-1",
                    "title": "Customer kickoff notes",
                    "text": note_text,
                    "action_items": [{"title": "SECRET Slack action should not persist"}],
                    "decisions": [{"title": "SECRET Slack decision should not persist"}],
                    "channel": "C123",
                    "attendees": [
                        {"name": "Priya Shah", "slack_user_id": "U123"},
                        "sapna@abhirupghosh.com",
                    ],
                }
            }
        },
        provenance={"adapter": "slack", "channel": "C123"},
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    serialized_rows = json.dumps({"entities": entities, "edges": edges})
    meeting = next(args for args in entities if args[2] == "meeting")
    properties = json.loads(meeting[6])
    visibility_scope = json.loads(meeting[11])
    assert meeting[8] == "slack"
    assert meeting[9] == "canvas-1"
    assert properties["subtype"] == "slack_canvas_meeting_notes"
    assert properties["content"] == {
        "has_notes": True,
        "notes_length": len(note_text),
        "action_item_count": 1,
        "decision_count": 1,
    }
    assert "minutes" not in properties
    assert "action_items" not in properties
    assert "decisions" not in properties
    assert "TODO: Priya to confirm procurement owner." not in serialized_rows
    assert "SECRET Slack action should not persist" not in serialized_rows
    assert "SECRET Slack decision should not persist" not in serialized_rows
    assert properties["source"] == {"slack_canvas_id": "canvas-1"}
    assert properties["source_links"][0]["label"] == "Slack canvas"
    assert visibility_scope == {"scope": "slack_channel", "channel": "C123"}
    assert [args[2] for args in entities].count("person") == 2
    assert {args[4] for args in edges} == {"ATTENDED"}


@pytest.mark.asyncio
async def test_phase_3_materializer_preserves_sanitized_slack_meeting_content_metadata() -> None:
    db = RecordingDb()
    draft = IngestEventDraft(
        source="slack",
        source_event_id="canvas-2",
        source_ref="https://neuraworkspace.slack.com/docs/T0/F0/canvas-2",
        event_type="canvas_updated",
        payload={
            "normalized_event": {
                "payload": {
                    "canvas_id": "canvas-2",
                    "title": "Sanitized Slack meeting metadata",
                    "kind": "meeting_notes",
                    "content": {
                        "has_notes": True,
                        "notes_length": 52,
                        "action_item_count": 1.9,
                        "decision_count": 0,
                        "raw_notes": "SECRET Slack sanitized payload extra should not persist",
                    },
                    "channel": "C123",
                }
            }
        },
        provenance={"adapter": "slack", "channel": "C123"},
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    serialized_rows = json.dumps({"entities": entities, "edges": _edge_args(db)})
    meeting = next(args for args in entities if args[2] == "meeting")
    properties = json.loads(meeting[6])
    visibility_scope = json.loads(meeting[11])
    assert meeting[8] == "slack"
    assert meeting[9] == "canvas-2"
    assert properties["content"] == {
        "has_notes": True,
        "notes_length": 52,
        "action_item_count": 1,
        "decision_count": 0,
    }
    assert "raw_notes" not in properties["content"]
    assert "SECRET Slack sanitized payload extra should not persist" not in serialized_rows
    assert visibility_scope == {"scope": "slack_channel", "channel": "C123"}


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_slack_message_artifact_and_chat_container() -> None:
    db = RecordingDb()
    draft = build_slack_ingest_event(
        {
            "type": "message",
            "text": "Can Neura remember this?",
            "channel": "G001",
            "channel_type": "mpim",
            "user": "U123",
            "team": "T001",
            "ts": "1710000000.000001",
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    subtypes = {json.loads(args[6])["subtype"] for args in entities}
    message = next(args for args in entities if json.loads(args[6])["subtype"] == "slack_message")
    message_properties = json.loads(message[6])
    visibility_scope = json.loads(message[11])
    assert subtypes == {"slack_message", "slack_group_chat"}
    assert message[4] == "Slack message 1710000000.000001"
    assert message_properties["content"] == {
        "has_text": True,
        "text_length": len("Can Neura remember this?"),
    }
    assert "text" not in message_properties
    assert "raw_text" not in message_properties
    assert "Can Neura remember this?" not in json.dumps(entities)
    assert message_properties["channel_type"] == "mpim"
    assert visibility_scope["scope"] == "slack_group_chat"
    assert {args[4] for args in edges} == {"SLACK_MESSAGE_IN"}


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_mailbox_artifact_with_visibility_edges() -> None:
    db = RecordingDb()
    draft = build_outlook_mailbox_ingest_event(
        {
            "subscriptionId": "sub-1",
            "changeType": "created",
            "resource": "users/mailbox-user-1/messages/message-1",
            "mailboxAddress": "sapna@abhirupghosh.com",
            "resourceData": {
                "id": "message-1",
                "@odata.type": "#Microsoft.Graph.Message",
                "subject": "Phase 1 ingest",
                "from": {"emailAddress": {"address": "abhirup@abhirupghosh.com"}},
                "toRecipients": [{"emailAddress": {"address": "sapna@abhirupghosh.com"}}],
            },
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    assert [args[2] for args in entities].count("artifact") == 1
    assert [args[2] for args in entities].count("person") == 2
    artifact = next(args for args in entities if args[2] == "artifact")
    assert json.loads(artifact[6])["subtype"] == "email"
    assert json.loads(artifact[11])["scope"] == "outlook_mailbox"
    assert {args[4] for args in edges} == {"EMAIL_PARTICIPANT"}
    assert len(edges) == 2


@pytest.mark.asyncio
async def test_phase_1_materializer_binds_tenant_context_for_postgres(monkeypatch) -> None:
    db = RecordingPostgresDb()
    conn = RecordingPostgresConn()
    scoped_tenant_ids: list[str] = []

    @asynccontextmanager
    async def fake_with_tenant(pool: RecordingPostgresDb, tenant_id: str):
        assert pool is db
        scoped_tenant_ids.append(tenant_id)
        yield conn

    monkeypatch.setattr("neura.ingest.materializer.with_tenant", fake_with_tenant)
    draft = build_outlook_calendar_ingest_event(
        {
            "subscriptionId": "sub-1",
            "changeType": "created",
            "resource": "users/user-1/events/event-1",
            "resourceData": {"id": "event-1"},
        },
        tenant_id="tenant-rls",
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    assert scoped_tenant_ids == ["tenant-rls"]
    assert conn.calls
    assert db.calls == []


@pytest.mark.asyncio
async def test_webhook_materialization_skips_duplicate_enqueue_result() -> None:
    db = RecordingDb()
    draft = build_teams_ingest_event(
        {
            "subscriptionId": "sub-1",
            "changeType": "created",
            "resource": "chats('chat-1')/messages('message-1')",
            "resourceData": {"id": "message-1"},
        }
    )

    await _safe_enqueue_ingest_event(DuplicateIngestRepository(db), draft)

    assert db.calls == []


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_figma_touchpoint_artifact() -> None:
    db = RecordingDb()
    draft = build_figma_ingest_event(
        {
            "key": "figma-file-1",
            "name": "Org brain board",
            "lastModified": "2026-05-10T12:00:00Z",
            "actor": {"email": "designer@abhirupghosh.com", "handle": "Designer"},
        },
        kind="update",
        team_id="team-1",
        file_key="figma-file-1",
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    assert [args[2] for args in entities].count("artifact") == 1
    assert [args[2] for args in entities].count("person") == 1
    assert json.loads(entities[0][6])["subtype"] == "figma_update"
    assert edges[0][4] == "FIGMA_TOUCHPOINT"


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_railway_deployment_artifact() -> None:
    db = RecordingDb()
    draft = build_railway_ingest_event(
        {
            "deploymentId": "deploy-1",
            "projectId": "project-1",
            "environmentId": "env-1",
            "serviceId": "service-1",
            "service": {"name": "neura-api"},
            "status": "SUCCESS",
            "updatedAt": "2026-05-10T12:00:00Z",
            "creator": {"email": "engineer@abhirupghosh.com", "name": "Engineer"},
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    assert [args[2] for args in entities].count("artifact") == 1
    assert [args[2] for args in entities].count("person") == 1
    assert json.loads(entities[0][6])["subtype"] == "railway_deployment"
    person = next(args for args in entities if args[2] == "person")
    person_properties = json.loads(person[6])
    assert person_properties["source_mix"] == ["railway"]
    assert person_properties["source_system"] == "railway"
    assert edges[0][4] == "RAILWAY_DEPLOYED"


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_linear_issue_artifact_and_scope_edges() -> None:
    db = RecordingDb()
    draft = build_linear_ingest_event(
        {
            "type": "Issue",
            "action": "create",
            "organizationId": "org-1",
            "webhookId": "webhook-1",
            "data": {
                "id": "issue-1",
                "identifier": "ENG-42",
                "title": "Add source parity",
                "description": "Materialize Linear issue signals into Neura knowledge.",
                "priority": 2,
                "state": {"id": "state-1", "name": "Todo", "type": "unstarted"},
                "team": {"id": "team-1", "key": "ENG"},
                "project": {"id": "project-1", "name": "Neura"},
                "assignee": {
                    "id": "linear-user-1",
                    "name": "Sapna Gupta",
                    "email": "sapna@abhirupghosh.com",
                },
                "labels": [{"id": "label-1", "name": "Source Ingestion", "color": "#0052cc"}],
                "url": "https://linear.app/platform/issue/ENG-42/add-source-parity",
                "createdAt": "2026-06-15T06:00:00Z",
                "updatedAt": "2026-06-15T06:05:00Z",
            },
        },
        tenant_id="tenant-linear",
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    artifacts_by_subtype = {
        json.loads(args[6])["subtype"]: args for args in entities if args[2] == "artifact"
    }
    artifact = artifacts_by_subtype["linear_issue"]
    person = next(args for args in entities if args[2] == "person")
    properties = json.loads(artifact[6])
    visibility_scope = json.loads(artifact[11])
    assert artifact[1] == "tenant-linear"
    assert artifact[3] == "linear-issue-issue-1"
    assert artifact[9] == "linear-issue:issue-1"
    assert artifact[10] == "https://linear.app/platform/issue/ENG-42/add-source-parity"
    assert properties["subtype"] == "linear_issue"
    assert properties["issue"]["identifier"] == "ENG-42"
    assert "title" not in properties["issue"]
    assert "description" not in properties["issue"]
    assert "assignee" not in properties["issue"]
    assert properties["issue"]["state"] == {
        "id": "state-1",
        "name": "Todo",
        "type": "unstarted",
    }
    assert properties["issue"]["labels"] == [
        {"id": "label-1", "name": "Source Ingestion", "color": "#0052cc"}
    ]
    assert visibility_scope == {
        "scope": "workspace",
        "source": "linear",
        "organization_id": "org-1",
        "team_id": "team-1",
        "project_id": "project-1",
    }
    assert person[9] == "sapna@abhirupghosh.com"
    assert set(artifacts_by_subtype) == {
        "linear_issue",
        "linear_project",
        "linear_team",
    }
    edges_by_type = {args[4]: args for args in edges}
    assert set(edges_by_type) == {
        "LINEAR_ASSIGNED",
        "LINEAR_ISSUE_IN_PROJECT",
        "LINEAR_ISSUE_IN_TEAM",
    }
    assert edges_by_type["LINEAR_ASSIGNED"][2:4] == (person[0], artifact[0])
    assert edges_by_type["LINEAR_ISSUE_IN_PROJECT"][2:4] == (
        artifact[0],
        artifacts_by_subtype["linear_project"][0],
    )
    assert edges_by_type["LINEAR_ISSUE_IN_TEAM"][2:4] == (
        artifact[0],
        artifacts_by_subtype["linear_team"][0],
    )


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_linear_project_metadata_and_team_edge() -> None:
    db = RecordingDb()
    draft = build_linear_ingest_event(
        {
            "type": "Project",
            "action": "update",
            "organizationId": "org-1",
            "webhookId": "project-webhook-1",
            "data": {
                "id": "project-1",
                "name": "Neura Intelligence",
                "description": "Project description should not be materialized.",
                "status": {"id": "status-1", "name": "Active", "type": "started"},
                "state": {"id": "state-1", "name": "On Track", "type": "active"},
                "team": {"id": "team-1", "key": "ENG"},
                "lead": {"id": "linear-user-1", "name": "Sapna Gupta"},
                "url": "https://linear.app/platform/project/neura-intelligence",
                "createdAt": "2026-06-15T06:00:00Z",
                "updatedAt": "2026-06-15T06:05:00Z",
                "startDate": "2026-06-01",
                "targetDate": "2026-06-30",
            },
        },
        tenant_id="tenant-linear",
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    artifacts_by_subtype = {
        json.loads(args[6])["subtype"]: args for args in entities if args[2] == "artifact"
    }
    project = artifacts_by_subtype["linear_project"]
    team = artifacts_by_subtype["linear_team"]
    properties = json.loads(project[6])
    visibility_scope = json.loads(project[11])
    assert project[1] == "tenant-linear"
    assert project[3] == "linear-project-project-1"
    assert project[9] == "project-1"
    assert project[10] == "https://linear.app/platform/project/neura-intelligence"
    assert properties["project"]["name"] == "Neura Intelligence"
    assert properties["project"]["status"] == {
        "id": "status-1",
        "name": "Active",
        "type": "started",
    }
    assert properties["project"]["team_id"] == "team-1"
    assert properties["project"]["lead_id"] == "linear-user-1"
    assert properties["active"] is True
    assert visibility_scope == {
        "scope": "workspace",
        "source": "linear",
        "organization_id": "org-1",
        "team_id": "team-1",
        "project_id": "project-1",
    }
    assert len(edges) == 1
    assert edges[0][2:5] == (project[0], team[0], "LINEAR_PROJECT_IN_TEAM")
    assert edges[0][7].startswith("linear-metadata-edge:")
    serialized = json.dumps([args[6] for args in entities] + [args[9] for args in edges])
    assert "Project description should not be materialized" not in serialized
    assert "description" not in serialized


@pytest.mark.asyncio
async def test_phase_1_linear_issue_project_container_does_not_overwrite_project_metadata() -> None:
    db = RecordingDb()
    project = build_linear_ingest_event(
        {
            "type": "Project",
            "action": "update",
            "organizationId": "org-1",
            "webhookId": "project-webhook-1",
            "data": {
                "id": "project-1",
                "name": "Neura Intelligence",
                "status": {"id": "status-1", "name": "Active", "type": "started"},
                "team": {"id": "team-1", "key": "ENG"},
                "url": "https://linear.app/platform/project/neura-intelligence",
            },
        },
        tenant_id="tenant-linear",
    )
    issue = build_linear_ingest_event(
        {
            "type": "Issue",
            "action": "update",
            "organizationId": "org-1",
            "webhookId": "issue-webhook-1",
            "data": {
                "id": "issue-1",
                "identifier": "ENG-42",
                "state": {"id": "state-1", "name": "Todo", "type": "unstarted"},
                "team": {"id": "team-1", "key": "ENG"},
                "project": {"id": "project-1", "name": "Neura Intelligence"},
                "url": "https://linear.app/platform/issue/ENG-42/add-source-parity",
            },
        },
        tenant_id="tenant-linear",
    )

    await SourceEventMaterializer(db).materialize(_record(project))
    await SourceEventMaterializer(db).materialize(_record(issue))

    project_upserts = [
        (query, args)
        for query, args in db.calls
        if "INSERT INTO entities" in query and args[3] == "linear-project-project-1"
    ]
    assert len(project_upserts) == 2
    rich_query, rich_args = project_upserts[0]
    issue_container_query, issue_container_args = project_upserts[1]
    assert "DO UPDATE SET" in rich_query
    assert "DO NOTHING" in issue_container_query
    assert json.loads(rich_args[6])["project"]["status"] == {
        "id": "status-1",
        "name": "Active",
        "type": "started",
    }
    assert json.loads(issue_container_args[6]) == {"subtype": "linear_project"}


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_linear_cycle_and_label_metadata() -> None:
    db = RecordingDb()
    cycle = build_linear_ingest_event(
        {
            "type": "Cycle",
            "action": "update",
            "organizationId": "org-1",
            "webhookId": "cycle-webhook-1",
            "data": {
                "id": "cycle-1",
                "number": 42,
                "name": "Q2 Cycle",
                "description": "Cycle description should not be materialized.",
                "team": {"id": "team-1", "key": "ENG"},
                "url": "https://linear.app/platform/cycle/ENG-42",
                "startsAt": "2026-06-01T00:00:00Z",
                "endsAt": "2026-06-15T00:00:00Z",
            },
        },
        tenant_id="tenant-linear",
    )
    label = build_linear_ingest_event(
        {
            "type": "IssueLabel",
            "action": "remove",
            "organizationId": "org-1",
            "webhookId": "label-webhook-1",
            "data": {
                "id": "label-1",
                "name": "Source Ingestion",
                "description": "Label description should not be materialized.",
                "color": "#0052cc",
                "team": {"id": "team-1", "key": "ENG"},
                "archivedAt": "2026-06-15T06:20:00Z",
            },
        },
        tenant_id="tenant-linear",
    )

    await SourceEventMaterializer(db).materialize(_record(cycle))
    await SourceEventMaterializer(db).materialize(_record(label))

    entities = _entity_args(db)
    edges = _edge_args(db)
    artifacts_by_subtype = {
        json.loads(args[6])["subtype"]: args for args in entities if args[2] == "artifact"
    }
    cycle_artifact = artifacts_by_subtype["linear_cycle"]
    label_artifact = artifacts_by_subtype["linear_label"]
    cycle_properties = json.loads(cycle_artifact[6])
    label_properties = json.loads(label_artifact[6])
    assert cycle_artifact[9] == "linear-cycle:cycle-1"
    assert cycle_properties["cycle"]["number"] == 42
    assert cycle_properties["cycle"]["name"] == "Q2 Cycle"
    assert cycle_properties["cycle"]["team_key"] == "ENG"
    assert cycle_properties["active"] is True
    assert label_artifact[9] == "linear-label:label-1"
    assert label_properties["label"] == {
        "id": "label-1",
        "name": "Source Ingestion",
        "color": "#0052cc",
        "team_id": "team-1",
        "team_key": "ENG",
        "created_at": None,
        "updated_at": None,
        "archived_at": "2026-06-15T06:20:00Z",
    }
    assert label_properties["active"] is False
    assert label_properties["lifecycle"] == {
        "active": False,
        "status": "removed",
        "action": "remove",
    }
    assert {edge[4] for edge in edges} == {
        "LINEAR_CYCLE_IN_TEAM",
        "LINEAR_LABEL_IN_TEAM",
    }
    assert all(edge[7].startswith("linear-metadata-edge:") for edge in edges)
    serialized = json.dumps([args[6] for args in entities] + [args[9] for args in edges])
    assert "Cycle description should not be materialized" not in serialized
    assert "Label description should not be materialized" not in serialized
    assert "description" not in serialized


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_linear_comment_artifact_and_issue_thread() -> None:
    db = RecordingDb()
    draft = build_linear_ingest_event(
        {
            "type": "Comment",
            "action": "create",
            "organizationId": "org-1",
            "webhookId": "comment-webhook-1",
            "data": {
                "id": "comment-1",
                "body": "Comment body should not be materialized.",
                "description": "Description should not be materialized.",
                "url": "https://linear.app/platform/issue/ENG-42/comment/comment-1",
                "createdAt": "2026-06-15T06:10:00Z",
                "updatedAt": "2026-06-15T06:11:00Z",
                "user": {"id": "linear-user-1", "name": "Sapna Gupta"},
                "issue": {
                    "id": "issue-1",
                    "identifier": "ENG-42",
                    "url": "https://linear.app/platform/issue/ENG-42/add-source-parity",
                    "team": {"id": "team-1", "key": "ENG"},
                    "project": {"id": "project-1", "name": "Neura"},
                },
            },
        },
        tenant_id="tenant-linear",
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    artifacts_by_subtype = {
        json.loads(args[6])["subtype"]: args for args in entities if args[2] == "artifact"
    }
    comment = artifacts_by_subtype["linear_comment"]
    thread = artifacts_by_subtype["linear_issue_thread"]
    properties = json.loads(comment[6])
    visibility_scope = json.loads(comment[11])
    assert comment[1] == "tenant-linear"
    assert comment[3] == "linear-comment-comment-1"
    assert comment[9] == "linear-comment:comment-1"
    assert comment[10] == "https://linear.app/platform/issue/ENG-42/comment/comment-1"
    assert thread[9] == "linear-issue-thread:issue-1"
    assert properties["comment"] == {
        "id": "comment-1",
        "url": "https://linear.app/platform/issue/ENG-42/comment/comment-1",
        "author_id": "linear-user-1",
        "author_name": "Sapna Gupta",
        "created_at": "2026-06-15T06:10:00Z",
        "updated_at": "2026-06-15T06:11:00Z",
        "archived_at": None,
    }
    assert properties["issue"] == {
        "id": "issue-1",
        "identifier": "ENG-42",
        "source_key": "linear-issue:issue-1",
        "url": "https://linear.app/platform/issue/ENG-42/add-source-parity",
        "team_id": "team-1",
        "team_key": "ENG",
        "project_id": "project-1",
    }
    assert properties["active"] is True
    assert visibility_scope == {
        "scope": "workspace",
        "source": "linear",
        "organization_id": "org-1",
        "team_id": "team-1",
        "project_id": "project-1",
    }
    assert len(edges) == 1
    assert edges[0][2:5] == (comment[0], thread[0], "LINEAR_COMMENT_ON_ISSUE")
    assert edges[0][7].startswith("linear-comment-edge:")
    serialized = json.dumps([args[6] for args in entities] + [args[9] for args in edges])
    assert "Comment body should not be materialized" not in serialized
    assert "Description should not be materialized" not in serialized
    assert "body" not in serialized
    assert "description" not in serialized


@pytest.mark.asyncio
async def test_phase_1_materializer_uses_stable_linear_comment_edge_source_id() -> None:
    db = RecordingDb()
    payload = {
        "type": "Comment",
        "action": "update",
        "organizationId": "org-1",
        "data": {
            "id": "comment-1",
            "body": "Edited body should not change the materialized edge.",
            "issue": {"id": "issue-1", "identifier": "ENG-42"},
        },
    }
    first = build_linear_ingest_event(
        {**payload, "webhookId": "comment-webhook-1"},
        tenant_id="tenant-linear",
    )
    second = build_linear_ingest_event(
        {**payload, "webhookId": "comment-webhook-2"},
        tenant_id="tenant-linear",
    )

    await SourceEventMaterializer(db).materialize(_record(first))
    await SourceEventMaterializer(db).materialize(_record(second))

    edges = _edge_args(db)
    assert len(edges) == 2
    assert edges[0][0] == edges[1][0]
    assert edges[0][7] == edges[1][7]
    assert edges[0][7].startswith("linear-comment-edge:")


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_linear_comment_from_issue_id_only() -> None:
    db = RecordingDb()
    draft = build_linear_ingest_event(
        {
            "type": "Comment",
            "action": "create",
            "organizationId": "org-1",
            "webhookId": "comment-webhook-1",
            "data": {
                "id": "comment-1",
                "issueId": "issue-1",
                "body": "IssueId-only body should not be materialized.",
            },
        },
        tenant_id="tenant-linear",
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    comment = next(
        args
        for args in entities
        if args[2] == "artifact" and json.loads(args[6])["subtype"] == "linear_comment"
    )
    thread = next(
        args
        for args in entities
        if args[2] == "artifact" and json.loads(args[6])["subtype"] == "linear_issue_thread"
    )
    properties = json.loads(comment[6])
    visibility_scope = json.loads(comment[11])
    assert properties["issue"]["id"] == "issue-1"
    assert properties["issue"]["identifier"] is None
    assert thread[9] == "linear-issue-thread:issue-1"
    assert visibility_scope == {
        "scope": "workspace",
        "source": "linear",
        "organization_id": "org-1",
        "team_id": None,
        "project_id": None,
    }
    assert len(_edge_args(db)) == 1
    assert "IssueId-only body should not be materialized" not in json.dumps(
        [args[6] for args in entities]
    )


@pytest.mark.asyncio
async def test_phase_1_materializer_marks_deleted_linear_comment_inactive() -> None:
    db = RecordingDb()
    draft = build_linear_ingest_event(
        {
            "type": "Comment",
            "action": "remove",
            "organizationId": "org-1",
            "webhookId": "comment-webhook-1",
            "data": {
                "id": "comment-1",
                "body": "Deleted body should not be materialized.",
                "issue": {"id": "issue-1", "identifier": "ENG-42"},
            },
        },
        tenant_id="tenant-linear",
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    comment = next(
        args
        for args in _entity_args(db)
        if args[2] == "artifact" and json.loads(args[6])["subtype"] == "linear_comment"
    )
    properties = json.loads(comment[6])
    edge_properties = json.loads(_edge_args(db)[0][9])
    assert properties["active"] is False
    assert properties["lifecycle"] == {
        "active": False,
        "status": "removed",
        "action": "remove",
    }
    assert edge_properties["active"] is False
    assert edge_properties["lifecycle"]["status"] == "removed"
    assert "Deleted body should not be materialized" not in json.dumps(properties)


@pytest.mark.asyncio
async def test_phase_1_materializer_skips_non_issue_linear_events() -> None:
    db = RecordingDb()
    draft = build_linear_ingest_event(
        {
            "type": "Comment",
            "action": "create",
            "organizationId": "org-1",
            "webhookId": "comment-webhook-1",
            "data": {"id": "comment-1", "body": "Looks good"},
        }
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    assert _entity_args(db) == []
    assert _edge_args(db) == []


@pytest.mark.asyncio
async def test_phase_2a_materializer_creates_github_pr_artifact_and_decision_edges() -> None:
    db = RecordingDb()
    draft = build_github_ingest_event(
        {"x-github-event": "pull_request", "x-github-delivery": "delivery-1"},
        {
            "action": "opened",
            "repository": {
                "id": 1,
                "full_name": "abhirupghosh/neura",
                "name": "neura",
                "private": True,
                "visibility": "private",
                "html_url": "https://github.com/abhirupghosh/neura",
                "owner": {"login": "abhirupghosh"},
            },
            "sender": {"login": "codex"},
            "metadata": {
                "decision": "Decision: SECRET customer launch plan should not persist",
                "decision_refs": [
                    "Decision: DEC-121.",
                    "Decision: decisions/source-boundary.",
                    "Decision: https://docs.example.com/decisions/source-boundary.",
                ],
            },
            "pull_request": {
                "id": 1001,
                "number": 42,
                "title": "Ship PR Companion ADR-004",
                "body": "Decision: keep PR Companion DB-backed.\nSee decisions/pr-companion-wedge.",
                "state": "open",
                "draft": False,
                "merged": False,
                "html_url": "https://github.com/abhirupghosh/neura/pull/42",
                "url": "https://api.github.com/repos/abhirupghosh/neura/pulls/42",
                "diff_url": "https://github.com/abhirupghosh/neura/pull/42.diff",
                "patch_url": "https://github.com/abhirupghosh/neura/pull/42.patch",
                "created_at": "2026-05-10T20:00:00Z",
                "updated_at": "2026-05-10T20:01:00Z",
                "user": {"login": "codex", "id": 99, "type": "Bot"},
                "base": {
                    "ref": "main",
                    "sha": "base-sha",
                    "repo": {"full_name": "abhirupghosh/neura"},
                },
                "head": {"ref": "feat/pr-companion", "sha": "head-sha"},
                "labels": [{"name": "decision:DEC-120", "color": "0052cc"}],
                "commits": 3,
            },
        },
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    artifact = next(args for args in entities if args[2] == "artifact")
    decisions = [args for args in entities if args[2] == "decision"]
    properties = json.loads(artifact[6])
    assert artifact[8] == "github"
    assert artifact[9] == "github-pr:abhirupghosh/neura#42"
    assert properties["subtype"] == "github_pr"
    assert properties["pr"]["number"] == 42
    assert properties["pr"]["content"] == {
        "has_description": True,
        "description_length": len(
            "Decision: keep PR Companion DB-backed.\nSee decisions/pr-companion-wedge."
        ),
    }
    assert "body" not in properties["pr"]
    serialized_rows = json.dumps({"entities": entities, "edges": edges})
    for body_fragment in (
        "Decision: keep PR Companion DB-backed",
        "keep PR Companion DB-backed",
        "decisions/pr-companion-wedge",
        "SECRET customer launch plan should not persist",
    ):
        assert body_fragment not in serialized_rows
    assert properties["repository"]["full_name"] == "abhirupghosh/neura"
    assert properties["decision_reference_state"]["status"] == "explicit_refs_found"
    assert properties["decision_reference_state"]["sources_scanned"] == [
        "title",
        "labels",
        "metadata",
    ]
    decision_properties = [json.loads(decision[6]) for decision in decisions]
    assert len(decision_properties) == 6
    references = {item["reference"] for item in decision_properties}
    statement_references = {
        reference for reference in references if reference.startswith("statement:")
    }
    assert references - statement_references == {
        "ADR-004",
        "DEC-120",
        "DEC-121",
        "decisions/source-boundary",
        "https://docs.example.com/decisions/source-boundary",
    }
    assert len(statement_references) == 1
    assert {item["source_field"] for item in decision_properties} == {
        "title",
        "labels",
        "metadata.metadata.decision",
        "metadata.metadata.decision_refs",
    }
    assert all("source_text" not in item for item in decision_properties)
    assert all("source_text_sha256" in item for item in decision_properties)
    assert all("source_text_length" in item for item in decision_properties)
    edge_properties = [json.loads(edge[9]) for edge in edges]
    assert {item["source_field"] for item in edge_properties} == {
        "title",
        "labels",
        "metadata.metadata.decision",
        "metadata.metadata.decision_refs",
    }
    assert all("source_text" not in item for item in edge_properties)
    assert all("source_text_sha256" in item for item in edge_properties)
    assert all("source_text_length" in item for item in edge_properties)
    assert {args[4] for args in edges} == {"REFERENCES_DECISION"}


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_github_issue_comment_artifact_and_thread_edge() -> None:
    db = RecordingDb()
    draft = build_github_ingest_event(
        {"x-github-event": "issue_comment", "x-github-delivery": "comment-delivery-1"},
        {
            "action": "created",
            "repository": {
                "id": 1,
                "full_name": "abhirupghosh/neura",
                "name": "neura",
                "private": True,
                "visibility": "private",
                "html_url": "https://github.com/abhirupghosh/neura",
                "owner": {"login": "abhirupghosh"},
            },
            "sender": {"login": "reviewer"},
            "issue": {
                "id": 9001,
                "number": 42,
                "html_url": "https://github.com/abhirupghosh/neura/pull/42",
                "pull_request": {
                    "url": "https://api.github.com/repos/abhirupghosh/neura/pulls/42"
                },
            },
            "comment": {
                "id": 5001,
                "node_id": "IC_kwDO",
                "body": "Please wire this into Neura memory.",
                "html_url": "https://github.com/abhirupghosh/neura/pull/42#issuecomment-5001",
                "created_at": "2026-06-15T06:00:00Z",
                "updated_at": "2026-06-15T06:01:00Z",
                "user": {
                    "login": "reviewer",
                    "type": "User",
                    "avatar_url": "https://avatars.githubusercontent.com/u/1",
                },
            },
        },
        tenant_id="tenant-github",
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    artifacts_by_subtype = {
        json.loads(args[6])["subtype"]: args for args in entities if args[2] == "artifact"
    }
    assert set(artifacts_by_subtype) == {"github_pr_issue_comment", "github_pr_thread"}
    comment = artifacts_by_subtype["github_pr_issue_comment"]
    thread = artifacts_by_subtype["github_pr_thread"]
    properties = json.loads(comment[6])
    visibility_scope = json.loads(comment[11])
    assert comment[1] == "tenant-github"
    assert comment[9] == "github-pr-comment:issue_comment:5001"
    assert properties["comment"]["id"] == 5001
    assert properties["comment"]["kind"] == "issue_comment"
    assert properties["comment"]["author_login"] == "reviewer"
    assert properties["active"] is True
    assert properties["lifecycle"] == {
        "active": True,
        "status": "active",
        "action": "created",
    }
    assert "body" not in properties["comment"]
    assert "avatar_url" not in properties["comment"]
    assert properties["pr"]["number"] == 42
    assert properties["pr"]["source_key"] == "github-pr:abhirupghosh/neura#42"
    assert visibility_scope == {
        "scope": "workspace",
        "source": "github",
        "repository": "abhirupghosh/neura",
        "private": True,
        "visibility": "private",
    }
    assert thread[9] == "github-pr-thread:abhirupghosh/neura#42"
    assert len(edges) == 1
    assert edges[0][2:5] == (comment[0], thread[0], "GITHUB_COMMENT_ON_PR")
    edge_properties = json.loads(edges[0][9])
    assert edge_properties["active"] is True
    assert edge_properties["lifecycle"]["status"] == "active"


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_github_review_comment_without_body_or_diff() -> None:
    db = RecordingDb()
    draft = build_github_ingest_event(
        {
            "x-github-event": "pull_request_review_comment",
            "x-github-delivery": "review-comment-delivery-1",
        },
        {
            "action": "created",
            "repository": {
                "full_name": "abhirupghosh/neura",
                "private": True,
                "visibility": "private",
            },
            "sender": {"login": "reviewer"},
            "pull_request": {
                "id": 1001,
                "number": 42,
                "html_url": "https://github.com/abhirupghosh/neura/pull/42",
            },
            "comment": {
                "id": 6001,
                "node_id": "PRRC_kwDO",
                "body": "This line needs a guard.",
                "diff_hunk": "@@ -1,2 +1,2 @@\n-secret\n+guarded",
                "path": "src/neura/example.py",
                "line": 12,
                "side": "RIGHT",
                "commit_id": "head-sha",
                "pull_request_review_id": 7001,
                "html_url": "https://github.com/abhirupghosh/neura/pull/42#discussion_r6001",
                "created_at": "2026-06-15T06:02:00Z",
                "user": {"login": "reviewer", "type": "User"},
            },
        },
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    artifacts_by_subtype = {
        json.loads(args[6])["subtype"]: args for args in entities if args[2] == "artifact"
    }
    comment = artifacts_by_subtype["github_pr_review_comment"]
    thread = artifacts_by_subtype["github_pr_thread"]
    properties = json.loads(comment[6])
    assert comment[9] == "github-pr-comment:review_comment:6001"
    assert properties["comment"]["path"] == "src/neura/example.py"
    assert properties["comment"]["line"] == 12
    assert properties["comment"]["pull_request_review_id"] == 7001
    assert "body" not in properties["comment"]
    assert "diff_hunk" not in properties["comment"]
    assert len(edges) == 1
    assert edges[0][2:5] == (comment[0], thread[0], "GITHUB_REVIEW_COMMENT_ON_PR")


@pytest.mark.asyncio
async def test_phase_1_materializer_creates_github_review_artifact_and_thread_edge() -> None:
    db = RecordingDb()
    draft = build_github_ingest_event(
        {"x-github-event": "pull_request_review", "x-github-delivery": "review-delivery-1"},
        {
            "action": "submitted",
            "repository": {
                "full_name": "abhirupghosh/neura",
                "private": True,
                "visibility": "private",
            },
            "sender": {"login": "reviewer"},
            "pull_request": {
                "id": 1001,
                "number": 42,
                "html_url": "https://github.com/abhirupghosh/neura/pull/42",
            },
            "review": {
                "id": 7001,
                "node_id": "PRR_kwDO",
                "body": "Approved with one follow-up.",
                "state": "approved",
                "commit_id": "head-sha",
                "html_url": "https://github.com/abhirupghosh/neura/pull/42#pullrequestreview-7001",
                "submitted_at": "2026-06-15T06:03:00Z",
                "user": {"login": "reviewer", "type": "User"},
            },
        },
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    edges = _edge_args(db)
    artifacts_by_subtype = {
        json.loads(args[6])["subtype"]: args for args in entities if args[2] == "artifact"
    }
    review = artifacts_by_subtype["github_pr_review"]
    thread = artifacts_by_subtype["github_pr_thread"]
    properties = json.loads(review[6])
    assert review[9] == "github-pr-comment:review:7001"
    assert properties["comment"]["state"] == "approved"
    assert properties["comment"]["commit_id"] == "head-sha"
    assert properties["comment"]["submitted_at"] == "2026-06-15T06:03:00Z"
    assert "body" not in properties["comment"]
    assert len(edges) == 1
    assert edges[0][2:5] == (review[0], thread[0], "GITHUB_REVIEW_ON_PR")


@pytest.mark.asyncio
async def test_phase_1_materializer_uses_stable_github_conversation_edge_source_id() -> None:
    db = RecordingDb()
    payload = {
        "action": "edited",
        "repository": {
            "full_name": "abhirupghosh/neura",
            "private": True,
            "visibility": "private",
        },
        "sender": {"login": "reviewer"},
        "issue": {
            "id": 9001,
            "number": 42,
            "html_url": "https://github.com/abhirupghosh/neura/pull/42",
            "pull_request": {
                "url": "https://api.github.com/repos/abhirupghosh/neura/pulls/42"
            },
        },
        "comment": {
            "id": 5001,
            "node_id": "IC_kwDO",
            "body": "Edited body should not be materialized.",
            "html_url": "https://github.com/abhirupghosh/neura/pull/42#issuecomment-5001",
            "created_at": "2026-06-15T06:00:00Z",
            "updated_at": "2026-06-15T06:04:00Z",
            "user": {"login": "reviewer", "type": "User"},
        },
    }
    first = build_github_ingest_event(
        {"x-github-event": "issue_comment", "x-github-delivery": "comment-delivery-1"},
        payload,
    )
    second = build_github_ingest_event(
        {"x-github-event": "issue_comment", "x-github-delivery": "comment-delivery-2"},
        payload,
    )

    await SourceEventMaterializer(db).materialize(_record(first))
    await SourceEventMaterializer(db).materialize(_record(second))

    edges = _edge_args(db)
    assert len(edges) == 2
    assert edges[0][0] == edges[1][0]
    assert edges[0][7] == edges[1][7]
    assert edges[0][7].startswith("github-pr-conversation-edge:")


@pytest.mark.asyncio
async def test_phase_1_materializer_marks_deleted_github_issue_comment_inactive() -> None:
    db = RecordingDb()
    draft = build_github_ingest_event(
        {"x-github-event": "issue_comment", "x-github-delivery": "comment-delete-1"},
        {
            "action": "deleted",
            "repository": {
                "full_name": "abhirupghosh/neura",
                "private": True,
                "visibility": "private",
            },
            "sender": {"login": "reviewer"},
            "issue": {
                "id": 9001,
                "number": 42,
                "html_url": "https://github.com/abhirupghosh/neura/pull/42",
                "pull_request": {
                    "url": "https://api.github.com/repos/abhirupghosh/neura/pulls/42"
                },
            },
            "comment": {
                "id": 5001,
                "body": "Deleted body should not be materialized.",
                "html_url": "https://github.com/abhirupghosh/neura/pull/42#issuecomment-5001",
                "user": {"login": "reviewer", "type": "User"},
            },
        },
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    artifacts_by_subtype = {
        json.loads(args[6])["subtype"]: args for args in _entity_args(db) if args[2] == "artifact"
    }
    comment = artifacts_by_subtype["github_pr_issue_comment"]
    properties = json.loads(comment[6])
    assert properties["active"] is False
    assert properties["lifecycle"] == {
        "active": False,
        "status": "removed",
        "action": "deleted",
    }
    assert "body" not in properties["comment"]
    edges = _edge_args(db)
    assert len(edges) == 1
    edge_properties = json.loads(edges[0][9])
    assert edge_properties["active"] is False
    assert edge_properties["lifecycle"]["status"] == "removed"


@pytest.mark.asyncio
async def test_phase_1_materializer_marks_deleted_github_review_comment_inactive() -> None:
    db = RecordingDb()
    draft = build_github_ingest_event(
        {
            "x-github-event": "pull_request_review_comment",
            "x-github-delivery": "review-comment-delete-1",
        },
        {
            "action": "deleted",
            "repository": {
                "full_name": "abhirupghosh/neura",
                "private": True,
                "visibility": "private",
            },
            "sender": {"login": "reviewer"},
            "pull_request": {
                "id": 1001,
                "number": 42,
                "html_url": "https://github.com/abhirupghosh/neura/pull/42",
            },
            "comment": {
                "id": 6001,
                "body": "Deleted review body should not be materialized.",
                "diff_hunk": "@@ -1,2 +1,2 @@\n-secret\n+guarded",
                "path": "src/neura/example.py",
                "html_url": "https://github.com/abhirupghosh/neura/pull/42#discussion_r6001",
                "user": {"login": "reviewer", "type": "User"},
            },
        },
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    artifacts_by_subtype = {
        json.loads(args[6])["subtype"]: args for args in _entity_args(db) if args[2] == "artifact"
    }
    comment = artifacts_by_subtype["github_pr_review_comment"]
    properties = json.loads(comment[6])
    assert properties["active"] is False
    assert properties["lifecycle"]["action"] == "deleted"
    assert "body" not in properties["comment"]
    assert "diff_hunk" not in properties["comment"]
    edge_properties = json.loads(_edge_args(db)[0][9])
    assert edge_properties["active"] is False


@pytest.mark.asyncio
async def test_phase_1_materializer_marks_dismissed_github_review_inactive() -> None:
    db = RecordingDb()
    draft = build_github_ingest_event(
        {"x-github-event": "pull_request_review", "x-github-delivery": "review-dismissed-1"},
        {
            "action": "dismissed",
            "repository": {
                "full_name": "abhirupghosh/neura",
                "private": True,
                "visibility": "private",
            },
            "sender": {"login": "reviewer"},
            "pull_request": {
                "id": 1001,
                "number": 42,
                "html_url": "https://github.com/abhirupghosh/neura/pull/42",
            },
            "review": {
                "id": 7001,
                "body": "Dismissed body should not be materialized.",
                "state": "dismissed",
                "commit_id": "head-sha",
                "html_url": "https://github.com/abhirupghosh/neura/pull/42#pullrequestreview-7001",
                "submitted_at": "2026-06-15T06:03:00Z",
                "user": {"login": "reviewer", "type": "User"},
            },
        },
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    artifacts_by_subtype = {
        json.loads(args[6])["subtype"]: args for args in _entity_args(db) if args[2] == "artifact"
    }
    review = artifacts_by_subtype["github_pr_review"]
    properties = json.loads(review[6])
    assert properties["active"] is False
    assert properties["lifecycle"] == {
        "active": False,
        "status": "removed",
        "action": "dismissed",
    }
    assert properties["comment"]["state"] == "dismissed"
    assert "body" not in properties["comment"]
    edge_properties = json.loads(_edge_args(db)[0][9])
    assert edge_properties["active"] is False


@pytest.mark.asyncio
async def test_phase_1_materializer_skips_github_issue_comment_not_on_pull_request() -> None:
    db = RecordingDb()
    draft = build_github_ingest_event(
        {"x-github-event": "issue_comment", "x-github-delivery": "plain-issue-comment-1"},
        {
            "action": "created",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "reviewer"},
            "issue": {"id": 9002, "number": 7},
            "comment": {"id": 5002, "body": "Plain issue comment"},
        },
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    assert _entity_args(db) == []
    assert _edge_args(db) == []


@pytest.mark.asyncio
async def test_webhook_safe_enqueue_materializes_github_pull_request_immediately() -> None:
    db = RecordingDb()
    draft = build_github_ingest_event(
        {"x-github-event": "pull_request", "x-github-delivery": "delivery-2"},
        {
            "action": "opened",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "alice"},
            "pull_request": {
                "number": 7,
                "title": "No explicit decisions",
                "state": "open",
                "html_url": "https://github.com/owner/repo/pull/7",
            },
        },
    )

    await _safe_enqueue_ingest_event(SuccessfulIngestRepository(db), draft)

    entities = _entity_args(db)
    assert len(entities) == 1
    properties = json.loads(entities[0][6])
    assert properties["subtype"] == "github_pr"
    assert properties["decision_references"] == []
    assert properties["decision_reference_state"]["status"] == "none"


def _record(draft: IngestEventDraft) -> IngestEventRecord:
    return IngestEventRecord(
        id=1,
        tenant_id=draft.tenant_id,
        source=draft.source,
        source_event_id=draft.source_event_id,
        source_ref=draft.source_ref,
        event_type=draft.event_type,
        idempotency_key=draft.idempotency_key,
        payload=draft.payload,
        provenance=draft.provenance,
        status=draft.status,
    )


def _entity_args(db: RecordingDb) -> list[tuple[Any, ...]]:
    return [args for query, args in db.calls if "INSERT INTO entities" in query]


def _edge_args(db: RecordingDb) -> list[tuple[Any, ...]]:
    return [args for query, args in db.calls if "INSERT INTO edges" in query]
