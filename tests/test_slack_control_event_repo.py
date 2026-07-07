"""Tests for the Slack control event repository."""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from neura.db.repositories.slack_control_event_repo import SlackControlEventRepository


class RecordingDb:
    dialect = "postgres"

    def __init__(self) -> None:
        self.pool = RecordingPool(self)
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.context_calls: list[tuple[str, str, bool]] = []

    async def execute(self, query: str, args: tuple[Any, ...] = ()) -> list[dict]:
        self.calls.append((query, args))
        return []


class RecordingPool:
    def __init__(self, db: RecordingDb) -> None:
        self._db = db

    def acquire(self) -> RecordingAcquire:
        return RecordingAcquire(RecordingConnection(self._db))


class RecordingAcquire:
    def __init__(self, conn: RecordingConnection) -> None:
        self._conn = conn

    async def __aenter__(self) -> RecordingConnection:
        return self._conn

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None


class RecordingTransaction:
    def __init__(self, conn: RecordingConnection) -> None:
        self._conn = conn

    async def __aenter__(self) -> None:
        self._conn.in_transaction = True

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        self._conn.in_transaction = False


class RecordingConnection:
    def __init__(self, db: RecordingDb) -> None:
        self._db = db
        self.in_transaction = False

    def transaction(self) -> RecordingTransaction:
        return RecordingTransaction(self)

    def is_in_transaction(self) -> bool:
        return self.in_transaction

    async def fetchval(self, query: str, value: str) -> str:
        self._db.context_calls.append((query, value, self.in_transaction))
        return value

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        self._db.calls.append((query, args))
        return []


@pytest.mark.asyncio
async def test_record_event_hashes_target_without_storing_raw_command_text() -> None:
    db = RecordingDb()
    repo = SlackControlEventRepository(db)

    await repo.record_event(
        actor_user_id="user-7",
        intent="schedule_action",
        action="pause",
        target_kind="schedule",
        target_ref="secret-schedule-id",
        status="responded",
    )

    query, args = db.calls[0]
    assert "INSERT INTO slack_control_events" in query
    assert "secret-schedule-id" not in args
    assert "pause schedule:secret-schedule-id" not in args
    assert db.context_calls == [
        ("SELECT set_config('app.current_tenant_id', $1, true)", "platform", True)
    ]
    assert args == (
        "platform",
        "user-7",
        "slack",
        "schedule_action",
        "pause",
        "schedule",
        hashlib.sha256(b"secret-schedule-id").hexdigest(),
        "responded",
    )


@pytest.mark.asyncio
async def test_record_event_accepts_web_surface_without_target_leak() -> None:
    db = RecordingDb()
    repo = SlackControlEventRepository(db)

    await repo.record_event(
        actor_user_id="user-7",
        intent="memory_credentials",
        action="revoke",
        target_kind="memory_credentials",
        target_ref="memory-client-abcdef",
        status="responded",
        surface="web",
    )

    _query, args = db.calls[0]
    assert "memory-client-abcdef" not in args
    assert args == (
        "platform",
        "user-7",
        "web",
        "memory_credentials",
        "revoke",
        "memory_credentials",
        hashlib.sha256(b"memory-client-abcdef").hexdigest(),
        "responded",
    )


@pytest.mark.asyncio
async def test_list_recent_activity_selects_metadata_only() -> None:
    db = RecordingDb()
    repo = SlackControlEventRepository(db)

    await repo.list_recent_activity(owner_user_id="user-7", limit=10)

    query, args = db.calls[0]
    assert "target_hash" not in query
    assert "actor_user_id = $2" in query
    assert db.context_calls == [
        ("SELECT set_config('app.current_tenant_id', $1, true)", "platform", True)
    ]
    assert args == ("platform", "user-7", 10)


@pytest.mark.asyncio
async def test_list_recent_activity_requires_owner() -> None:
    db = RecordingDb()
    repo = SlackControlEventRepository(db)

    rows = await repo.list_recent_activity(owner_user_id=None, limit=10)

    assert rows == []
    assert db.calls == []
