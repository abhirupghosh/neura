"""Tests for org-brain cron harness primitives."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from neura.crons.harness import (
    CronCheckpoint,
    CronHarness,
    CronJobResult,
    CronRunContext,
    CronRunStatus,
    InMemoryCronStateStore,
)


@dataclass
class RecordingJob:
    name: str = "recording"
    default_budget: int = 2
    lease_ttl_seconds: int = 60
    processed: int = 3
    fail: bool = False
    news_count: int = 0

    async def run(self, context: CronRunContext) -> CronJobResult:
        processed = 0
        for index in range(self.processed):
            if not context.consume_budget():
                break
            await context.claim_idempotency_key(f"item:{index}")
            processed += 1
        if self.fail:
            raise RuntimeError("boom")
        return CronJobResult(
            processed=processed,
            news_count=self.news_count,
            checkpoint=CronCheckpoint(cursor=f"cursor-{processed}"),
        )


class QuietPolicy:
    async def is_quiet_hours(self, *, tenant_id: str, user_id: str, now: datetime) -> bool:
        del tenant_id, user_id, now
        return True


async def test_harness_leases_respects_budget_checkpoints_and_releases() -> None:
    state = InMemoryCronStateStore()
    harness = CronHarness(state, worker_id="worker-1")

    result = await harness.run_once(
        RecordingJob(),
        now=datetime(2026, 5, 10, tzinfo=UTC),
    )

    assert result.status == CronRunStatus.COMPLETED
    assert result.lease_acquired is True
    assert result.processed == 2
    assert result.budget_consumed == 2
    assert result.budget_exhausted is True
    assert result.checkpoint == CronCheckpoint(cursor="cursor-2")
    assert state.released[0].worker_id == "worker-1"
    assert await state.get_checkpoint(job_name="recording", tenant_id="platform") == (
        CronCheckpoint(cursor="cursor-2")
    )


async def test_harness_uses_idempotency_keys_to_avoid_duplicates() -> None:
    state = InMemoryCronStateStore()
    harness = CronHarness(state)

    first = await harness.run_once(RecordingJob(processed=1), now=datetime(2026, 5, 10, tzinfo=UTC))
    second = await harness.run_once(
        RecordingJob(processed=1),
        now=datetime(2026, 5, 10, 0, 1, tzinfo=UTC),
    )

    assert first.status == CronRunStatus.COMPLETED
    assert second.status == CronRunStatus.COMPLETED
    assert len(state.idempotency_keys) == 1


async def test_harness_reports_lease_unavailable() -> None:
    state = InMemoryCronStateStore()
    harness = CronHarness(state)
    job = RecordingJob(processed=0)
    now = datetime(2026, 5, 10, tzinfo=UTC)

    lease = await state.acquire_lease(
        job_name=job.name,
        tenant_id="platform",
        worker_id="other",
        lease_ttl_seconds=60,
        now=now,
    )
    result = await harness.run_once(job, now=now)

    assert lease is not None
    assert result.status == CronRunStatus.LEASE_UNAVAILABLE
    assert result.lease_acquired is False


async def test_harness_fails_and_releases_lease_predictably() -> None:
    state = InMemoryCronStateStore()
    harness = CronHarness(state)

    result = await harness.run_once(
        RecordingJob(fail=True),
        now=datetime(2026, 5, 10, tzinfo=UTC),
    )

    assert result.status == CronRunStatus.FAILED
    assert result.error_message == "boom"
    assert len(state.failed) == 1
    assert state.leases == {}


async def test_harness_skips_user_specific_notifications_during_quiet_hours() -> None:
    state = InMemoryCronStateStore()
    harness = CronHarness(state, quiet_hours_policy=QuietPolicy())

    result = await harness.run_once(
        RecordingJob(),
        notification_user_id="u1",
        now=datetime(2026, 5, 10, tzinfo=UTC),
    )

    assert result.status == CronRunStatus.SKIPPED_QUIET_HOURS
    assert result.notifications_suppressed is True
    assert state.released == []


async def test_harness_is_silent_on_no_news() -> None:
    state = InMemoryCronStateStore()
    harness = CronHarness(state)

    result = await harness.run_once(
        RecordingJob(processed=0, news_count=0),
        now=datetime(2026, 5, 10, tzinfo=UTC),
    )

    assert result.status == CronRunStatus.COMPLETED
    assert result.notifications_suppressed is True
