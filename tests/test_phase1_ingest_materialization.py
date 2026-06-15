"""Focused Phase 1 webhook ingest materialization tests."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from neura.ingest.materializer import _WINDOWS_TIMEZONE_ALIASES, SourceEventMaterializer
from neura.ingest.models import IngestEventDraft, IngestEventRecord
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
async def test_phase_3_materializer_creates_notion_meeting_with_minutes_and_attendees() -> None:
    db = RecordingDb()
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
                    "minutes": "Decision: keep write-back gated.\nTODO: Sapna to ship resolver.",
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
    meeting = next(args for args in entities if args[2] == "meeting")
    properties = json.loads(meeting[6])
    visibility_scope = json.loads(meeting[11])
    assert meeting[8] == "notion"
    assert meeting[9] == "notion-page-1"
    assert meeting[10] == "https://notion.so/platform/notion-page-1"
    assert properties["subtype"] == "notion_meeting_notes"
    assert properties["minutes"].startswith("Decision: keep write-back gated")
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
        },
        blocks=[
            {
                "type": "paragraph",
                "paragraph": {"rich_text": [{"plain_text": "All shared page text."}]},
            }
        ],
    )

    await SourceEventMaterializer(db).materialize(_record(draft))

    entities = _entity_args(db)
    artifact = next(args for args in entities if args[2] == "artifact")
    properties = json.loads(artifact[6])
    visibility_scope = json.loads(artifact[11])
    assert artifact[8] == "notion"
    assert artifact[9] == "notion:ws-1:page-1"
    assert properties["subtype"] == "notion_page"
    assert properties["page_id"] == "page-1"
    assert properties["text"] == "All shared page text."
    assert visibility_scope["scope"] == "notion_integration_access"


@pytest.mark.asyncio
async def test_phase_3_materializer_creates_slack_canvas_meeting_with_channel_scope() -> None:
    db = RecordingDb()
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
                    "text": "TODO: Priya to confirm procurement owner.",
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
    meeting = next(args for args in entities if args[2] == "meeting")
    properties = json.loads(meeting[6])
    visibility_scope = json.loads(meeting[11])
    assert meeting[8] == "slack"
    assert meeting[9] == "canvas-1"
    assert properties["subtype"] == "slack_canvas_meeting_notes"
    assert properties["minutes"] == "TODO: Priya to confirm procurement owner."
    assert properties["source"] == {"slack_canvas_id": "canvas-1"}
    assert properties["source_links"][0]["label"] == "Slack canvas"
    assert visibility_scope == {"scope": "slack_channel", "channel": "C123"}
    assert [args[2] for args in entities].count("person") == 2
    assert {args[4] for args in edges} == {"ATTENDED"}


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
    assert message_properties["text"] == "Can Neura remember this?"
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
    assert properties["repository"]["full_name"] == "abhirupghosh/neura"
    assert properties["decision_reference_state"]["status"] == "explicit_refs_found"
    assert len(decisions) >= 3
    assert {args[4] for args in edges} == {"REFERENCES_DECISION"}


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
