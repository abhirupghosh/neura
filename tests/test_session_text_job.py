"""Unit tests for the hourly L1 session-text arq job (telemetry migration 024)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import neura.queue.jobs.session_text as job
from neura.queue.worker import WorkerSettings
from neura.telemetry.session_text_derivation import (
    FINALIZE_RESERVE_SECONDS,
    INCREMENTAL_BUDGET_SECONDS,
)


class _Pool:
    def __init__(self) -> None:
        self.pool = SimpleNamespace(acquire=self._acquire)

    @asynccontextmanager
    async def _acquire(self):
        yield "conn"


async def test_disabled_without_gate(monkeypatch):
    monkeypatch.setattr(job, "_rollups_enabled", lambda: False)
    assert await job.process_session_text({}) == {"status": "disabled"}


async def test_runs_incremental(monkeypatch):
    seen = {}

    async def fake_run(conn, *, lookback_hours):
        seen.update(conn=conn, lookback=lookback_hours)
        return {"status": "completed"}

    async def fake_pool(ctx):
        return _Pool()

    monkeypatch.setattr(job, "_rollups_enabled", lambda: True)
    monkeypatch.setattr(job, "_resolve_telemetry_pool", fake_pool)
    monkeypatch.setattr(job, "run_incremental", fake_run)
    assert await job.process_session_text({}) == {"status": "completed"}
    assert seen == {"conn": "conn", "lookback": 3}


async def test_force_bypasses_gate(monkeypatch):
    async def fake_run(conn, *, lookback_hours):
        return {"status": "completed", "lookback": lookback_hours}

    async def fake_pool(ctx):
        return _Pool()

    monkeypatch.setattr(job, "_rollups_enabled", lambda: False)
    monkeypatch.setattr(job, "_resolve_telemetry_pool", fake_pool)
    monkeypatch.setattr(job, "run_incremental", fake_run)
    got = await job.process_session_text({}, force=True, lookback_hours=24)
    assert got == {"status": "completed", "lookback": 24}


async def test_missing_telemetry_pool(monkeypatch):
    async def none_pool(ctx):
        return None

    monkeypatch.setattr(job, "_resolve_telemetry_pool", none_pool)
    got = await job.process_session_text({}, force=True)
    assert got["status"] == "unavailable"


def test_cron_registered_at_minute_57():
    crons = [
        c
        for c in WorkerSettings.cron_jobs
        if getattr(c.coroutine, "__name__", "") == "process_session_text"
    ]
    assert len(crons) == 1
    assert crons[0].minute == {57}
    assert crons[0].max_tries == 1
    # The run stops starting sessions and pages before arq cancels it, with
    # time left to refresh roots and stamp its state.
    assert crons[0].timeout_s - INCREMENTAL_BUDGET_SECONDS >= FINALIZE_RESERVE_SECONDS
    names = {
        getattr(f, "__name__", getattr(f, "coroutine", None)) for f in WorkerSettings.functions
    }
    assert any("process_session_text" in str(n) for n in names)


def test_minute_not_shared_with_other_hourly_telemetry_jobs():
    hourly = [
        c
        for c in WorkerSettings.cron_jobs
        if getattr(c, "hour", None) is None and c.minute is not None and len(c.minute) == 1
    ]
    minutes = [next(iter(c.minute)) for c in hourly]
    assert minutes.count(57) == 1
