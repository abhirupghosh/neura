"""Tests for the Phase 3 meeting repository."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from neura.meetings.repository import (
    MeetingPreferenceRepository,
    MeetingRepository,
    _meeting_starts_at_bound_sql,
    _meeting_starts_at_sql,
)


class RecordingDb:
    def __init__(self, *, dialect: str = "postgres") -> None:
        self.dialect = dialect
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.rows: list[dict[str, Any]] = []
        self.pool = _RecordingPool(self)

    async def execute(self, query: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        if query.lstrip().upper().startswith("SELECT"):
            return self.rows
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

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        self._db.calls.append((query, args))
        return self._db.rows


@pytest.mark.asyncio
async def test_upsert_meeting_writes_entity_payload() -> None:
    db = RecordingDb()
    repo = MeetingRepository(db)  # type: ignore[arg-type]

    await repo.upsert_meeting(
        tenant_id="tenant-e2e",
        meeting={
            "id": "phase3-identity-resolver",
            "title": "Identity resolver ship review",
            "minutes": "TODO: Sapna to ship identity resolver by Friday.",
            "action_items": [{"id": "action-1", "title": "Sapna to ship"}],
            "source_links": [
                {
                    "label": "Notion meeting notes",
                    "url": "https://notion.so/platform/phase3-identity-resolver",
                }
            ],
            "source": {"notion_page_id": "notion-page-1", "slack_canvas_id": "canvas-1"},
        },
    )

    query, args = db.calls[0]
    assert "INSERT INTO entities" in query
    assert args[1:5] == (
        "tenant-e2e",
        "meeting",
        "phase3-identity-resolver",
        "Identity resolver ship review",
    )
    properties = json.loads(args[6])
    assert properties["id"] == "phase3-identity-resolver"
    assert properties["action_items"][0]["title"] == "Sapna to ship"
    assert args[8] == "meeting_intelligence"
    assert args[10] == "https://notion.so/platform/phase3-identity-resolver"
    assert json.loads(args[11]) == {"scope": "source_acl_unavailable", "restricted": True}


@pytest.mark.asyncio
async def test_get_meeting_decodes_payload_and_enforces_visibility() -> None:
    db = RecordingDb()
    db.rows = [
        {
            "id": "entity-1",
            "tenant_id": "tenant-e2e",
            "slug": "phase3-identity-resolver",
            "display_name": "Identity resolver ship review",
            "properties": json.dumps(
                {
                    "id": "phase3-identity-resolver",
                    "title": "Identity resolver ship review",
                    "action_items": [],
                }
            ),
            "visibility_scope": json.dumps({"visible_to_user_ids": ["user-1"]}),
            "source_ref": "https://notion.so/platform/phase3-identity-resolver",
            "updated_at": "2026-05-11T08:00:00Z",
        }
    ]
    repo = MeetingRepository(db)  # type: ignore[arg-type]

    visible = await repo.get_meeting(
        tenant_id="tenant-e2e",
        meeting_id="phase3-identity-resolver",
        asker_user_id="user-1",
    )
    hidden = await repo.get_meeting(
        tenant_id="tenant-e2e",
        meeting_id="phase3-identity-resolver",
        asker_user_id="user-2",
    )

    assert visible is not None
    assert visible["title"] == "Identity resolver ship review"
    assert visible["source_ref"] == "https://notion.so/platform/phase3-identity-resolver"
    assert hidden is None


@pytest.mark.asyncio
async def test_get_meeting_queries_raw_and_prefixed_source_ids() -> None:
    db = RecordingDb()
    repo = MeetingRepository(db)  # type: ignore[arg-type]

    await repo.get_meeting(tenant_id="tenant-e2e", meeting_id="canvas-1")

    _query, args = db.calls[0]
    assert args == (
        "tenant-e2e",
        "meeting",
        "canvas-1",
        "canvas-1",
        "canvas-1",
        "meeting:canvas-1",
        "canvas-1",
    )


@pytest.mark.asyncio
async def test_list_meetings_starting_between_filters_decoded_payloads() -> None:
    db = RecordingDb()
    db.rows = [
        {
            "id": "entity-1",
            "tenant_id": "tenant-e2e",
            "slug": "meeting-in-window",
            "display_name": "Meeting in window",
            "properties": json.dumps(
                {
                    "id": "meeting-in-window",
                    "title": "Meeting in window",
                    "starts_at": "2030-01-01T18:00:00+00:00",
                }
            ),
            "visibility_scope": json.dumps({"scope": "workspace"}),
            "source_ref": None,
            "updated_at": "2026-05-11T08:00:00Z",
        },
        {
            "id": "entity-2",
            "tenant_id": "tenant-e2e",
            "slug": "meeting-too-late",
            "display_name": "Meeting too late",
            "properties": json.dumps(
                {
                    "id": "meeting-too-late",
                    "title": "Meeting too late",
                    "starts_at": "2030-01-01T19:00:00+00:00",
                }
            ),
            "visibility_scope": json.dumps({"scope": "workspace"}),
            "source_ref": None,
            "updated_at": "2026-05-11T08:00:00Z",
        },
        {
            "id": "entity-3",
            "tenant_id": "tenant-e2e",
            "slug": "meeting-hidden",
            "display_name": "Meeting hidden",
            "properties": json.dumps(
                {
                    "id": "meeting-hidden",
                    "title": "Meeting hidden",
                    "starts_at": "2030-01-01T18:05:00+00:00",
                }
            ),
            "visibility_scope": json.dumps({"visible_to_user_ids": ["other-user"]}),
            "source_ref": None,
            "updated_at": "2026-05-11T08:00:00Z",
        },
        {
            "id": "entity-4",
            "tenant_id": "tenant-e2e",
            "slug": "meeting-missing-time",
            "display_name": "Meeting missing time",
            "properties": json.dumps({"id": "meeting-missing-time"}),
            "visibility_scope": json.dumps({"scope": "workspace"}),
            "source_ref": None,
            "updated_at": "2026-05-11T08:00:00Z",
        },
    ]
    repo = MeetingRepository(db)  # type: ignore[arg-type]

    meetings = await repo.list_meetings_starting_between(
        tenant_id="tenant-e2e",
        starts_after=datetime(2030, 1, 1, 17, 50, tzinfo=UTC),
        starts_before=datetime(2030, 1, 1, 18, 10, tzinfo=UTC),
        asker_user_id="user-1",
    )

    assert [meeting["id"] for meeting in meetings] == ["meeting-in-window"]
    query, args = db.calls[0]
    assert "(properties->>'starts_at')::timestamptz" in query
    assert "updated_at DESC" not in query
    assert "ORDER BY (properties->>'starts_at')::timestamptz ASC" in query
    assert args == (
        "tenant-e2e",
        "meeting",
        "2030-01-01T17:50:00+00:00",
        "2030-01-01T18:10:00+00:00",
        100,
    )


@pytest.mark.asyncio
async def test_list_meetings_for_brief_delivery_filters_starts_at_in_query() -> None:
    db = RecordingDb()
    repo = MeetingRepository(db)  # type: ignore[arg-type]

    await repo.list_meetings_for_brief_delivery(
        tenant_id="tenant-e2e",
        starts_after=datetime(2030, 1, 1, 17, 50, tzinfo=UTC),
        starts_before=datetime(2030, 1, 1, 18, 10, tzinfo=UTC),
        limit=25,
    )

    query, args = db.calls[0]
    assert "(properties->>'starts_at')::timestamptz" in query
    assert "updated_at DESC" not in query
    assert "ORDER BY (properties->>'starts_at')::timestamptz ASC" in query
    assert args == (
        "tenant-e2e",
        "meeting",
        "2030-01-01T17:50:00+00:00",
        "2030-01-01T18:10:00+00:00",
        25,
    )


def test_meeting_starts_at_filter_uses_postgres_timestamptz_expression() -> None:
    assert _meeting_starts_at_sql("postgres") == "(properties->>'starts_at')::timestamptz"
    assert _meeting_starts_at_bound_sql("postgres") == "%s::timestamptz"


@pytest.mark.asyncio
async def test_meeting_preference_repository_reads_and_writes_brief_opt_out() -> None:
    db = RecordingDb()
    repo = MeetingPreferenceRepository(db)  # type: ignore[arg-type]

    await repo.set_briefs_enabled(
        tenant_id="tenant-e2e",
        user_id="person-priya-acme",
        enabled=False,
    )

    query, args = db.calls[0]
    assert "INSERT INTO meeting_user_preferences" in query
    assert args == ("tenant-e2e", "person-priya-acme", False)

    db.rows = [{"briefs_enabled": False}]
    enabled = await repo.get_briefs_enabled(
        tenant_id="tenant-e2e",
        user_id="person-priya-acme",
    )

    assert enabled is False


@pytest.mark.asyncio
async def test_meeting_preference_repository_lists_recent_brief_delivery_metadata() -> None:
    db = RecordingDb()
    db.rows = [
        {
            "meeting_id": "meeting-1",
            "starts_at": "2030-01-01T18:00:00Z",
            "delivered_at": datetime(2030, 1, 1, 17, 45, tzinfo=UTC),
        }
    ]
    repo = MeetingPreferenceRepository(db)  # type: ignore[arg-type]

    rows = await repo.list_recent_brief_deliveries_for_user(
        tenant_id="tenant-e2e",
        user_id="person-priya-acme",
        limit=8,
    )

    assert rows[0]["meeting_id"] == "meeting-1"
    query, args = db.calls[0]
    assert "SELECT meeting_id, starts_at, delivered_at" in query
    assert "meeting_brief_deliveries" in query
    assert "WHERE tenant_id = $1" in query
    assert "AND user_id = $2" in query
    assert "ORDER BY delivered_at DESC, meeting_id DESC" in query
    assert "title" not in query
    assert "properties" not in query
    assert "source_ref" not in query
    assert args == ("tenant-e2e", "person-priya-acme", 8)


@pytest.mark.asyncio
async def test_resolve_user_id_for_email_filters_by_tenant() -> None:
    db = RecordingDb()
    db.rows = [{"id": "user-priya"}]
    repo = MeetingPreferenceRepository(db)  # type: ignore[arg-type]

    resolved = await repo.resolve_user_id_for_email(
        tenant_id="tenant-e2e",
        email="Priya@Example.com",
    )

    query, args = db.calls[0]
    assert "tenant_id = $1" in query
    assert "LOWER(email) = LOWER($2)" in query
    assert args == ("tenant-e2e", "Priya@Example.com")
    assert resolved == "user-priya"
