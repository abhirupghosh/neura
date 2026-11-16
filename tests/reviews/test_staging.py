"""Staging ensemble rollout (LIVE-CONTRACT A4, owner decisions of 2026-11-14), over fakes."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from neura.db.models.review import NewReviewJob
from neura.reviews import staging
from neura.reviews.worker import ReviewWorker
from tests.reviews.fakes import FakeJobsRepo
from tests.reviews.helpers import review_doc

pytest.importorskip("neura_review.packer.review_policy")

REPO = "abhirupghosh/platform"
BASE = "b" * 40
PATH = "apps/api/src/app/workers/temporal/__init__.py"
ENSEMBLE_SANDBOX = {
    "ensemble": {
        "spec": {"name": "e3-staging"},
        "generation_s": 1200.0,
        "gate_s": 400.0,
        "stats": {"posted": 2, "summary_only": 0},
        "cost": {"cli_runs": 7, "primary": {"input_tokens": 90_000, "cache_write_tokens": None}},
    }
}
ENSEMBLE_USAGE = SimpleNamespace(
    input_tokens=1_300_000,
    output_tokens=160_000,
    cache_write_tokens=0,
    cache_read_tokens=10_000_000,
    turns=10,
    cost_usd=None,
)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in (
        "REVIEW_STAGING_ENSEMBLE",
        "REVIEW_ENSEMBLE_BASES",
        "REVIEW_STAGING_DAILY_TOKENS",
        "REVIEW_STAGING_MAX_CONCURRENT",
        "REVIEW_POSTING",
    ):
        monkeypatch.delenv(name, raising=False)


# ----------------------------------------------------------------- fakes


class Poster:
    """Like ``ReviewPoster.publish_review``: a posted run gets ``posted_at`` and no post error."""

    def __init__(self) -> None:
        self.published: list[str] = []
        self.checks: list[tuple[str, str, str | None]] = []
        self.jobs: FakeJobsRepo | None = None

    async def publish_review(self, run_id):
        self.published.append(run_id)
        if self.jobs is not None:
            self.jobs.post_errors.pop(run_id, None)
            if run_id in self.jobs.runs:
                self.jobs.runs[run_id]["posted_at"] = datetime.now(UTC)

    async def set_check(self, run_id, state, conclusion):
        self.checks.append((run_id, state, conclusion))
        return 1


class ReviewRepo:
    """Ingests into ``jobs.runs`` too, so ``held_runs`` sees ingested runs."""

    def __init__(self, jobs: FakeJobsRepo) -> None:
        self.jobs = jobs
        self.docs: dict[str, dict[str, Any]] = {}

    async def list_findings(self, *, repo, pr_number, tenant_id):
        return []

    async def ingest_run(self, run, findings, *, tenant_id):
        rid = f"ingested-{len(self.docs) + 1}"
        self.docs[rid] = run.review_doc
        self.jobs.runs[rid] = {
            "id": rid,
            "repo": REPO,
            "pr_number": run.pr_number,
            "head_sha": run.head_sha,
            "base_sha": run.base_sha,
            "status": run.status,
        }
        return SimpleNamespace(run={"id": rid}, created=True)

    async def get_review_doc(self, run_id, *, tenant_id=""):
        return self.docs.get(run_id)

    async def set_pr_base_ref(
        self, repo, pr_number, base_ref, *, at=None, only_null=False, tenant_id=""
    ):
        return await self.jobs.set_pr_base_ref(
            repo, pr_number, base_ref, at=at, only_null=only_null
        )


class Runner:
    def __init__(self, *, base_ref="staging", mirror: Path | None = None) -> None:
        self.base_ref = base_ref
        self.mirror = mirror
        self.prepared: list[dict[str, Any]] = []
        self.base_lookups = 0
        self.docs: dict[str, dict[str, Any]] = {}
        self.sandboxes: dict[str, dict[str, Any]] = {}
        self.usage: dict[str, Any] = {}
        self.on_run = None
        self.fail_heads: set[str] = set()
        self.session: dict[str, Any] | None = None

    async def pr_base_ref(self, installation_id, repo, pr_number):
        from neura.reviews.runner_bridge import BaseRefLookup

        self.base_lookups += 1
        if self.base_ref is None:
            return BaseRefLookup(None, 403, "non_200")
        return BaseRefLookup(self.base_ref, 200)

    async def prepare_review(self, **kw):
        self.prepared.append(kw)
        return SimpleNamespace(
            job=SimpleNamespace(mirror=self.mirror, head_sha=kw["head_sha"]),
            reviewer="codex",
            choice=None,
            cleanup=lambda: None,
        )

    async def run_review(self, prepared, *, labels):
        head = prepared.job.head_sha
        if self.on_run is not None:
            await self.on_run(head)
        if head in self.fail_heads:
            raise RuntimeError("sandbox error")
        return SimpleNamespace(
            status="completed",
            review=self.docs[head],
            usage=self.usage.get(head)
            or SimpleNamespace(
                input_tokens=1000,
                output_tokens=100,
                cache_write_tokens=0,
                cache_read_tokens=0,
                turns=2,
                cost_usd=None,
            ),
            session=self.session,
            sandbox=self.sandboxes.get(head, {}),
        )


async def _queue(
    jobs: FakeJobsRepo, run_id: str, head: str, *, mode="full", trigger="opened", base_ref=None
):
    jobs.runs[run_id] = {
        "base_ref": base_ref,
        "id": run_id,
        "repo": REPO,
        "pr_number": 1,
        "head_sha": head,
        "base_sha": BASE,
        "status": "queued",
        "status_reason": None,
        "trigger": trigger,
        "mode": mode,
        "github_installation_id": 130437722,
    }
    result = await jobs.enqueue(
        NewReviewJob(
            kind="review",
            repo=REPO,
            pr_number=1,
            head_sha=head,
            run_id=run_id,
            dedupe_key=f"review:{REPO}#1@{head}",
        )
    )
    return result.job


def _worker(jobs, runner, poster=None) -> ReviewWorker:
    poster = poster or Poster()
    poster.jobs = jobs
    return ReviewWorker(
        jobs_repo=jobs,
        review_repo=ReviewRepo(jobs),
        sessions=None,
        poster=poster,
        runner=runner,
        heartbeat_s=60,
    )


def _ctx(jobs, job, runner, *, now=None):
    return SimpleNamespace(
        job=job,
        jobs_repo=jobs,
        runner=runner,
        installation_id=1,
        tenant_id="platform",
        worker_id="w",
        now=now or datetime.now(UTC),
        review_repo=ReviewRepo(jobs),
    )


# ----------------------------------------------------------------- planning


@pytest.mark.asyncio
async def test_first_review_of_a_staging_pr_runs_the_ensemble_and_records_it() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    job = await _queue(jobs, "run-1", "a" * 40)
    job["status"] = "running"
    plan = await staging.plan_review(_ctx(jobs, job, runner))
    assert plan.policy is not None and plan.policy.id == "e3-staging-v1"
    assert plan.pin is not None and plan.pin.record() == {
        "agent": "codex",
        "model": "gpt-6.1-sol",
        "effort": "high",
    }
    assert job["result"]["review_policy"] == "e3-staging-v1"
    assert job["result"]["base_ref"] == "staging"


@pytest.mark.asyncio
async def test_other_bases_and_the_kill_switch_get_todays_review(monkeypatch) -> None:
    jobs = FakeJobsRepo()
    job = await _queue(jobs, "run-1", "a" * 40)
    job["status"] = "running"
    assert (await staging.plan_review(_ctx(jobs, job, Runner(base_ref="main")))).policy is None
    monkeypatch.setenv("REVIEW_STAGING_ENSEMBLE", "off")
    runner = Runner()
    plan = await staging.plan_review(_ctx(jobs, job, runner))
    assert plan.policy is None and plan.pin is None and runner.base_lookups == 0
    assert "review_policy" not in (job.get("result") or {})


@pytest.mark.asyncio
async def test_the_ensemble_runs_once_per_pr_and_later_reviews_keep_the_pin() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    first = await _queue(jobs, "run-1", "a" * 40, base_ref="staging")
    first.update(status="succeeded", result={"review_policy": "e3-staging-v1", "run_id": "x"})
    later = await _queue(jobs, "run-2", "c" * 40, mode="incremental", trigger="synchronize")
    later["status"] = "running"
    plan = await staging.plan_review(_ctx(jobs, later, runner))
    assert plan.policy is None and plan.pin is not None and plan.pin.agent == "codex"
    assert runner.base_lookups == 0  # intake recorded the base: GitHub is not asked
    assert plan.note["staging"] == "pinned_after_ensemble"


@pytest.mark.asyncio
async def test_a_pr_already_reviewed_without_an_ensemble_keeps_todays_review() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    first = await _queue(jobs, "run-1", "a" * 40)
    first.update(status="succeeded", result={"run_id": "x"})
    later = await _queue(jobs, "run-2", "c" * 40, mode="incremental")
    later["status"] = "running"
    plan = await staging.plan_review(_ctx(jobs, later, runner))
    assert plan.policy is None and plan.pin is None


@pytest.mark.asyncio
async def test_a_spent_daily_budget_falls_back_to_todays_review() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    jobs.extra_ensemble_tokens = 440_000_000  # + 12M reserved for this one > 450M
    job = await _queue(jobs, "run-1", "a" * 40)
    job["status"] = "running"
    plan = await staging.plan_review(_ctx(jobs, job, runner))
    assert plan.policy is None and plan.pin is None
    assert plan.note["staging"] == "daily_budget_spent"
    assert "review_policy" not in (job.get("result") or {})


@pytest.mark.asyncio
async def test_over_the_concurrency_limit_defers_then_falls_back_after_the_wait() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    for n in range(2):
        other = await _queue(jobs, f"other-{n}", str(n) * 40)
        other.update(pr_number=100 + n, status="running", result={"review_policy": "e3-staging-v1"})
    job = await _queue(jobs, "run-1", "a" * 40)
    job["status"] = "running"
    plan = await staging.plan_review(_ctx(jobs, job, runner))
    assert plan.defer == "staging_concurrency" and plan.defer_s == 120
    late = datetime.now(UTC) + timedelta(hours=2)
    plan = await staging.plan_review(_ctx(jobs, job, runner, now=late))
    assert plan.defer is None and plan.policy is None
    assert plan.note["staging"] == "concurrency_wait_exceeded"


@pytest.mark.asyncio
async def test_a_retried_ensemble_attempt_keeps_its_decision_without_new_budget() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    jobs.extra_ensemble_tokens = 10**12
    job = await _queue(jobs, "run-1", "a" * 40)
    job.update(status="running", result={"review_policy": "e3-staging-v1"})
    plan = await staging.plan_review(_ctx(jobs, job, runner))
    assert plan.policy is not None and plan.note["staging"] == "ensemble_retry"


@pytest.mark.asyncio
async def test_replies_keep_the_pin_only_after_an_ensemble() -> None:
    jobs = FakeJobsRepo()
    job = await _queue(jobs, "run-1", "a" * 40)
    ctx = SimpleNamespace(job=job, jobs_repo=jobs, tenant_id="platform")
    assert await staging.reply_pin(ctx) is None
    job["result"] = {"review_policy": "e3-staging-v1"}
    pin = await staging.reply_pin(ctx)
    assert pin is not None and (pin.agent, pin.model, pin.effort) == (
        "codex",
        "gpt-6.1-sol",
        "high",
    )
    assert await staging.reply_pin(SimpleNamespace(job=job, jobs_repo=None, tenant_id="")) is None


# ----------------------------------------------------------------- worker and handler


@pytest.mark.asyncio
async def test_deferred_job_goes_back_to_pending_without_spending_an_attempt() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    for n in range(2):
        other = await _queue(jobs, f"other-{n}", str(n) * 40)
        other.update(pr_number=100 + n, status="running", result={"review_policy": "e3-staging-v1"})
    job = await _queue(jobs, "run-1", "a" * 40)
    poster = Poster()
    worker = _worker(jobs, runner, poster)
    job.update(status="claimed", attempts=1)
    result = await worker.run_job(job)
    assert result.status == "deferred"
    assert job["status"] == "pending" and job["attempts"] == 0 and job["deferred_s"] == 120
    assert runner.prepared == [] and poster.published == []


@pytest.mark.asyncio
async def test_ensemble_review_gets_the_policy_hour_and_run_scaled_caps() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    head = "a" * 40
    runner.docs[head] = review_doc(head_sha=head, number=1, run_id="run-a")
    runner.sandboxes[head] = ENSEMBLE_SANDBOX
    runner.usage[head] = ENSEMBLE_USAGE
    await _queue(jobs, "run-1", head)
    poster = Poster()
    result = await _worker(jobs, runner, poster).poll_once()
    assert result.status == "succeeded", result
    kw = runner.prepared[0]
    assert kw["policy"].id == "e3-staging-v1" and kw["time_s"] == 3600
    assert kw["reviewer_pin"].agent == "codex"
    job = jobs.jobs[0]
    assert job["result"]["review_policy"] == "e3-staging-v1"
    assert job["result"]["policy_applied"] is True
    assert job["result"]["ensemble"]["cli_runs"] == 7
    assert poster.published == ["ingested-1"]


@pytest.mark.asyncio
async def test_a_launcher_without_ensemble_support_is_flagged() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    head = "a" * 40
    runner.docs[head] = review_doc(head_sha=head, number=1, run_id="run-a")
    await _queue(jobs, "run-1", head)
    result = await _worker(jobs, runner).poll_once()
    assert result.status == "succeeded"
    assert jobs.jobs[0]["result"]["policy_applied"] is False


@pytest.mark.asyncio
async def test_an_ensemble_that_fails_still_counts_as_the_prs_ensemble() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    head = "a" * 40
    runner.fail_heads.add(head)
    await _queue(jobs, "run-1", head)
    result = await _worker(jobs, runner).poll_once()
    assert result.status == "failed"
    assert jobs.jobs[0]["result"]["review_policy"] == "e3-staging-v1"
    history = await jobs.ensemble_history(REPO, 1)
    assert history["ensembles"] == 1


# ----------------------------------------------------------------- hold and combine


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return out.stdout.strip()


def _source(n: int) -> list[str]:
    lines = [f"# line {i}" for i in range(1, n + 1)]
    lines[40] = "    redis_url = config.services.cache"
    lines[43:46] = ["    try:", "        client.ping()", "    except Exception: pass"]
    return lines


@pytest.fixture
def pushed_repo(tmp_path: Path) -> tuple[Path, str, str]:
    """Head A (the ensemble's) and head B: two lines added at the top, line 45 changed."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    target = repo / PATH
    target.parent.mkdir(parents=True)
    target.write_text("\n".join(_source(80)) + "\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "A")
    a = _git(repo, "rev-parse", "HEAD")
    lines = _source(80)
    lines[44] = "        client.ping(timeout=1)"
    target.write_text("\n".join(["import os", "import sys", *lines]) + "\n")
    _git(repo, "commit", "-q", "-am", "B")
    b = _git(repo, "rev-parse", "HEAD")
    return repo, a, b


async def _push_during_ensemble(pushed_repo, *, fail_follow_up=False):
    repo, a, b = pushed_repo
    jobs, runner, poster = FakeJobsRepo(), Runner(mirror=repo), Poster()
    runner.docs[a] = review_doc(head_sha=a, number=1, run_id="run-a")
    runner.sandboxes[a] = ENSEMBLE_SANDBOX
    runner.usage[a] = ENSEMBLE_USAGE
    runner.docs[b] = review_doc(head_sha=b, number=1, run_id="run-b", findings=[])
    if fail_follow_up:
        runner.fail_heads.add(b)

    async def push(head):
        if head == a:  # the push lands while the ensemble runs
            await _queue(jobs, "run-2", b, mode="incremental", trigger="synchronize")

    runner.on_run = push
    await _queue(jobs, "run-1", a)
    worker = _worker(jobs, runner, poster)
    return worker, jobs, runner, poster, a, b


@pytest.mark.asyncio
async def test_push_during_the_ensemble_holds_it_then_posts_one_combined_result(
    pushed_repo,
) -> None:
    worker, jobs, runner, poster, a, b = await _push_during_ensemble(pushed_repo)

    first = await worker.poll_once()
    assert first.status == "succeeded" and first.result["staging_post"] == "held"
    assert poster.published == []  # nothing posted while the newer push waits
    assert jobs.post_errors["ingested-1"]["reason"] == "held_for_newer_head"
    assert jobs.post_errors["ingested-1"]["newer_head"] == b
    assert ("ingested-1", "completed", "neutral") in poster.checks

    second = await worker.poll_once()
    assert second.status == "succeeded", second
    follow_up = runner.prepared[1]
    assert "policy" not in follow_up  # today's incremental review, not a second ensemble
    assert follow_up["reviewer_pin"].agent == "codex"  # the ensemble's session continues
    assert follow_up["since_sha"] == a and follow_up["extra_refs"] == [a]

    combined_id = second.result["combined_run_id"]
    assert poster.published == [combined_id]  # one post, on the newest head
    combined = worker.review_repo.docs[combined_id]
    assert combined["head_sha"] == b and combined["run_id"] == "run-b.combined"
    (carried,) = combined["findings"]
    assert carried["anchor"]["start_line"] == 43  # shifted by the two added lines
    assert second.result["carried"] == 1
    assert [d["reason"] for d in second.result["dropped"]] == ["code_changed"]
    assert "code changed" in combined["summary"]
    assert jobs.post_errors["ingested-1"] == {"reason": "combined_into", "run_id": combined_id}
    assert jobs.post_errors["ingested-2"] == {"reason": "combined_into", "run_id": combined_id}
    assert await jobs.held_runs(REPO, 1) == []


@pytest.mark.asyncio
async def test_a_failed_follow_up_posts_the_held_ensemble_as_it_is(pushed_repo) -> None:
    worker, jobs, runner, poster, a, b = await _push_during_ensemble(
        pushed_repo, fail_follow_up=True
    )
    assert (await worker.poll_once()).result["staging_post"] == "held"
    second = await worker.poll_once()
    assert second.status == "failed"
    assert poster.published == ["ingested-1"]  # today's behavior: the ensemble at its own head


@pytest.mark.asyncio
async def test_a_follow_up_that_goes_stale_is_held_too(pushed_repo) -> None:
    worker, jobs, runner, poster, a, b = await _push_during_ensemble(pushed_repo)
    c = "c" * 40
    runner.docs[c] = review_doc(head_sha=c, number=1, run_id="run-c", findings=[])

    async def push(head):
        if head == a:
            await _queue(jobs, "run-2", b, mode="incremental", trigger="synchronize")
        elif head == b:
            await _queue(jobs, "run-3", c, mode="incremental", trigger="synchronize")

    runner.on_run = push
    await worker.poll_once()
    second = await worker.poll_once()
    assert second.result["staging_post"] == "held" and poster.published == []
    assert {r["id"] for r in await jobs.held_runs(REPO, 1)} == {"ingested-1", "ingested-2"}
    assert runner.prepared[1]["since_sha"] == a
    third = await worker.poll_once()
    # Head C is not in the mirror, so the held runs cannot be diffed: they are posted as they
    # are and C's own review is posted, rather than carrying unverified anchors forward.
    assert third.status == "succeeded"
    assert poster.published == ["ingested-1", "ingested-2", "ingested-3"]
    assert runner.prepared[2]["since_sha"] == b


@pytest.mark.asyncio
async def test_no_newer_push_posts_the_ensemble_directly(pushed_repo) -> None:
    repo, a, _ = pushed_repo
    jobs, runner, poster = FakeJobsRepo(), Runner(mirror=repo), Poster()
    runner.docs[a] = review_doc(head_sha=a, number=1, run_id="run-a")
    runner.sandboxes[a] = ENSEMBLE_SANDBOX
    await _queue(jobs, "run-1", a)
    result = await _worker(jobs, runner, poster).poll_once()
    assert result.status == "succeeded" and "staging_post" not in result.result
    assert poster.published == ["ingested-1"]


@pytest.mark.asyncio
async def test_a_chain_of_pushes_ends_in_one_combined_post_on_the_newest_head(
    pushed_repo,
) -> None:
    repo, a, b = pushed_repo
    target = repo / PATH
    target.write_text("# header\n" + target.read_text())
    _git(repo, "commit", "-q", "-am", "C")
    c = _git(repo, "rev-parse", "HEAD")
    worker, jobs, runner, poster, a, b = await _push_during_ensemble(pushed_repo)
    runner.docs[c] = review_doc(head_sha=c, number=1, run_id="run-c", findings=[])

    async def push(head):
        if head == a:
            await _queue(jobs, "run-2", b, mode="incremental", trigger="synchronize")
        elif head == b:
            await _queue(jobs, "run-3", c, mode="incremental", trigger="synchronize")

    runner.on_run = push
    await worker.poll_once()
    await worker.poll_once()
    third = await worker.poll_once()
    combined_id = third.result["combined_run_id"]
    assert poster.published == [combined_id]
    assert third.result["combined_from"] == ["ingested-1", "ingested-2"]
    (carried,) = worker.review_repo.docs[combined_id]["findings"]
    assert carried["anchor"]["start_line"] == 44 and carried["anchor"]["path"] == PATH
    assert worker.review_repo.docs[combined_id]["head_sha"] == c


# ----------------------------------------------------------------- review fixes (ce-code-review)


@pytest.mark.asyncio
async def test_a_combine_error_posts_the_held_run_first_and_the_newest_run_last(
    pushed_repo, monkeypatch
) -> None:
    worker, jobs, runner, poster, a, b = await _push_during_ensemble(pushed_repo)
    assert (await worker.poll_once()).result["staging_post"] == "held"

    async def broken(*args, **kwargs):
        raise TimeoutError("git show timed out")

    monkeypatch.setattr(staging, "combine", broken)
    second = await worker.poll_once()
    assert second.status == "succeeded" and second.result["staging_post"] == "released"
    assert poster.published == ["ingested-1", "ingested-2"]  # newest head posts last
    assert await jobs.held_runs(REPO, 1) == []


@pytest.mark.asyncio
async def test_a_held_run_without_a_document_is_not_left_held(pushed_repo) -> None:
    worker, jobs, runner, poster, a, b = await _push_during_ensemble(pushed_repo)
    await worker.poll_once()
    worker.review_repo.docs["ingested-1"] = None  # the stored document is gone
    second = await worker.poll_once()
    assert jobs.post_errors["ingested-1"] == {"reason": "held_without_document"}
    assert second.result["staging_post"] == "released"
    assert poster.published == ["ingested-2"]


@pytest.mark.asyncio
async def test_a_failed_deferral_leaves_the_job_to_its_lease() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    for n in range(2):
        other = await _queue(jobs, f"other-{n}", str(n) * 40)
        other.update(pr_number=100 + n, status="running", result={"review_policy": "e3-staging-v1"})
    job = await _queue(jobs, "run-1", "a" * 40)

    async def broken_defer(*args, **kwargs):
        raise ConnectionError("db blip")

    jobs.defer = broken_defer
    job.update(status="claimed", attempts=1)
    result = await _worker(jobs, runner).run_job(job)
    assert result.status == "deferred"
    assert job["status"] == "running"  # not finished: the lease expires and it is retried

    async def not_ours(*args, **kwargs):
        return False

    jobs.defer = not_ours
    again = await _queue(jobs, "run-9", "9" * 40)
    again.update(pr_number=9, status="claimed", attempts=1)
    await _worker(jobs, runner).run_job(again)
    assert again["status"] == "skipped"  # the job was taken away: end it


@pytest.mark.asyncio
async def test_finished_ensembles_without_usage_count_at_the_estimate() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    crashed = await _queue(jobs, "crashed", "c" * 40)
    crashed.update(pr_number=50, status="failed", usage=None, result={"review_policy": "x"})
    jobs.extra_ensemble_tokens = 430_000_000  # + 12M (crashed) + 12M (this one) > 450M
    job = await _queue(jobs, "run-1", "a" * 40)
    job["status"] = "running"
    plan = await staging.plan_review(_ctx(jobs, job, runner))
    assert plan.policy is None and plan.note["staging"] == "daily_budget_spent"
    crashed["usage"] = {"tokens_in": 1, "tokens_out": 1, "cache_read_tokens": 0}
    plan = await staging.plan_review(_ctx(jobs, job, runner))
    assert plan.policy is not None


@pytest.mark.asyncio
async def test_the_ensemble_session_starts_with_pass_zero_context() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    head = "a" * 40
    runner.docs[head] = review_doc(head_sha=head, number=1, run_id="run-a")
    runner.sandboxes[head] = ENSEMBLE_SANDBOX
    runner.usage[head] = ENSEMBLE_USAGE
    runner.session = {"cli_session_id": "11111111-1111-4111-8111-111111111111", "archive": b"t"}
    await _queue(jobs, "run-1", head, mode="incremental", trigger="synchronize")
    started: list[dict[str, Any]] = []

    class Sessions:
        async def active(self, repo, pr):
            raise AssertionError("an ensemble never resumes a session")

        async def start(self, **kw):
            started.append(kw)

    worker = _worker(jobs, runner)
    worker.sessions = Sessions()
    result = await worker.poll_once()
    assert result.status == "succeeded", result
    assert started[0]["context_tokens"] == 90_000  # pass 0, not the 1.3M summed over 7 runs
    assert "resume_session" not in runner.prepared[0]


@pytest.mark.asyncio
async def test_a_failure_after_the_combined_ingest_still_posts_every_run(pushed_repo) -> None:
    worker, jobs, runner, poster, a, b = await _push_during_ensemble(pushed_repo)
    await worker.poll_once()
    real_ingest = worker.review_repo.ingest_run
    calls = {"n": 0}

    async def ingest_then_fail(run, findings, *, tenant_id):
        calls["n"] += 1
        if calls["n"] == 2:  # the combined run (after the follow-up): stored, then a failure
            await real_ingest(run, findings, tenant_id=tenant_id)
            raise ConnectionError("db blip after the combined insert")
        return await real_ingest(run, findings, tenant_id=tenant_id)

    worker.review_repo.ingest_run = ingest_then_fail
    second = await worker.poll_once()
    assert second.result["staging_post"] == "released"
    assert poster.published == ["ingested-1", "ingested-2"]  # held first, newest last
    assert await jobs.held_runs(REPO, 1) == []


@pytest.mark.asyncio
async def test_a_failed_combined_mark_does_not_fail_the_post(pushed_repo) -> None:
    worker, jobs, runner, poster, a, b = await _push_during_ensemble(pushed_repo)
    await worker.poll_once()
    real = jobs.set_run_post_error

    async def flaky(run_id, error, *, tenant_id=""):
        if error.get("reason") == "combined_into":
            raise ConnectionError("db blip")
        await real(run_id, error, tenant_id=tenant_id)

    jobs.set_run_post_error = flaky
    second = await worker.poll_once()
    assert second.status == "succeeded" and second.result["staging_post"] == "combined"
    assert poster.published == [second.result["combined_run_id"]]  # posted exactly once


# ----------------------------------------------------------------- no silent skips


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        ("disabled", "disabled"),
        ("reviewed", "not_first_review"),
        ("no_policy", "policy_unavailable"),
        ("budget", "daily_budget_spent"),
        ("not_ours", "job_not_ours"),
    ],
)
async def test_every_staging_skip_is_logged_and_noted(monkeypatch, setup, reason) -> None:
    import structlog

    from neura.reviews import review_policy

    jobs, runner = FakeJobsRepo(), Runner()
    if setup == "disabled":
        monkeypatch.setenv("REVIEW_STAGING_ENSEMBLE", "off")
    if setup == "reviewed":
        first = await _queue(jobs, "run-0", "0" * 40, base_ref="staging")
        first.update(status="succeeded", result={"run_id": "x"})
    if setup == "no_policy":
        monkeypatch.setattr(review_policy, "policy_for_base_ref", lambda ref, env=None: None)
    if setup == "budget":
        jobs.extra_ensemble_tokens = 10**12
    job = await _queue(jobs, "run-1", "a" * 40, base_ref="staging")
    job["status"] = "claimed" if setup != "not_ours" else "superseded"
    with structlog.testing.capture_logs() as logs:
        plan = await staging.plan_review(_ctx(jobs, job, runner))
    assert plan.policy is None and plan.note["staging"] == reason
    assert plan.record()["staging"] == reason and plan.note["base_ref"] == "staging"
    assert any(e["event"] == "reviews.staging_skipped" and e["reason"] == reason for e in logs)
    assert runner.base_lookups == 0  # the base came from intake


