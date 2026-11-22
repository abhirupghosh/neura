"""The staging rollout's SQL (``review_jobs`` / ``review_runs`` / launcher requests) on Postgres.

Set ``REVIEW_TEST_DATABASE_URL`` to a Postgres DSN at Alembic head.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote, urlparse

import pytest
import pytest_asyncio

from neura.db.connection import DatabasePool
from neura.db.models.review import NewReviewJob
from neura.db.repositories.review_jobs_repo import ReviewJobsRepository
from neura.db.repositories.review_launcher_repo import ReviewLauncherRepository
from neura.db.repositories.review_repo import ReviewRepository
from neura.reviews.ingest import prepare_ingest
from tests.reviews.helpers import review_doc

_DSN = os.environ.get("REVIEW_TEST_DATABASE_URL") or None

pytestmark = [
    pytest.mark.skipif(_DSN is None, reason="needs REVIEW_TEST_DATABASE_URL at Alembic head"),
    pytest.mark.asyncio,
]

H1, H2, H3 = "1" * 40, "2" * 40, "3" * 40
POLICY = {"review_policy": "e3-staging-v1"}


@pytest_asyncio.fixture
async def db() -> AsyncIterator[DatabasePool]:
    parsed = urlparse((_DSN or "").replace("postgresql+asyncpg://", "postgresql://"))
    pool = DatabasePool(
        host=parsed.hostname or "localhost",
        port=parsed.port or 5432,
        user=unquote(parsed.username or "postgres"),
        password=unquote(parsed.password or ""),
        db=(parsed.path or "/postgres").lstrip("/"),
        minsize=1,
        maxsize=4,
    )
    await pool.connect()
    try:
        yield pool
    finally:
        await pool.disconnect()


@pytest_asyncio.fixture
async def repo_name(db: DatabasePool) -> AsyncIterator[str]:
    name = f"abhirupghosh/staging-{uuid.uuid4().hex[:12]}"
    yield name
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        await conn.execute("DELETE FROM review_launcher_requests WHERE repo = $1", name)
        await conn.execute("DELETE FROM review_jobs WHERE repo = $1", name)
        await conn.execute("DELETE FROM review_findings WHERE repo = $1", name)
        await conn.execute("DELETE FROM review_runs WHERE repo = $1", name)


async def _claimed(jobs: ReviewJobsRepository, repo: str, head: str, pr: int = 1) -> dict:
    await jobs.enqueue(
        NewReviewJob(
            kind="review",
            repo=repo,
            pr_number=pr,
            head_sha=head,
            dedupe_key=f"review:{repo}#{pr}@{head}",
        )
    )
    job = await jobs.claim("w")
    assert job is not None and job["head_sha"] == head
    assert await jobs.mark_running(job["id"], "w")
    return job


async def test_start_record_survives_finish_and_counts_once_per_pr(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    job = await _claimed(jobs, repo_name, H1)
    assert await jobs.annotate_result(job["id"], "w", {**POLICY, "base_ref": "staging"})
    assert not await jobs.annotate_result(job["id"], "other-worker", {"x": 1})
    history = await jobs.ensemble_history(repo_name, 1)
    assert history == {"ensembles": 1, "reviewed": 0}
    assert await jobs.ensemble_history(repo_name, 1, exclude_job=job["id"]) == {
        "ensembles": 0,
        "reviewed": 0,
    }
    done = await jobs.finish(job["id"], "w", "succeeded", result={"run_id": "r"})
    assert done["result"] == {**POLICY, "base_ref": "staging", "run_id": "r"}
    assert await jobs.ensemble_history(repo_name, 1) == {"ensembles": 1, "reviewed": 1}
    crashed = await _claimed(jobs, repo_name, H2, pr=2)
    await jobs.annotate_result(crashed["id"], "w", POLICY)
    kept = await jobs.finish(crashed["id"], "w", "failed", result=None)
    assert kept["result"] == POLICY  # a failure without a result keeps the start record


async def test_ensemble_load_counts_running_and_recent_spend(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    since = datetime.now(UTC) - timedelta(days=1)
    before = await jobs.ensemble_load(since)
    running = await _claimed(jobs, repo_name, H1)
    await jobs.annotate_result(running["id"], "w", POLICY)
    finished = await _claimed(jobs, repo_name, H2, pr=2)
    await jobs.annotate_result(finished["id"], "w", POLICY)
    usage = {"tokens_in": 800_000, "tokens_out": 80_000, "cache_read_tokens": 10_000_000}
    await jobs.finish(finished["id"], "w", "succeeded", usage=usage, result={"run_id": "r"})
    ordinary = await _claimed(jobs, repo_name, H3, pr=3)
    await jobs.finish(ordinary["id"], "w", "succeeded", usage=usage, result={"run_id": "r"})
    after = await jobs.ensemble_load(since)
    assert after["tokens"] - before["tokens"] == 10_880_000
    assert after["inflight"] - before["inflight"] == 1
    mine = await jobs.ensemble_load(since, exclude_job=running["id"])
    assert mine["inflight"] == after["inflight"] - 1
    later = await jobs.ensemble_load(datetime.now(UTC) + timedelta(minutes=1))
    assert later["tokens"] == 0
    crashed = await _claimed(jobs, repo_name, H1, pr=4)
    await jobs.annotate_result(crashed["id"], "w", POLICY)
    await jobs.finish(crashed["id"], "w", "failed", result={"error": "LauncherRequestError"})
    final = await jobs.ensemble_load(since)
    assert final["unmetered"] - after["unmetered"] == 1
    assert final["tokens"] == after["tokens"]


async def test_defer_returns_the_job_without_spending_an_attempt(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    job = await _claimed(jobs, repo_name, H1)
    assert job["attempts"] == 1
    assert await jobs.defer(job["id"], "w", seconds=120, reason="staging_concurrency")
    row = await jobs.get_job(job["id"])
    assert (row["status"], row["status_reason"], row["attempts"]) == (
        "pending",
        "staging_concurrency",
        0,
    )
    assert row["claimed_by"] is None and row["not_before"] > datetime.now(UTC) + timedelta(
        seconds=100
    )
    assert await jobs.claim("w") is None  # not before its deferral
    assert not await jobs.defer(job["id"], "w", seconds=1, reason="again")  # no longer held


async def test_defer_without_refund_keeps_the_attempt_spent(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    job = await _claimed(jobs, repo_name, H1)
    assert await jobs.defer(
        job["id"], "w", seconds=30, reason="worker_resources", refund_attempt=False
    )
    row = await jobs.get_job(job["id"])
    assert (row["status"], row["status_reason"], row["attempts"]) == (
        "pending",
        "worker_resources",
        1,
    )


async def test_newer_live_review_sees_only_later_jobs_for_other_heads(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    job = await _claimed(jobs, repo_name, H1)
    assert await jobs.newer_live_review(repo_name, 1, H1, job_id=job["id"]) is None
    await jobs.enqueue(
        NewReviewJob(
            kind="review", repo=repo_name, pr_number=1, head_sha=H2, dedupe_key=f"k2-{repo_name}"
        )
    )
    await jobs.enqueue(
        NewReviewJob(
            kind="recheck", repo=repo_name, pr_number=1, head_sha=H3, dedupe_key=f"k3-{repo_name}"
        )
    )
    assert await jobs.newer_live_review(repo_name, 1, H1, job_id=job["id"]) == H2
    await jobs.supersede_pending(repo_name, 1, "review")
    assert await jobs.newer_live_review(repo_name, 1, H1, job_id=job["id"]) is None


async def test_held_runs_are_the_unposted_held_ones(db, repo_name) -> None:
    jobs, reviews = ReviewJobsRepository(db), ReviewRepository(db)
    repo = repo_name
    ids = []
    for n, head in enumerate((H1, H2, H3), start=1):
        doc = review_doc(run_id=f"run-{n}", head_sha=head, repo=repo, number=1)
        run, findings = prepare_ingest(doc, attempt=1, trigger="opened", ingested_by="t")
        ids.append(str((await reviews.ingest_run(run, findings)).run["id"]))
    await jobs.set_run_post_error(ids[0], {"reason": "held_for_newer_head", "newer_head": H2})
    await jobs.set_run_post_error(ids[1], {"reason": "held_for_newer_head", "newer_head": H3})
    await jobs.set_run_post_error(ids[2], {"reason": "posting_disabled"})
    held = await jobs.held_runs(repo, 1)
    assert [h["id"] for h in held] == ids[:2] and held[0]["head_sha"] == H1
    await jobs.set_run_post_error(ids[0], {"reason": "combined_into", "run_id": ids[2]})
    assert [h["id"] for h in await jobs.held_runs(repo, 1)] == [ids[1]]


async def test_find_for_job_reuses_live_or_finished_requests_only(db, repo_name) -> None:
    queue = ReviewLauncherRepository(db)
    job_id = str((await _claimed(ReviewJobsRepository(db), repo_name, H1))["id"])
    assert await queue.find_for_job(job_id, "review") is None
    row = await queue.create(
        kind="review", repo=repo_name, pr_number=1, payload={"p": 1}, labels={}, job_id=job_id
    )
    found = await queue.find_for_job(job_id, "review")
    assert found is not None and str(found["id"]) == str(row["id"])
    assert await queue.find_for_job(job_id, "reply") is None
    await queue.request_cancel(str(row["id"]))  # pending -> cancelled
    assert await queue.find_for_job(job_id, "review") is None


async def test_find_for_job_finds_each_narrators_own_request(db, repo_name) -> None:
    """A7.1 fallback: after a crash, the retried job finds the codex request and the newer
    Sonnet fallback request separately, instead of the newest row for both."""
    queue = ReviewLauncherRepository(db)
    job_id = str((await _claimed(ReviewJobsRepository(db), repo_name, H1))["id"])
    legacy = await queue.create(
        kind="narrate", repo=repo_name, pr_number=1, payload={}, labels={}, job_id=job_id
    )
    luna = await queue.create(
        kind="narrate",
        repo=repo_name,
        pr_number=1,
        payload={},
        labels={"narrator": "codex/gpt-6-luna"},
        job_id=job_id,
    )
    sonnet = await queue.create(
        kind="narrate",
        repo=repo_name,
        pr_number=1,
        payload={},
        labels={"narrator": "claude/claude-sonnet-5-5"},
        job_id=job_id,
    )
    got = await queue.find_for_job(job_id, "narrate", narrator="codex/gpt-6-luna")
    assert got is not None and str(got["id"]) == str(luna["id"])
    got = await queue.find_for_job(job_id, "narrate", narrator="claude/claude-sonnet-5-5")
    assert got is not None and str(got["id"]) == str(sonnet["id"])
    await queue.request_cancel(str(sonnet["id"]))
    got = await queue.find_for_job(job_id, "narrate", narrator="claude/claude-sonnet-5-5")
    assert got is not None and str(got["id"]) == str(legacy["id"])  # unlabelled rows are Sonnet's
    assert await queue.find_for_job(job_id, "narrate", narrator="codex/other") is None


async def test_a_combined_run_ingests_beside_the_follow_up_and_moves_the_carried_row(
    db, repo_name
) -> None:
    from types import SimpleNamespace

    from neura.reviews import combine as cb
    from neura.reviews.handlers import _ingest

    reviews = ReviewRepository(db)
    ctx = SimpleNamespace(review_repo=reviews, tenant_id="platform", worker_id="w", job={"id": "j"})
    held_doc = review_doc(run_id="run-a", head_sha=H1, repo=repo_name, number=1)
    follow_up = review_doc(run_id="run-b", head_sha=H2, repo=repo_name, number=1, findings=[])
    held_id = await _ingest(ctx, held_doc, "opened")
    follow_id = await _ingest(ctx, follow_up, "synchronize")
    first = held_doc["findings"][0]
    moved = {**first, "anchor": {**first["anchor"], "start_line": 43, "end_line": 43}}
    report = cb.CarryReport(kept=[moved])
    combined = cb.combined_document(
        follow_up, [cb.HeldPart(held_id, held_doc, report)], run_id="run-b.combined"
    )
    combined_id = await _ingest(ctx, combined, "synchronize")
    assert combined_id not in (None, held_id, follow_id)
    rows = {f["fingerprint"]: f for f in await reviews.list_findings(repo=repo_name, pr_number=1)}
    assert rows[first["fingerprint"]]["start_line"] == 43
    runs = {str(r["id"]): r for r in await reviews.list_runs(repo=repo_name, pr_number=1)}
    assert runs[combined_id]["head_sha"] == H2 and runs[combined_id]["attempt"] == 2


async def test_intake_records_the_base_ref_and_a_retarget_updates_every_row(db, repo_name) -> None:
    from neura.db.models.review import QueuedReviewRun

    jobs, reviews = ReviewJobsRepository(db), ReviewRepository(db)
    assert await jobs.pr_base_ref(repo_name, 1) is None

    def queued(head: str, ref: str | None, when: str) -> QueuedReviewRun:
        return QueuedReviewRun(
            repo=repo_name,
            pr_number=1,
            head_sha=head,
            base_sha="b" * 40,
            trigger="opened",
            mode="full",
            github_pr_updated_at=datetime.fromisoformat(when),
            base_ref=ref,
        )

    first = await reviews.enqueue_queued_run(queued(H1, "main", "2026-11-15T10:00:00+00:00"))
    assert first.created and "base_ref" not in first.run  # run reads never name the column
    assert await jobs.pr_base_ref(repo_name, 1) == "main"
    await reviews.enqueue_queued_run(queued(H2, None, "2026-11-15T11:00:00+00:00"))
    assert await jobs.pr_base_ref(repo_name, 1) == "main"  # newest non-null wins
    assert await reviews.set_pr_base_ref(repo_name, 1, "staging") == 2
    assert await jobs.pr_base_ref(repo_name, 1) == "staging"
    assert await reviews.set_pr_base_ref(repo_name, 1, "staging") == 0  # idempotent
    assert await jobs.pr_base_ref(repo_name, 2) is None
    # A redelivery fills only NULLs: it can never undo the retarget above.
    assert await reviews.set_pr_base_ref(repo_name, 1, "main", only_null=True) == 0
    assert await jobs.pr_base_ref(repo_name, 1) == "staging"


async def test_the_latest_reported_base_wins_whatever_the_delivery_order(db, repo_name) -> None:
    from neura.db.models.review import QueuedReviewRun

    jobs, reviews = ReviewJobsRepository(db), ReviewRepository(db)

    def t(minute: int) -> datetime:
        return datetime.fromisoformat(f"2026-11-15T10:{minute:02d}:00+00:00")

    def queued(head: str, ref: str | None, at: datetime | None) -> QueuedReviewRun:
        return QueuedReviewRun(
            repo=repo_name,
            pr_number=1,
            head_sha=head,
            base_sha="b" * 40,
            trigger="opened",
            mode="full",
            github_pr_updated_at=at,
            base_ref=ref,
            base_ref_at=at,
        )

    await reviews.enqueue_queued_run(queued(H1, "main", t(0)))
    assert await reviews.set_pr_base_ref(repo_name, 1, "staging", at=t(30)) == 1  # retarget
    await reviews.enqueue_queued_run(queued(H2, "main", t(10)))  # late push, old snapshot
    assert await jobs.pr_base_ref(repo_name, 1) == "staging"
    # An older edit, delivered last: the newer row is protected, H2's already says main.
    assert await reviews.set_pr_base_ref(repo_name, 1, "main", at=t(20)) == 0
    assert await jobs.pr_base_ref(repo_name, 1) == "staging"
    assert await reviews.set_pr_base_ref(repo_name, 1, "release", at=None) == 0  # undated
    # A tie goes to the write: an edit in the same second as the snapshot it changes.
    assert await reviews.set_pr_base_ref(repo_name, 1, "release", at=t(30)) >= 1
    assert await jobs.pr_base_ref(repo_name, 1) == "release"
    assert await reviews.set_pr_base_ref(repo_name, 1, "staging", at=t(31)) >= 1
    await reviews.enqueue_queued_run(queued(H3, None, None))  # a row with no base yet
    assert await reviews.set_pr_base_ref(repo_name, 1, "staging", at=t(40), only_null=True) == 1
    assert await jobs.pr_base_ref(repo_name, 1) == "staging"


async def test_the_base_ref_check_rejects_an_overlong_value(db, repo_name) -> None:
    import asyncpg

    reviews = ReviewRepository(db)
    doc = review_doc(run_id="run-long", head_sha=H1, repo=repo_name, number=1)
    run, findings = prepare_ingest(doc, attempt=1, trigger="opened", ingested_by="t")
    await reviews.ingest_run(run, findings)
    with pytest.raises(asyncpg.CheckViolationError):
        await reviews.set_pr_base_ref(repo_name, 1, "x" * 256)
