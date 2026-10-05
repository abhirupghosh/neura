"""Unit tests for the hourly jev repository-attribution arq job (telemetry migration 028)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

import neura.queue.jobs.repo_inference as job
from neura.queue.worker import WorkerSettings
from neura.telemetry.repo_attribution_derivation import INCREMENTAL_BUDGET_SECONDS


class _Pool:
    def __init__(self) -> None:
        self.pool = SimpleNamespace(acquire=self._acquire)

    @asynccontextmanager
    async def _acquire(self):
        yield "conn"


class _Client:
    closed = False

    async def aclose(self) -> None:
        self.closed = True


def _settings(**kw: Any) -> SimpleNamespace:
    base = {
        "TELEMETRY_REPO_INFERENCE_ENABLED": True,
        "TELEMETRY_REPO_INFERENCE_IDLE_MINUTES": 120,
        "TELEMETRY_REPO_INFERENCE_DAILY_TOKEN_BUDGET": 1000,
        "TELEMETRY_REPO_INFERENCE_MAX_FAMILIES": 50,
        "AI_GATEWAY_API_KEY": "k",
        "JEV_MODEL": "typesafe-ai/jev",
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
        return {"status": "upkeep", "confidence_cleared": 2, "orphaned_deleted": 0}

    monkeypatch.setattr(job, "_rollups_enabled", lambda: True)
    monkeypatch.setattr(job, "get_settings", lambda: _settings())
    monkeypatch.setattr(job, "repo_inference_client", lambda _s: seen["client"])
    monkeypatch.setattr(job, "_resolve_telemetry_pool", fake_pool)
    monkeypatch.setattr(job, "run_incremental", fake_run)
    monkeypatch.setattr(job, "run_upkeep", fake_upkeep)
    return seen


async def test_disabled_without_the_rollups_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(job, "_rollups_enabled", lambda: False)
    assert await job.process_repo_inference({}) == {"status": "disabled"}


async def test_force_does_not_bypass_the_spend_flag(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        job, "get_settings", lambda: _settings(TELEMETRY_REPO_INFERENCE_ENABLED=False)
    )
    got = await job.process_repo_inference({}, force=True)
    assert got["status"] == "disabled" and got["reason"] == "repo_inference_disabled"
    assert "run_client" not in wired and wired["upkeep_conn"] == "conn"
    assert got["upkeep"]["confidence_cleared"] == 2


async def test_unconfigured_gateway_still_runs_the_upkeep(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(job, "repo_inference_client", lambda _s: None)
    got = await job.process_repo_inference({})
    assert got["status"] == "disabled" and got["reason"] == "gateway_unconfigured"
    assert got["upkeep"]["status"] == "upkeep"


async def test_runs_with_the_settings_and_closes_the_client(wired: dict[str, Any]) -> None:
    assert await job.process_repo_inference({}) == {"status": "completed"}
    assert wired["run_client"] is wired["client"]
    assert (wired["idle_minutes"], wired["budget_tokens"], wired["max_families"]) == (120, 1000, 50)
    assert wired["client"].closed
    assert await job.process_repo_inference({}, max_families=5) == {"status": "completed"}
    assert wired["max_families"] == 5


async def test_missing_pool_says_both_and_closes_the_client(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def none_pool(ctx: Any) -> None:
        return None

    monkeypatch.setattr(job, "_resolve_telemetry_pool", none_pool)
    assert (await job.process_repo_inference({}))["status"] == "unavailable"
    assert wired["client"].closed
    monkeypatch.setattr(
        job, "get_settings", lambda: _settings(TELEMETRY_REPO_INFERENCE_ENABLED=False)
    )
    assert await job.process_repo_inference({}) == {
        "status": "unavailable",
        "reason": "telemetry_pool_missing",
        "inference": "repo_inference_disabled",
    }


def test_client_needs_the_flag_and_the_key() -> None:
    assert job.repo_inference_client(_settings(TELEMETRY_REPO_INFERENCE_ENABLED=False)) is None
    assert job.repo_inference_client(_settings(AI_GATEWAY_API_KEY="")) is None
    assert job.repo_inference_client(_settings()) is not None


def test_cron_registered_at_minute_12_alone() -> None:
    crons = [
        c
        for c in WorkerSettings.cron_jobs
        if getattr(c.coroutine, "__name__", "") == "process_repo_inference"
    ]
    assert len(crons) == 1
    assert crons[0].minute == {12} and crons[0].max_tries == 1
    # One batch (each call ≤ 4 attempts × 30 s plus backoff) fits after the budget.
    assert crons[0].timeout_s - INCREMENTAL_BUDGET_SECONDS >= 4 * 30 + 15
    hourly = [
        next(iter(c.minute))
        for c in WorkerSettings.cron_jobs
        if getattr(c, "hour", None) is None and c.minute is not None and len(c.minute) == 1
    ]
    assert hourly.count(12) == 1
