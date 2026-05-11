"""Focused Phase 1 webhook ingest materialization tests."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any

import pytest

from neura.ingest.materializer import SourceEventMaterializer
from neura.ingest.models import IngestEventDraft, IngestEventRecord
from neura.server.adapters.figma import build_figma_ingest_event
from neura.server.adapters.outlook_calendar import build_outlook_calendar_ingest_event
from neura.server.adapters.outlook_mailbox import build_outlook_mailbox_ingest_event
from neura.server.adapters.railway import build_railway_ingest_event
from neura.server.adapters.teams import build_teams_ingest_event
from neura.server.app import _safe_enqueue_ingest_event


class RecordingDb:
    dialect = "mysql"

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def execute(self, query: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        return []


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
    assert {args[4] for args in edges} == {"CALENDAR_INVITEE"}
    assert len(edges) == 3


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
