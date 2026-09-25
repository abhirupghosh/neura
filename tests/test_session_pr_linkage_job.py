"""Unit tests for the hourly session -> PR linkage arq job (project 033 §1)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import neura.queue.jobs.session_pr_linkage as job
from neura.queue.worker import WorkerSettings
from neura.telemetry.session_pr_derivation import lookup_from_db_pool


class _Pool:
    def __init__(self) -> None:
        self.pool = SimpleNamespace(acquire=self._acquire)

    @asynccontextmanager
    async def _acquire(self):
        yield "conn"


async def test_disabled_without_gate(monkeypatch):
    monkeypatch.setattr(job, "_rollups_enabled", lambda: False)
    assert await job.process_session_pr_linkage({}) == {"status": "disabled"}


async def test_runs_incremental_with_main_db_lookup(monkeypatch):
    seen = {}

    async def fake_run(conn, *, lookup, lookback_hours):
        seen.update(conn=conn, lookup=lookup, lookback=lookback_hours)
        return {"status": "completed"}

    async def fake_pool(ctx):
        return _Pool()

    monkeypatch.setattr(job, "_rollups_enabled", lambda: False)
    monkeypatch.setattr(job, "_resolve_telemetry_pool", fake_pool)
    monkeypatch.setattr(job, "run_incremental", fake_run)
    ctx = {"db_pool": _Pool()}
    assert await job.process_session_pr_linkage(ctx, force=True) == {"status": "completed"}
    assert seen["conn"] == "conn" and callable(seen["lookup"]) and seen["lookback"] == 3


async def test_missing_telemetry_pool(monkeypatch):
    async def none_pool(ctx):
        return None

    monkeypatch.setattr(job, "_resolve_telemetry_pool", none_pool)
    got = await job.process_session_pr_linkage({}, force=True)
    assert got["status"] == "unavailable"


def test_lookup_absent_without_pool_and_cron_registered():
    assert lookup_from_db_pool(None) is None
    assert lookup_from_db_pool(SimpleNamespace(pool=None)) is None
    names = {getattr(c.coroutine, "__name__", "") for c in WorkerSettings.cron_jobs}
    assert "process_session_pr_linkage" in names
