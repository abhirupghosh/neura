"""Unit tests for the hourly session-digest arq job (telemetry migration 025)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

import neura.queue.jobs.session_digests as job
from neura.queue.worker import WorkerSettings
from neura.telemetry.gateway_chat import worst_call_seconds
from neura.telemetry.session_digest_derivation import (
    INCREMENTAL_BUDGET_SECONDS,
    WORST_CALL_SECONDS,
)


class _Pool:
    def __init__(self) -> None:
        self.pool = SimpleNamespace(acquire=self._acquire)

    @asynccontextmanager
    async def _acquire(self):
        yield "conn"


class _Client:
    model = "m"
    closed = False

    async def aclose(self) -> None:
        self.closed = True


def _settings(**kw: Any) -> SimpleNamespace:
    base = {
        "TELEMETRY_DIGESTS_ENABLED": True,
        "TELEMETRY_DIGEST_IDLE_MINUTES": 120,
        "TELEMETRY_DIGEST_DAILY_TOKEN_BUDGET": 1000,
    }
    return SimpleNamespace(**{**base, **kw})


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    seen: dict[str, Any] = {"client": _Client()}

    async def fake_pool(ctx: Any) -> _Pool:
        return _Pool()

    async def fake_run(conn: Any, client: Any, **kwargs: Any) -> dict[str, Any]:
        seen.update(conn=conn, run_client=client, **kwargs)
        return {"status": "completed"}

    async def fake_upkeep(conn: Any) -> dict[str, Any]:
        seen["upkeep_conn"] = conn
        return {"status": "upkeep", "rescrubbed": 3, "orphaned_deleted": 0}

    monkeypatch.setattr(job, "_rollups_enabled", lambda: True)
    monkeypatch.setattr(job, "get_settings", lambda: _settings())
    monkeypatch.setattr(job, "digest_client_from_settings", lambda _s: seen["client"])
    monkeypatch.setattr(job, "_resolve_telemetry_pool", fake_pool)
    monkeypatch.setattr(job, "run_incremental", fake_run)
    monkeypatch.setattr(job, "run_upkeep", fake_upkeep)
    return seen


async def test_disabled_without_the_rollups_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(job, "_rollups_enabled", lambda: False)
    assert await job.process_session_digests({}) == {"status": "disabled"}


async def test_force_does_not_bypass_the_spend_flag(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(job, "get_settings", lambda: _settings(TELEMETRY_DIGESTS_ENABLED=False))
    got = await job.process_session_digests({}, force=True)
    assert got["status"] == "disabled" and got["reason"] == "digests_disabled"
    # No model run — but the free upkeep (re-scrub after a redaction bump) did.
    assert "conn" not in wired and "run_client" not in wired
    assert wired["upkeep_conn"] == "conn"
    assert got["upkeep"]["rescrubbed"] == 3


async def test_unconfigured_gateway_still_runs_the_upkeep(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(job, "digest_client_from_settings", lambda _s: None)
    got = await job.process_session_digests({})
    assert got["status"] == "disabled" and got["reason"] == "gateway_unconfigured"
    assert got["upkeep"]["status"] == "upkeep" and "run_client" not in wired


async def test_disabled_without_a_pool_says_both(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def none_pool(ctx: Any) -> None:
        return None

    monkeypatch.setattr(job, "get_settings", lambda: _settings(TELEMETRY_DIGESTS_ENABLED=False))
    monkeypatch.setattr(job, "_resolve_telemetry_pool", none_pool)
    got = await job.process_session_digests({})
    assert got == {
        "status": "unavailable",
        "reason": "telemetry_pool_missing",
        "generation": "digests_disabled",
    }


async def test_runs_with_the_settings_and_closes_the_client(wired: dict[str, Any]) -> None:
    assert await job.process_session_digests({}, max_digests=5) == {"status": "completed"}
    assert wired["conn"] == "conn"
    assert wired["run_client"] is wired["client"]
    assert (wired["idle_minutes"], wired["budget_tokens"], wired["max_digests"]) == (120, 1000, 5)
    assert wired["client"].closed


async def test_missing_pool_still_closes_the_client(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def none_pool(ctx: Any) -> None:
        return None

    monkeypatch.setattr(job, "_resolve_telemetry_pool", none_pool)
    got = await job.process_session_digests({})
    assert got["status"] == "unavailable"
    assert wired["client"].closed


def test_cron_registered_at_minute_7_with_room_for_a_batch() -> None:
    crons = [
        c
        for c in WorkerSettings.cron_jobs
        if getattr(c.coroutine, "__name__", "") == "process_session_digests"
    ]
    assert len(crons) == 1
    assert crons[0].minute == {7} and crons[0].max_tries == 1
    # A batch that starts just before the budget runs out finishes (every
    # call at its full retry span plus the schemaless attempt, each capped by
    # the client) before arq cancels the job. The bound is the one the client
    # enforces (tests/test_telemetry_gateway_chat.py pins each part of it).
    assert worst_call_seconds() == WORST_CALL_SECONDS
    assert crons[0].timeout_s - INCREMENTAL_BUDGET_SECONDS >= WORST_CALL_SECONDS + 30
    hourly = [
        next(iter(c.minute))
        for c in WorkerSettings.cron_jobs
        if getattr(c, "hour", None) is None and c.minute is not None and len(c.minute) == 1
    ]
    assert hourly.count(7) == 1