@pytest.mark.asyncio
async def test_a_deferred_staging_review_records_why_it_waits() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    for n in range(2):
        other = await _queue(jobs, f"other-{n}", str(n) * 40)
        other.update(pr_number=100 + n, status="running", result={"review_policy": "e3-staging-v1"})
    job = await _queue(jobs, "run-1", "a" * 40, base_ref="staging")
    job["status"] = "claimed"
    plan = await staging.plan_review(_ctx(jobs, job, runner))
    assert plan.defer == "staging_concurrency"
    assert job["result"] == {"staging": "deferred_concurrency", "base_ref": "staging"}
    assert (await jobs.ensemble_history(REPO, 1))["ensembles"] == 0  # waiting is not starting


@pytest.mark.asyncio
async def test_an_unknown_base_is_noted_with_the_github_status() -> None:
    jobs, runner = FakeJobsRepo(), Runner(base_ref=None)  # the lookup answers 403
    job = await _queue(jobs, "run-1", "a" * 40)
    job["status"] = "claimed"
    plan = await staging.plan_review(_ctx(jobs, job, runner))
    assert plan.policy is None
    assert plan.note == {
        "staging": "base_ref_unknown",
        "base_ref_status": 403,
        "base_ref_error": "non_200",
    }


@pytest.mark.asyncio
async def test_backfill_notes_say_whether_the_write_landed(monkeypatch) -> None:
    import structlog

    jobs, runner = FakeJobsRepo(), Runner()  # GitHub answers staging
    job = await _queue(jobs, "run-1", "a" * 40)
    job["status"] = "claimed"
    ctx = _ctx(jobs, job, runner)
    plan = await staging.plan_review(ctx)
    assert plan.note["base_ref_source"] == "github" and plan.note["base_ref_backfill"] == 1

    async def broken(*args, **kwargs):
        raise ConnectionError("db blip")

    for run in jobs.runs.values():
        run["base_ref"] = None
    ctx.review_repo.set_pr_base_ref = broken
    with structlog.testing.capture_logs() as logs:
        plan = await staging.plan_review(ctx)
    assert plan.note["base_ref_backfill"] == "failed:ConnectionError"
    assert not any(e["event"] == "reviews.staging_base_ref_backfilled" for e in logs)

    jobs.runs.clear()  # a job whose PR has no run row
    ctx = _ctx(jobs, job, runner)
    plan = await staging.plan_review(ctx)
    assert plan.note["base_ref_backfill"] == 0


