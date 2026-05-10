"""Tests for table-backed auto-link repository SQL safety."""

from __future__ import annotations

from typing import Any

import pytest

from neura.autolink.models import AutoLinkSource, EdgeType, EntityType, ExtractedEdge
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
