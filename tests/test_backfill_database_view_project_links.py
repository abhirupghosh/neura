"""The one-off project-link backfill walks sessions by keyset and is resumable."""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts/backfill_database_view_project_links.py"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("backfill_dbv_links", _SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeTelemetry:
    def __init__(self, ids: list[str]) -> None:
        self.ids = ids
        self.pages: list[tuple[str | None, datetime | None, int]] = []

    async def session_ids_page(
        self, *, after_id: str | None, since: datetime | None, limit: int
    ) -> list[str]:
        self.pages.append((after_id, since, limit))
        rest = [i for i in self.ids if after_id is None or i > after_id]
        return rest[:limit]


class FakeRepo:
    def __init__(self) -> None:
        self.batches: list[list[str]] = []
        self.dry_batches: list[list[str]] = []

    async def materialize_telemetry_session_project_links(
        self, *, session_ids: list[str], limit: int, dry_run: bool = False
    ) -> list[dict[str, Any]]:
        assert limit == len(session_ids)
        (self.dry_batches if dry_run else self.batches).append(session_ids)
        return [{"resource_id": session_ids[0]}]


@pytest.mark.asyncio
async def test_backfill_walks_every_session_once_in_batches() -> None:
    module = _load()
    telemetry = FakeTelemetry([f"{i:02d}" for i in range(7)])
    repo = FakeRepo()
    since = datetime(2026, 6, 1, tzinfo=UTC)
    seen: list[dict[str, Any]] = []

    totals = await module.backfill(repo, telemetry, since=since, batch=3, progress=seen.append)

    assert repo.batches == [["00", "01", "02"], ["03", "04", "05"], ["06"]]
    assert totals == {"batches": 3, "sessions": 7, "links_written": 3, "last_id": "06"}
    assert [page[0] for page in telemetry.pages] == [None, "02", "05"]
    assert all(page[1] == since for page in telemetry.pages)
    assert [p["last_id"] for p in seen] == ["02", "05", "06"]


@pytest.mark.asyncio
async def test_backfill_resumes_after_an_id_and_dry_run_writes_nothing() -> None:
    module = _load()
    telemetry = FakeTelemetry([f"{i:02d}" for i in range(5)])
    repo = FakeRepo()

    totals = await module.backfill(
        repo, telemetry, since=None, after_id="02", batch=10, dry_run=True
    )

    assert repo.batches == [] and repo.dry_batches == [["03", "04"]]
    assert totals["sessions"] == 2 and totals["last_id"] == "04"
    assert totals["links_would_write"] == 1 and "links_written" not in totals
    # A batch is clamped to the materializer's own cap.
    empty = FakeTelemetry([])
    await module.backfill(repo, empty, since=None, batch=99_999)
    assert empty.pages[0][2] == module.MAX_BATCH == 5000
