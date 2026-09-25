"""Unit tests for the hourly prompt-quality arq job (project 033 §2-3)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import neura.queue.jobs.prompt_quality as job
from neura.queue.worker import WorkerSettings


class _Pool:
    def __init__(self) -> None:
        self.pool = SimpleNamespace(acquire=self._acquire)

    @asynccontextmanager
    async def _acquire(self):
        yield "conn"


async def test_disabled_without_gate(monkeypatch):
    monkeypatch.setattr(job, "_rollups_enabled", lambda: False)
    assert await job.process_prompt_quality({}) == {"status": "disabled"}


async def test_runs_incremental(monkeypatch):
    seen = {}

    async def fake_run(conn, *, lookback_hours, jev=None):
        seen.update(conn=conn, lookback=lookback_hours)
        return {"status": "completed"}

    async def fake_pool(ctx):
        return _Pool()

    monkeypatch.setattr(job, "_rollups_enabled", lambda: True)
    monkeypatch.setattr(job, "_resolve_telemetry_pool", fake_pool)
    monkeypatch.setattr(job, "run_incremental", fake_run)
    assert await job.process_prompt_quality({}) == {"status": "completed"}
    assert seen == {"conn": "conn", "lookback": 3}


async def test_missing_telemetry_pool(monkeypatch):
    async def none_pool(ctx):
        return None

    monkeypatch.setattr(job, "_resolve_telemetry_pool", none_pool)
    got = await job.process_prompt_quality({}, force=True)
    assert got["status"] == "unavailable"


def test_cron_registered_at_minute_27():
    crons = [
        c
        for c in WorkerSettings.cron_jobs
        if getattr(c.coroutine, "__name__", "") == "process_prompt_quality"
    ]
    assert len(crons) == 1
    assert crons[0].minute == {27}
    names = {
        getattr(f, "__name__", getattr(f, "coroutine", None)) for f in WorkerSettings.functions
    }
    assert any("process_prompt_quality" in str(n) for n in names)