@pytest.mark.asyncio
async def test_no_installation_means_no_lookup_and_a_note() -> None:
    jobs, runner = FakeJobsRepo(), Runner()
    job = await _queue(jobs, "run-1", "a" * 40)
    job["status"] = "claimed"
    ctx = _ctx(jobs, job, runner)
    ctx.installation_id = None
    plan = await staging.plan_review(ctx)
    assert plan.note == {"staging": "base_ref_unknown", "base_ref_error": "no_lookup"}
    assert runner.base_lookups == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("base", ["main", None])
async def test_a_pr_that_had_its_ensemble_keeps_the_pin_whatever_its_base_now(base) -> None:
    jobs, runner = FakeJobsRepo(), Runner(base_ref=None)  # and GitHub cannot say
    first = await _queue(jobs, "run-1", "a" * 40, base_ref="staging")
    first.update(status="succeeded", result={"review_policy": "e3-staging-v1", "run_id": "x"})
    await jobs.set_pr_base_ref(REPO, 1, base) if base else None  # retargeted, or unknown
    if base is None:
        for run in jobs.runs.values():
            run["base_ref"] = None
    later = await _queue(jobs, "run-2", "c" * 40, mode="incremental", trigger="synchronize")
    later["status"] = "running"
    plan = await staging.plan_review(_ctx(jobs, later, runner))
    assert plan.policy is None and plan.pin is not None and plan.pin.agent == "codex"
    assert plan.note == {"staging": "pinned_after_ensemble"}
    assert runner.base_lookups == 0


@pytest.mark.asyncio
async def test_a_store_error_and_a_failed_lookup_are_both_noted() -> None:
    jobs, runner = FakeJobsRepo(), Runner(base_ref=None)  # the lookup answers 403

    async def no_column(*args, **kwargs):
        raise RuntimeError("no column")

    jobs.pr_base_ref = no_column
    job = await _queue(jobs, "run-1", "a" * 40)
    job["status"] = "claimed"
    plan = await staging.plan_review(_ctx(jobs, job, runner))
    assert plan.note == {
        "staging": "base_ref_unknown",
        "base_ref_status": 403,
        "base_ref_error": "non_200",
        "base_ref_store_error": "RuntimeError",
    }
