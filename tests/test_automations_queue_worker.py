"""Tests for the arq queue glue around the automations primitive."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.config import get_settings
from neura.queue.manager import DEDUP_TTL_SECONDS, QueueManager
from neura.queue.worker import process_automation_run

# ---------------------------------------------------------------------------
# QueueManager.enqueue_automation_run
# ---------------------------------------------------------------------------


class TestEnqueueAutomationRun:
    @pytest.fixture
    def mock_pool(self) -> AsyncMock:
        pool = AsyncMock()
        # On the first call (no dedup hit) the cached value is None.
        pool.get = AsyncMock(return_value=None)
        pool.set = AsyncMock()
        job = MagicMock()
        job.job_id = "automation_run:run-1"
        pool.enqueue_job = AsyncMock(return_value=job)
        return pool

    async def test_enqueues_with_dedicated_dedup_key(self, mock_pool: AsyncMock) -> None:
        manager = QueueManager(pool=mock_pool)
        job_id = await manager.enqueue_automation_run("run-1")
        assert job_id == "automation_run:run-1"

        # Dedup key is set with TTL.
        set_args = mock_pool.set.call_args
        dedup_key = set_args.args[0]
        assert "automation_run_dedup:run-1" in dedup_key
        assert set_args.kwargs["px"] == DEDUP_TTL_SECONDS * 1000

        # The job name + run_id payload + _job_id are all correct.
        enqueue_args = mock_pool.enqueue_job.call_args
        assert enqueue_args.args[0] == "process_automation_run"
        assert enqueue_args.kwargs["run_id"] == "run-1"
        assert enqueue_args.kwargs["_job_id"] == "automation_run:run-1"

    async def test_dedup_hit_short_circuits(self, mock_pool: AsyncMock) -> None:
        mock_pool.get = AsyncMock(return_value=b"1")
        manager = QueueManager(pool=mock_pool)
        result = await manager.enqueue_automation_run("run-1")
        assert result == "run-1"
        # Dedup-hit path must NOT call enqueue_job.
        mock_pool.enqueue_job.assert_not_called()

    async def test_returns_job_id_string_when_job_is_none(self, mock_pool: AsyncMock) -> None:
        mock_pool.enqueue_job = AsyncMock(return_value=None)
        manager = QueueManager(pool=mock_pool)
        result = await manager.enqueue_automation_run("run-1")
        # Falls back to the synthetic job id we used as _job_id.
        assert result == "automation_run:run-1"


# ---------------------------------------------------------------------------
# process_automation_run
# ---------------------------------------------------------------------------


class TestProcessAutomationRun:
    @pytest.fixture(autouse=True)
    def _enable(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        get_settings.cache_clear()
        yield
        get_settings.cache_clear()

    async def test_no_db_pool_returns_unavailable(self) -> None:
        result = await process_automation_run({}, run_id="run-1")
        assert result == {"status": "unavailable", "reason": "db_pool_missing"}

    async def test_invokes_runner_with_run_id(self) -> None:
        from neura.automations.runner import _RunOutcome

        ctx = {"db_pool": AsyncMock(), "redis": AsyncMock()}

        mock_runner = MagicMock()
        mock_runner.execute = AsyncMock(
            return_value=_RunOutcome(
                status="succeeded",
                cost_usd=Decimal("0"),
                tokens_in=0,
                tokens_out=0,
            )
        )
        with patch(
            "neura.automations.runner.AutomationRunner",
            return_value=mock_runner,
        ):
            result = await process_automation_run(ctx, run_id="run-42")
        mock_runner.execute.assert_awaited_once_with("run-42")
        assert result["status"] == "succeeded"
        assert result["run_id"] == "run-42"

    async def test_returns_outcome_fields_on_success(self) -> None:
        from neura.automations.runner import _RunOutcome

        ctx = {"db_pool": AsyncMock()}
        mock_runner = MagicMock()
        mock_runner.execute = AsyncMock(
            return_value=_RunOutcome(
                status="succeeded_with_fallback",
                cost_usd=Decimal("0.5"),
                tokens_in=100,
                tokens_out=50,
            )
        )
        with patch(
            "neura.automations.runner.AutomationRunner",
            return_value=mock_runner,
        ):
            result = await process_automation_run(ctx, run_id="run-1")
        assert result["status"] == "succeeded_with_fallback"
        assert result["cost_usd"] == 0.5
        assert result["tokens_in"] == 100
        assert result["tokens_out"] == 50
        assert result["error"] is None

    async def test_returns_error_payload_on_failure(self) -> None:
        from neura.automations.runner import _RunOutcome

        ctx = {"db_pool": AsyncMock()}
        mock_runner = MagicMock()
        mock_runner.execute = AsyncMock(
            return_value=_RunOutcome(
                status="failed",
                cost_usd=Decimal("0"),
                tokens_in=0,
                tokens_out=0,
                error={"type": "kind_exception", "detail": "boom"},
            )
        )
        with patch(
            "neura.automations.runner.AutomationRunner",
            return_value=mock_runner,
        ):
            result = await process_automation_run(ctx, run_id="run-1")
        assert result["status"] == "failed"
        assert result["error"] == {"type": "kind_exception", "detail": "boom"}
