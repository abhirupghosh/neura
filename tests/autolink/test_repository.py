"""Tests for table-backed auto-link repository SQL safety."""

from __future__ import annotations

from typing import Any

import pytest

from neura.autolink.models import (
    AutoLinkExtraction,
    AutoLinkResult,
    AutoLinkSource,
    EdgeType,
    EntityType,
    ExtractedEdge,
)
from neura.autolink.repository import AutoLinkRepository


class FakePostgresDB:
    dialect = "postgres"


class RecordingAutoLinkRepository(AutoLinkRepository):
    def __init__(self) -> None:
        super().__init__(FakePostgresDB())  # type: ignore[arg-type]
        self.calls: list[tuple[str, tuple[Any, ...], Any | None]] = []

    async def _execute_scoped(
        self,
        query: str,
        args: tuple = (),
        *,
        tenant_id: str,
        conn: Any | None = None,
    ) -> list[dict[str, Any]]:
        self.calls.append((query, args, conn))
        return []


class FakePoolAcquire:
    def __init__(self, conn: FakePostgresConnection) -> None:
        self._conn = conn

    async def __aenter__(self) -> FakePostgresConnection:
        return self._conn

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None


class FakePostgresTransaction:
    def __init__(self, conn: FakePostgresConnection) -> None:
        self._conn = conn

    async def __aenter__(self) -> FakePostgresTransaction:
        self._conn.in_transaction = True
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        self._conn.in_transaction = False


class FakePostgresPool:
    def __init__(self, conn: FakePostgresConnection) -> None:
        self._conn = conn

    def acquire(self) -> FakePoolAcquire:
        return FakePoolAcquire(self._conn)


class FakePostgresConnection:
    def __init__(self) -> None:
        self.execute_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.fetchval_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.in_transaction = False

    def transaction(self) -> FakePostgresTransaction:
        return FakePostgresTransaction(self)

    def is_in_transaction(self) -> bool:
        return self.in_transaction

    async def fetchval(self, query: str, *args: Any) -> None:
        self.fetchval_calls.append((query, args))

    async def execute(self, query: str, *args: Any) -> None:
        self.execute_calls.append((query, args))


class RecordingPostgresAutoLinkRepository(AutoLinkRepository):
    def __init__(self) -> None:
        self.conn = FakePostgresConnection()
        db = FakePostgresDB()
        db.pool = FakePostgresPool(self.conn)  # type: ignore[attr-defined]
        super().__init__(db)  # type: ignore[arg-type]
        self.reconcile_conn: Any | None = None

    @property
    def _dialect(self) -> str:
        return "postgres"

    async def _replace_source_links(
        self,
        *,
        source: AutoLinkSource,
        extraction: AutoLinkExtraction,
        conn: Any | None = None,
    ) -> AutoLinkResult:
        del source, extraction
        self.reconcile_conn = conn
        return AutoLinkResult(
            edges_written=0,
            edges_dropped=0,
            ambiguous_references_written=0,
        )


@pytest.mark.asyncio
async def test_insert_edge_uses_source_edge_upsert_for_concurrent_replays() -> None:
    repo = RecordingAutoLinkRepository()
    source = AutoLinkSource(
        source_entity_id="project-1",
        source_entity_type=EntityType.PROJECT,
        source="notion",
        source_id="page-1",
        source_ref="https://neura.test/page-1",
    )
    edge = ExtractedEdge(
        from_entity_id="project-1",
        to_entity_id="person-1",
        edge_type=EdgeType.MENTIONS,
        references=(),
    )

    await repo._insert_edge(source=source, edge=edge)

    query, args, _conn = repo.calls[0]
    assert (
        "ON CONFLICT (tenant_id, source, source_id, from_entity_id, to_entity_id, edge_type)"
        in query
    )
    assert "DO UPDATE SET" in query
    assert "metadata = EXCLUDED.metadata" in query
    assert args[1:8] == (
        "platform",
        "project-1",
        "person-1",
        "MENTIONS",
        "1.0000",
        "notion",
        "page-1",
    )


@pytest.mark.asyncio
async def test_postgres_replace_source_links_uses_source_lock_and_transaction_conn() -> None:
    repo = RecordingPostgresAutoLinkRepository()
    source = AutoLinkSource(
        source_entity_id="project-1",
        source_entity_type=EntityType.PROJECT,
        source="notion",
        source_id="page-1",
        source_ref="https://neura.test/page-1",
    )

    await repo.replace_source_links(
        source=source,
        extraction=AutoLinkExtraction(edges=(), ambiguous_references=()),
    )

    assert repo.reconcile_conn is repo.conn
    assert repo.conn.fetchval_calls[0][0] == "SELECT set_config('app.current_tenant_id', $1, true)"
    assert repo.conn.execute_calls[0][0] == "SELECT pg_advisory_xact_lock(hashtext($1))"
