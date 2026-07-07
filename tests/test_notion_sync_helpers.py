"""Unit tests for Notion multi-workspace helpers.

- ``NotionIntegrationConfig.page_ids`` field (de-dup, blank-strip, merge).
- ``IngestEventRepository.notion_workspace_sync_status`` aggregation on the
  non-postgres (Python-filter) path.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.ingest.repository import IngestEventRepository
from neura.projects.integrations import (
    NotionIntegrationConfig,
    merge_integration_config,
    parse_integration_config,
)


def test_page_ids_dedupes_and_strips() -> None:
    cfg = parse_integration_config(
        {
            "type": "notion",
            "workspace_id": "ws-1",
            "notion_token": "t",
            "page_ids": ["  p1 ", "p1", "", "p2", "p2"],
        }
    )
    assert isinstance(cfg, NotionIntegrationConfig)
    assert cfg.page_ids == ["p1", "p2"]


def test_page_ids_default_empty() -> None:
    cfg = parse_integration_config({"type": "notion", "workspace_id": "ws-1", "notion_token": "t"})
    assert isinstance(cfg, NotionIntegrationConfig)
    assert cfg.page_ids == []


def test_token_free_stored_config_parses() -> None:
    cfg = parse_integration_config({"type": "notion", "workspace_id": "ws-1"})
    assert isinstance(cfg, NotionIntegrationConfig)
    assert cfg.notion_token == ""
    assert cfg.page_ids == []


def test_merge_replaces_page_ids() -> None:
    existing = {
        "type": "notion",
        "workspace_id": "ws-1",
        "notion_token": "t",
        "page_ids": ["old"],
    }
    merged = merge_integration_config(existing, {"page_ids": ["new-1", "new-2"]})
    assert merged["page_ids"] == ["new-1", "new-2"]
    # workspace + token preserved through the merge.
    assert merged["workspace_id"] == "ws-1"
    assert merged["notion_token"] == "t"


class _FakeDB:
    dialect = "sqlite"  # forces the Python-filter branch


class _FakeRepo(IngestEventRepository):
    """Bypass BaseRepository.__init__ to test the aggregation in isolation."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._db = _FakeDB()
        self._rows = rows
        self._execute_scoped = AsyncMock(return_value=rows)  # type: ignore[method-assign]


def _row(status: str, workspace_id: str, created_at: str, processed_at: str | None) -> dict:
    return {
        "status": status,
        "created_at": created_at,
        "processed_at": processed_at,
        "metadata": json.dumps({"provenance": {"workspace_id": workspace_id}}),
    }


@pytest.mark.asyncio
async def test_sync_status_aggregates_matching_workspace() -> None:
    rows = [
        _row("processed", "ws-1", "2026-06-01T00:00:00", "2026-06-01T01:00:00"),
        _row("processed", "ws-1", "2026-06-02T00:00:00", "2026-06-02T01:00:00"),
        _row("pending", "ws-1", "2026-06-03T00:00:00", None),
        _row("failed", "ws-1", "2026-06-04T00:00:00", None),
        _row("processed", "ws-OTHER", "2026-06-05T00:00:00", "2026-06-05T01:00:00"),
    ]
    repo = _FakeRepo(rows)
    summary = await repo.notion_workspace_sync_status(tenant_id="platform", workspace_id="ws-1")
    assert summary["total_events"] == 4  # ws-OTHER excluded
    assert summary["processed_events"] == 2
    assert summary["pending_events"] == 1
    assert summary["failed_events"] == 1
    assert summary["last_enqueued_at"] == "2026-06-04T00:00:00"
    assert summary["last_processed_at"] == "2026-06-02T01:00:00"


@pytest.mark.asyncio
async def test_sync_status_empty_workspace_id_short_circuits() -> None:
    repo = _FakeRepo([])
    summary = await repo.notion_workspace_sync_status(tenant_id="platform", workspace_id="")
    assert summary["total_events"] == 0
    repo._execute_scoped.assert_not_called()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_recent_activity_selects_metadata_only() -> None:
    rows = [
        {
            "id": 1,
            "tenant_id": "platform",
            "source": "github",
            "event_type": "pull_request_review",
            "status": "processed",
            "attempts": 1,
            "created_at": "2026-06-15T07:00:00",
            "updated_at": "2026-06-15T07:01:00",
            "processed_at": "2026-06-15T07:02:00",
        }
    ]
    repo = _FakeRepo(rows)

    result = await repo.list_recent_activity(tenant_id="platform", limit=10)

    assert result == rows
    sql = repo._execute_scoped.call_args.args[0]  # type: ignore[attr-defined]
    args = repo._execute_scoped.call_args.args[1]  # type: ignore[attr-defined]
    assert args == ("platform",)
    assert "event_payload" not in sql
    assert "source_ref" not in sql
    assert "source_id" not in sql
    assert "error_message" not in sql


@pytest.mark.asyncio
async def test_source_activity_summary_selects_metadata_only() -> None:
    rows = [
        {
            "source": "github",
            "total_events": 2,
            "processed_events": 1,
            "open_events": 1,
            "failed_events": 0,
            "last_enqueued_at": "2026-06-15T07:00:00",
            "last_processed_at": "2026-06-15T07:02:00",
            "last_activity_at": "2026-06-15T07:02:00",
        }
    ]
    repo = _FakeRepo(rows)
    recent_after = datetime(2026, 6, 1)

    result = await repo.source_activity_summary(tenant_id="platform", recent_after=recent_after)

    assert result == rows
    sql = repo._execute_scoped.call_args.args[0]  # type: ignore[attr-defined]
    args = repo._execute_scoped.call_args.args[1]  # type: ignore[attr-defined]
    assert args == ("platform", recent_after)
    assert "GROUP BY source" in sql
    assert "COALESCE(processed_at, updated_at, created_at) >= %s" in sql
    assert "event_payload" not in sql
    assert "source_ref" not in sql
    assert "source_id" not in sql
    assert "error_message" not in sql


@pytest.mark.asyncio
async def test_recent_activity_limit_zero_short_circuits() -> None:
    repo = _FakeRepo([])

    assert await repo.list_recent_activity(tenant_id="platform", limit=0) == []
    repo._execute_scoped.assert_not_called()  # type: ignore[attr-defined]
