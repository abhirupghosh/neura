"""Tests for retrieval audit persistence helper."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from neura.retrieval.audit import RetrievalAuditRepository
from neura.retrieval.models import RetrievalAuditPayload


class RecordingAuditRepository(RetrievalAuditRepository):
    def __init__(self) -> None:
        self.query = ""
        self.args: tuple[Any, ...] = ()
        self.tenant_id = ""

    async def _execute_insert_scoped(
        self,
        query: str,
        args: tuple,
        *,
        tenant_id: str,
    ) -> int:
        self.query = query
        self.args = args
        self.tenant_id = tenant_id
        return 123


async def test_record_serializes_audit_payload_for_existing_table() -> None:
    repo = RecordingAuditRepository()
    payload = RetrievalAuditPayload(
        tenant_id="platform",
        asker_user_id="u1",
        asker_tenant_id="platform",
        query_text="who owns retrieval?",
        retrieved_chunk_ids=("c1", "c2"),
        retrieved_page_ids=("p1",),
        retrieved_entity_ids=("e1",),
        source_acl_state_ids=(1, 2),
        purpose="unit-test",
        metadata={"intent": "entity"},
    )

    row_id = await repo.record(payload)

    assert row_id == 123
    assert "retrieval_audit_log" in repo.query
    assert repo.tenant_id == "platform"
    assert repo.args[:4] == ("platform", "u1", "platform", "who owns retrieval?")
    assert json.loads(repo.args[4]) == ["c1", "c2"]
    assert json.loads(repo.args[7]) == [1, 2]
    assert json.loads(repo.args[9]) == {"intent": "entity"}


class FakePostgresDB:
    dialect = "postgres"


class FakePostgresConn:
    def __init__(self) -> None:
        self.query = ""
        self.args: tuple[Any, ...] = ()

    async def fetchval(self, query: str, *args: Any) -> int:
        self.query = query
        self.args = args
        return 456


@pytest.mark.asyncio
async def test_postgres_insert_runs_inside_payload_tenant_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = RetrievalAuditRepository(FakePostgresDB())  # type: ignore[arg-type]
    conn = FakePostgresConn()
    seen: dict[str, Any] = {}

    @asynccontextmanager
    async def fake_with_tenant(db: object, tenant_id: str) -> AsyncIterator[FakePostgresConn]:
        seen["db"] = db
        seen["tenant_id"] = tenant_id
        yield conn

    monkeypatch.setattr("neura.retrieval.audit.with_tenant", fake_with_tenant)

    row_id = await repo._execute_insert_scoped(
        "INSERT INTO retrieval_audit_log (tenant_id) VALUES (%s)",
        ("tenant-a",),
        tenant_id="tenant-a",
    )

    assert row_id == 456
    assert seen == {"db": repo._db, "tenant_id": "tenant-a"}
    assert conn.query == "INSERT INTO retrieval_audit_log (tenant_id) VALUES ($1) RETURNING id"
    assert conn.args == ("tenant-a",)
