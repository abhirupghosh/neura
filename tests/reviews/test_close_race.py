"""A review that finishes after its PR closed is measured, not changed (owner decision 1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from structlog.testing import capture_logs

from neura.db.models.review import NewInboxEvent, NewReviewJob
from neura.reviews.handlers import JobResult
from neura.reviews.worker import ReviewWorker, log_review_after_close
from tests.reviews.fakes import FakeJobsRepo

REPO = "abhirupghosh/platform"
HEAD = "a" * 40
T0 = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
USAGE = {"tokens_in": 1200, "tokens_out": 300, "cache_read_tokens": 9000, "cost_usd": 0.42}


def _job(created_at: datetime = T0) -> dict:
    return {"id": "job-1", "repo": REPO, "pr_number": 7, "created_at": created_at}


async def _closed(jobs: FakeJobsRepo, at: datetime, *, merged: bool) -> None:
    row, _ = await jobs.insert_inbox(
        NewInboxEvent(
            delivery_id=f"d-{at.isoformat()}",
            kind="pr_closed",
            repo=REPO,
            pr_number=7,
            actor_login="dev",
            actor_is_bot=False,
            actor_is_pr_author=True,
            payload={"merged": merged, "head_ref": "feat/x", "base_ref": "staging"},
        )
    )
    row["created_at"] = at


def _events(logs: list[dict]) -> list[dict]:
    return [e for e in logs if e["event"] == "reviews.review_finished_after_close"]


@pytest.mark.parametrize("merged", [True, False])
async def test_logs_job_pr_merge_state_delay_and_usage(merged: bool) -> None:
    jobs = FakeJobsRepo()
    await _closed(jobs, T0 + timedelta(minutes=5), merged=merged)
    result = JobResult("succeeded", "completed", usage=USAGE)
    with capture_logs() as logs:
        await log_review_after_close(
            jobs, _job(), result, T0 + timedelta(minutes=9), tenant_id="platform"
        )
    [event] = _events(logs)
    assert event["job_id"] == "job-1"
    assert (event["repo"], event["pr"], event["merged"]) == (REPO, 7, merged)
    assert event["seconds_after_close"] == 240.0
    assert (event["tokens_in"], event["tokens_out"], event["cache_read_tokens"]) == (
        1200,
        300,
        9000,
    )
    assert event["cost_usd"] == 0.42
    assert event["job_status"] == "succeeded"


async def test_no_line_without_a_close_or_for_a_close_before_the_job() -> None:
    jobs = FakeJobsRepo()
    result = JobResult("succeeded", "completed", usage=USAGE)
    with capture_logs() as logs:
        await log_review_after_close(jobs, _job(), result, T0, tenant_id="platform")
    assert _events(logs) == []
    # Closed (and reopened) before this job existed: not a review racing a close.
    await _closed(jobs, T0 - timedelta(hours=1), merged=False)
    with capture_logs() as logs:
        await log_review_after_close(jobs, _job(), result, T0, tenant_id="platform")
    assert _events(logs) == []


async def test_a_failing_lookup_never_raises() -> None:
    class Broken(FakeJobsRepo):
        async def latest_pr_closed(self, *a, **kw):
            raise RuntimeError("db down")

    with capture_logs() as logs:
        await log_review_after_close(
            Broken(), _job(), JobResult("failed", "x"), T0, tenant_id="platform"
        )
    assert [e["event"] for e in logs] == ["reviews.close_race_log_failed"]


async def test_worker_logs_after_finishing_a_review_and_still_finishes_it() -> None:
    jobs = FakeJobsRepo()
    await jobs.enqueue(
        NewReviewJob(kind="review", repo=REPO, pr_number=7, head_sha=HEAD, dedupe_key="k")
    )
    job = jobs.jobs[0]
    job["created_at"] = T0
    await _closed(jobs, T0 + timedelta(minutes=1), merged=True)

    async def handler(ctx):
        return JobResult("succeeded", "completed", usage=USAGE)

    class Reviews:
        async def list_findings(self, **kw):
            return []

    worker = ReviewWorker(
        jobs_repo=jobs,
        review_repo=Reviews(),
        sessions=None,
        poster=None,
        resolve=lambda kind: handler,
        now=lambda: T0 + timedelta(minutes=3),
    )
    claimed = await jobs.claim(worker.worker_id)
    with capture_logs() as logs:
        await worker.run_job(claimed)
    assert jobs.jobs[0]["status"] == "succeeded"
    [event] = _events(logs)
    assert event["merged"] is True and event["seconds_after_close"] == 120.0
