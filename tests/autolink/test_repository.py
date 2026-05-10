"""Tests for table-backed auto-link repository SQL safety."""

from __future__ import annotations

from contextlib import asynccontextmanager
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


class FakeMySQLCursor:
    description = None

    def __init__(self, calls: list[tuple[str, tuple[Any, ...]]]) -> None:
        self._calls = calls

    async def __aenter__(self) -> FakeMySQLCursor:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None

    async def execute(self, query: str, args: tuple[Any, ...]) -> None:
        self._calls.append((query, args))

    async def fetchone(self) -> dict[str, int]:
        return {"acquired": 1}


class FakeMySQLConnection:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def cursor(self, *_args: Any, **_kwargs: Any) -> FakeMySQLCursor:
        return FakeMySQLCursor(self.calls)


class RecordingMySQLAutoLinkRepository(AutoLinkRepository):
    def __init__(self) -> None:
        self.conn = FakeMySQLConnection()
        self.reconcile_conn: Any | None = None

    @property
    def _dialect(self) -> str:
        return "mysql"

    @asynccontextmanager
    async def _transaction(self):
        yield self.conn, object()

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
async def test_mysql_replace_source_links_uses_source_lock_and_transaction_conn() -> None:
    repo = RecordingMySQLAutoLinkRepository()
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
    assert repo.conn.calls[0][0] == "SELECT GET_LOCK(%s, %s) AS acquired"
    assert repo.conn.calls[-1][0] == "SELECT RELEASE_LOCK(%s)"
