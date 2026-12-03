"""Worker loop and the built-in review handler, over in-memory fakes."""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from neura.db.models.review import NewInboxEvent, NewReviewJob, ReviewRepoSettings
from neura.reviews import handlers
from neura.reviews.handlers import JobResult, NullPoster, resolve_handler
from neura.reviews.worker import ReviewWorker
from tests.reviews.fakes import FakeJobsRepo, FakeSessionsRepo
from tests.reviews.helpers import review_doc

REPO = "abhirupghosh/platform"
HEAD, BASE = "a" * 40, "b" * 40


class _Poster:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    async def publish_review(self, run_id):
        self.calls.append(("publish_review", run_id))

    async def set_check(self, run_id, state, conclusion):
        self.calls.append(("set_check", (run_id, state)))
        return 1


class _ReviewRepo:
    def __init__(self) -> None:
        self.ingested: list[Any] = []
        self.pack_inputs: dict[str, Any] = {}
        self.pack_inputs_error: Exception | None = None

    async def set_pack_inputs(self, run_id, pack_inputs, *, tenant_id):
        if self.pack_inputs_error is not None:
            raise self.pack_inputs_error
        self.pack_inputs[run_id] = pack_inputs
        return True

    async def list_findings(self, *, repo, pr_number, tenant_id):
        return []

    async def ingest_run(self, run, findings, *, tenant_id):
        self.ingested.append(run)
        return SimpleNamespace(run={"id": f"ingested-{len(self.ingested)}"}, created=True)


class _Runner:
    def __init__(
        self, usage=None, session=None, fail: Exception | None = None, sandbox=None
    ) -> None:
        self.prepared: list[dict[str, Any]] = []
        self.labels: list[dict[str, str]] = []
        self.usage = usage or SimpleNamespace(
            input_tokens=1000,
            output_tokens=100,
            cache_write_tokens=0,
            cache_read_tokens=5,
            turns=3,
            cost_usd=None,
        )
        self.session = session
        self.sandbox = sandbox if sandbox is not None else {}
        self.fail = fail
        self.cleaned = 0

    async def prepare_review(self, **kw):
        self.prepared.append(kw)
        runner = self

        class P:
            reviewer = "codex"

            def cleanup(self):
                runner.cleaned += 1

        return P()

    async def run_review(self, prepared, *, labels):
        self.labels.append(dict(labels))
        if self.fail:
            raise self.fail
        doc = review_doc(head_sha=HEAD, repo="abhirupghosh/platform", number=1)
        return SimpleNamespace(
            status="completed",
            review=doc,
            usage=self.usage,
            session=self.session,
            sandbox=self.sandbox,
            duration_s=754.3216,
        )


async def _setup(run_status="queued", run_reason=None, command=False, **runner_kw):
    jobs = FakeJobsRepo()
    jobs.runs["run-1"] = {
        "id": "run-1",
        "repo": REPO,
        "pr_number": 1,
        "head_sha": HEAD,
        "base_sha": BASE,
        "status": run_status,
        "status_reason": run_reason,
        "trigger": "opened",
        "mode": "full",
        "github_installation_id": 130437722,
    }
    key = f"review:{REPO}#1@{HEAD}" + (":command" if command else "")
    await jobs.enqueue(
        NewReviewJob(
            kind="review", repo=REPO, pr_number=1, head_sha=HEAD, run_id="run-1", dedupe_key=key
        )
    )
    poster, reviews, runner = _Poster(), _ReviewRepo(), _Runner(**runner_kw)
    sessions = SimpleNamespace(started=[])

    async def start(**kw):
        sessions.started.append(kw)

    sessions.start = start
    worker = ReviewWorker(
        jobs_repo=jobs,
        review_repo=reviews,
        sessions=sessions,
        poster=poster,
        runner=runner,
        heartbeat_s=0.01,
    )
    return worker, jobs, poster, reviews, runner, sessions


@pytest.mark.asyncio
async def test_review_job_end_to_end(monkeypatch) -> None:
    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    session = {"cli_session_id": "11111111-1111-4111-8111-111111111111", "archive": b"tar"}
    worker, jobs, poster, reviews, runner, sessions = await _setup(session=session)
    result = await worker.poll_once()
    assert result.status == "succeeded", result
    job = jobs.jobs[0]
    assert job["status"] == "succeeded" and job["usage"]["tokens_in"] == 1000
    assert job["result"]["run_id"] == "ingested-1"
    assert reviews.ingested[0].ingested_by.startswith("worker:")
    assert reviews.ingested[0].trigger == "opened"
    assert ("set_check", ("run-1", "in_progress")) in poster.calls
    assert ("publish_review", "ingested-1") in poster.calls
    assert runner.labels[0] == {
        "neura-review": "1",
        "repo": "abhirupghosh.platform",
        "pr": "1",
        "job": job["id"],
    }
    assert runner.cleaned == 1
    assert sessions.started[0]["origin_run_id"] == "ingested-1"
    assert jobs.runs["run-1"]["status"] == "running"  # the ingest closes it as fulfilled


@pytest.mark.asyncio
async def test_review_run_stores_the_runner_usage_and_duration() -> None:
    usage = SimpleNamespace(
        input_tokens=1000,
        output_tokens=250,
        cache_write_tokens=40,
        cache_read_tokens=9000,
        turns=7,
        cost_usd=1.2345678,
    )
    worker, jobs, poster, reviews, *_ = await _setup(usage=usage)
    assert (await worker.poll_once()).status == "succeeded"
    run = reviews.ingested[0]
    assert (run.tokens_in, run.tokens_out, run.cost_usd, run.duration_ms) == (
        1040,
        250,
        1.234568,
        754322,
    )


@pytest.mark.asyncio
async def test_review_runs_the_mode_the_row_has_when_it_starts() -> None:
    # The job loaded the run while it was incremental; a full request upgraded the queued row
    # before the worker started it. The worker runs what start_run reads under the row lock.
    worker, jobs, *_, runner, _ = await _setup()
    jobs.runs["run-1"]["mode"] = "incremental"
    snapshot = dict(jobs.runs["run-1"])
    original_get_run, original_start = jobs.get_run, jobs.start_run

    async def get_run(run_id, *, tenant_id=""):
        return dict(snapshot) if run_id == "run-1" else await original_get_run(run_id)

    async def start_run(run_id, *, tenant_id=""):
        jobs.runs[run_id]["mode"] = "full"  # the upgrade committed first
        return await original_start(run_id, tenant_id=tenant_id)

    jobs.get_run, jobs.start_run = get_run, start_run
    assert (await worker.poll_once()).status == "succeeded"
    assert runner.prepared[0]["mode"] == "full"


@pytest.mark.asyncio
async def test_posting_off_reviews_but_posts_nothing(monkeypatch) -> None:
    monkeypatch.setenv("REVIEW_POSTING", "off")
    worker, jobs, poster, *_ = await _setup()
    assert (await worker.poll_once()).status == "succeeded"
    assert poster.calls == []
    assert jobs.post_errors["ingested-1"] == {"reason": "posting_disabled"}


@pytest.mark.asyncio
async def test_already_reviewed_head_is_skipped_unless_commanded() -> None:
    worker, jobs, *_ = await _setup()
    jobs.reviewed_heads.add(HEAD)
    assert (await worker.poll_once()).reason == "already_reviewed"
    worker, jobs, _, reviews, *_ = await _setup(command=True)
    jobs.reviewed_heads.add(HEAD)
    assert (await worker.poll_once()).status == "succeeded"


@pytest.mark.asyncio
async def test_oversized_run_publishes_the_notice_only(monkeypatch) -> None:
    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    worker, jobs, poster, reviews, runner, _ = await _setup("cancelled", "oversized")
    result = await worker.poll_once()
    assert (result.status, result.reason) == ("skipped", "oversized")
    assert poster.calls == [("publish_review", "run-1")] and runner.prepared == []


@pytest.mark.asyncio
async def test_superseded_run_is_skipped() -> None:
    worker, jobs, *_ = await _setup("superseded")
    assert (await worker.poll_once()).reason == "run_superseded"


@pytest.mark.asyncio
async def test_token_cap_fails_the_job_and_skips_the_run() -> None:
    usage = SimpleNamespace(
        input_tokens=500_000,
        output_tokens=1,
        cache_write_tokens=0,
        cache_read_tokens=0,
        turns=1,
        cost_usd=None,
    )
    worker, jobs, poster, reviews, *_ = await _setup(usage=usage)
    result = await worker.poll_once()
    assert (result.status, result.reason) == ("failed", "budget")
    assert jobs.runs["run-1"]["status"] == "skipped_budget" and reviews.ingested == []


def _usage(tokens_in: int, tokens_out: int, turns: int) -> SimpleNamespace:
    return SimpleNamespace(
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        cache_write_tokens=0,
        cache_read_tokens=0,
        turns=turns,
        cost_usd=None,
    )


def _sharded(shards: int) -> dict[str, Any]:
    return {"shards": {"plan": {}, "recommended_budgets": {"shards": shards, "turns": None}}}


@pytest.mark.asyncio
async def test_three_shard_review_may_use_three_times_the_caps() -> None:
    # 3 shards x (400k in, 40k out, 60 turns); each sum is over the 1x cap.
    usage = _usage(1_150_000, 110_000, 170)
    worker, jobs, poster, reviews, *_ = await _setup(usage=usage, sandbox=_sharded(3))
    result = await worker.poll_once()
    assert result.status == "succeeded" and len(reviews.ingested) == 1


@pytest.mark.asyncio
async def test_three_shard_review_over_three_times_fails_as_budget() -> None:
    worker, jobs, poster, reviews, *_ = await _setup(
        usage=_usage(1000, 120_001, 3), sandbox=_sharded(3)
    )
    result = await worker.poll_once()
    assert (result.status, result.reason) == ("failed", "budget")
    assert reviews.ingested == []


@pytest.mark.asyncio
async def test_unsharded_review_keeps_the_one_run_caps() -> None:
    worker, jobs, poster, reviews, *_ = await _setup(usage=_usage(1000, 40_001, 3))
    assert (await worker.poll_once()).reason == "budget"
    worker, jobs, poster, reviews, *_ = await _setup(
        usage=_usage(1000, 40_001, 3), sandbox={"shards": {"recommended_budgets": "x"}}
    )
    assert (await worker.poll_once()).reason == "budget"


@pytest.mark.asyncio
async def test_shard_count_above_the_ceiling_is_clamped() -> None:
    worker, jobs, poster, reviews, *_ = await _setup(
        usage=_usage(1000, 320_001, 3), sandbox=_sharded(10)
    )
    assert (await worker.poll_once()).reason == "budget"


@pytest.mark.asyncio
async def test_sharded_review_time_cap_is_not_scaled() -> None:
    worker, jobs, poster, reviews, runner, _ = await _setup(sandbox=_sharded(3))
    await worker.poll_once()
    assert runner.prepared[0]["time_s"] == 1200


@pytest.mark.asyncio
async def test_per_pr_daily_cap() -> None:
    worker, jobs, *_ = await _setup()
    for i in range(6):
        jobs.jobs.append(
            {
                "id": f"old{i}",
                "kind": "review",
                "repo": REPO,
                "pr_number": 1,
                "status": "succeeded",
                "dedupe_key": f"o{i}",
                "head_sha": HEAD,
            }
        )
    assert (await worker.poll_once()).reason == "budget"


@pytest.mark.asyncio
async def test_runner_crash_fails_job_and_run() -> None:
    worker, jobs, _, _, runner, _ = await _setup(fail=RuntimeError("sandbox died"))
    result = await worker.poll_once()
    assert (result.status, result.reason) == ("failed", "error")
    assert jobs.runs["run-1"]["status"] == "failed" and runner.cleaned == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "reason"),
    [
        ("PackInputsMissingError", "pack_inputs_missing"),
        ("PackFailedError", "pack_failed"),
    ],
)
async def test_a_failed_pack_fails_the_run_visibly_and_reviews_nothing(
    monkeypatch, error, reason
) -> None:
    from neura.reviews import runner_bridge

    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    worker, jobs, poster, reviews, runner, _ = await _setup()
    detail = "error: required pack input not used: kb is absent at /app/review-inputs/x"

    async def prepare_review(**kw):
        raise getattr(runner_bridge, error)(detail)

    runner.prepare_review = prepare_review
    result = await worker.poll_once()
    assert (result.status, result.reason) == ("failed", reason)
    run = jobs.runs["run-1"]
    assert (run["status"], run["status_reason"]) == ("failed", reason)
    assert jobs.jobs[0]["error"] == {"reason": reason, "detail": detail}
    assert runner.labels == [] and reviews.ingested == []
    assert not any(call[0] == "publish_review" for call in poster.calls)
    # The check started before the prepare is completed, not left in progress.
    assert poster.calls[-1] == ("set_check", ("run-1", "completed"))


@pytest.mark.asyncio
async def test_the_ingested_run_records_the_pack_inputs() -> None:
    worker, _, _, reviews, runner, _ = await _setup()
    pack_inputs = {"inputs": {"kb": {"state": "used"}}, "pins": {"codebase-knowledge": "c" * 40}}
    real = runner.prepare_review

    async def prepare_review(**kw):
        prepared = await real(**kw)
        prepared.pack_inputs = pack_inputs
        return prepared

    runner.prepare_review = prepare_review
    result = await worker.poll_once()
    assert result.status == "succeeded", result
    assert reviews.pack_inputs == {"ingested-1": pack_inputs}


@pytest.mark.asyncio
async def test_a_schema_without_pack_inputs_still_ingests_and_posts(monkeypatch) -> None:
    """The worker runs no Alembic: before migration 099 the record fails, the review does not."""
    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    worker, _, poster, reviews, runner, _ = await _setup()
    reviews.pack_inputs_error = RuntimeError('column "pack_inputs" does not exist')
    real = runner.prepare_review

    async def prepare_review(**kw):
        prepared = await real(**kw)
        prepared.pack_inputs = {"inputs": {}, "pins": None}
        return prepared

    runner.prepare_review = prepare_review
    result = await worker.poll_once()
    assert result.status == "succeeded", result
    assert ("publish_review", "ingested-1") in poster.calls


@pytest.mark.asyncio
async def test_missing_handlers_skip_reply_and_recheck() -> None:
    jobs = FakeJobsRepo()
    await jobs.enqueue(
        NewReviewJob(kind="reply", repo=REPO, pr_number=1, head_sha=HEAD, dedupe_key="reply:x")
    )
    worker = ReviewWorker(
        jobs_repo=jobs,
        review_repo=_ReviewRepo(),
        sessions=None,
        poster=NullPoster(),
        runner=_Runner(),
        resolve=lambda kind: None,
    )
    assert (await worker.poll_once()).reason == "handler_missing"
    assert jobs.jobs[0]["status"] == "skipped"


def test_registry_resolution(monkeypatch) -> None:
    assert resolve_handler("review") is handlers.handle_review
    assert resolve_handler("nope") is None
    import sys
    import types

    mod = types.ModuleType("neura.reviews.conversation")

    async def handle(ctx):
        return JobResult("succeeded")

    mod.handle = handle
    monkeypatch.setitem(sys.modules, "neura.reviews.conversation", mod)
    assert resolve_handler("reply") is handle
    monkeypatch.setitem(sys.modules, "neura.reviews.recheck", None)  # ImportError
    assert resolve_handler("recheck") is None


@pytest.mark.asyncio
async def test_external_handler_receives_the_context_and_heartbeats() -> None:
    jobs = FakeJobsRepo()
    jobs.settings[REPO] = ReviewRepoSettings(repo=REPO)
    row, _ = await jobs.insert_inbox(
        NewInboxEvent(
            delivery_id="d",
            kind="mention",
            repo=REPO,
            pr_number=1,
            actor_login="bob",
            actor_is_bot=False,
            actor_is_pr_author=False,
            payload={},
        )
    )
    await jobs.enqueue(
        NewReviewJob(
            kind="reply",
            repo=REPO,
            pr_number=1,
            head_sha=HEAD,
            inbox_id=row["id"],
            dedupe_key=f"reply:{row['id']}",
        )
    )
    seen: dict[str, Any] = {}

    async def handle(ctx):
        seen["inbox"] = ctx.inbox["id"]
        seen["installation"] = ctx.installation_id
        await asyncio.sleep(0.05)
        return JobResult("succeeded", usage={"turns": 1}, actions_applied=2)

    worker = ReviewWorker(
        jobs_repo=jobs,
        review_repo=_ReviewRepo(),
        sessions=FakeSessionsRepo(),
        poster=NullPoster(),
        runner=_Runner(),
        resolve=lambda kind: handle,
        heartbeat_s=0.01,
    )
    result = await worker.poll_once()
    assert result.actions_applied == 2 and seen == {"inbox": row["id"], "installation": 130437722}
    assert jobs.jobs[0]["result"]["actions_applied"] == 2


@pytest.mark.asyncio
async def test_run_forever_stops_on_signal() -> None:
    worker = ReviewWorker(
        jobs_repo=FakeJobsRepo(),
        review_repo=_ReviewRepo(),
        sessions=None,
        poster=NullPoster(),
        runner=_Runner(),
        idle_poll_s=0.01,
        concurrency=2,
    )
    task = asyncio.create_task(worker.run_forever())
    await asyncio.sleep(0.05)
    worker.stop()
    await asyncio.wait_for(task, 1)


@pytest.mark.asyncio
async def test_incremental_review_advances_the_active_session():
    session_id = "11111111-1111-4111-8111-111111111111"
    worker, jobs, poster, reviews, runner, sessions = await _setup(
        session={"cli_session_id": session_id, "archive": b"new archive"}
    )
    jobs.runs["run-1"]["mode"] = "incremental"
    active = {
        "id": "session-row",
        "cli_session_id": session_id,
        "reviewer": "codex",
        "turn": 2,
        "origin_run_id": "origin",
        "archive_sha256": "a" * 64,
    }

    async def get_active(*args):
        return active

    async def load(row):
        return b"old archive"

    async def get_doc(*args, **kwargs):
        return {"reviewer": {"model": "original-model"}}

    advanced = []

    async def append(row, **kwargs):
        advanced.append((row, kwargs))
        return True

    sessions.active = get_active
    sessions.load = load
    sessions.needs_rollover = lambda row: False
    sessions.append_turn = append
    reviews.get_review_doc = get_doc
    result = await worker.poll_once()
    assert result.status == "succeeded", result
    assert sessions.started == []
    assert runner.prepared[0]["resume_session"]["model"] == "original-model"
    assert runner.prepared[0]["resume_archive"] == b"old archive"
    assert advanced == [
        (
            {**active, "model": "original-model"},
            {"head_sha": HEAD, "archive": b"new archive", "context_tokens": 1000},
        )
    ]


@pytest.mark.asyncio
async def test_session_storage_failure_does_not_drop_an_ingested_review():
    worker, jobs, poster, reviews, runner, sessions = await _setup(
        session={"cli_session_id": "11111111-1111-4111-8111-111111111111", "archive": b"archive"}
    )

    async def fail_start(**kwargs):
        raise OSError("disk full")

    sessions.start = fail_start
    result = await worker.poll_once()
    assert result.status == "succeeded"
    assert len(reviews.ingested) == 1
    assert ("publish_review", "ingested-1") in poster.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("over_context", [True, False, None])
async def test_incremental_rollover_carries_findings_threads_and_recent_events(
    monkeypatch, over_context
):
    pytest.importorskip("neura_review.agent.turn")
    from neura.github.client import GitHubClient

    worker, jobs, poster, reviews, runner, sessions = await _setup()
    jobs.runs["run-1"]["mode"] = "incremental"

    async def active(*args):
        if over_context is None:
            return None
        return {"id": "old", "origin_run_id": "origin"}

    async def load(*args):
        return None

    async def doc(*args, **kwargs):
        return {"reviewer": {"model": "original"}}

    async def inbox(*args, **kwargs):
        return [{"kind": "thread_reply", "actor_login": "author", "body": "intentional guard"}]

    async def findings(**kwargs):
        return [
            {
                "fingerprint": "1" * 16,
                "severity": "P2",
                "title": "late fee",
                "status": "disputed",
                "github_comment_id": 123,
            }
        ]

    async def comments(*args):
        return [
            {"id": 123, "body": "original finding", "user": {"login": "bot"}},
            {"in_reply_to_id": 123, "body": "author thread context", "user": {"login": "author"}},
        ]

    sessions.active = active
    sessions.needs_rollover = lambda row: over_context
    sessions.load = load
    reviews.get_review_doc = doc
    reviews.list_findings = findings
    jobs.recent_inbox = inbox
    monkeypatch.setattr(GitHubClient, "from_installation", lambda *args: object())
    monkeypatch.setitem(
        sys.modules,
        "neura.reviews.github_review_client",
        SimpleNamespace(
            ReviewGitHubClient=lambda _client: SimpleNamespace(list_review_comments=comments)
        ),
    )
    result = await worker.poll_once()
    assert result.status == "succeeded", result
    brief = runner.prepared[0]["session_brief"]
    assert all(
        value in brief
        for value in ["disputed", "late fee", "author thread context", "intentional guard"]
    )


@pytest.mark.asyncio
async def test_command_after_a_failed_run_reviews_the_head(monkeypatch) -> None:
    """`@platform review` on a head whose run failed reaches `_handle_review` and runs."""
    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    from neura.reviews.events_router import EventsRouter

    worker, jobs, _, reviews, runner, _ = await _setup()
    jobs.jobs.clear()
    jobs.runs["run-1"].update(status="failed", status_reason="auth_failed")

    class _Queue:
        async def enqueue_queued_run(self, queued, *, rerun=False, tenant_id=""):
            assert rerun
            jobs.runs["run-2"] = {
                **jobs.runs["run-1"],
                "id": "run-2",
                "status": "queued",
                "status_reason": None,
                "trigger": queued.trigger,
            }
            return SimpleNamespace(run=jobs.runs["run-2"], created=True, reason=None)

    async def fetch_pr(repo, n):
        return {
            "number": 1,
            "user": {"login": "alice"},
            "head": {"sha": HEAD, "repo": {"full_name": REPO}},
            "base": {"sha": BASE},
            "updated_at": "2026-11-18T18:24:00Z",
        }

    router = EventsRouter(
        jobs_repo=jobs,
        sessions_repo=FakeSessionsRepo(),
        parse_command=lambda body: SimpleNamespace(
            verb="review", mode="full", fingerprint=None, reason=None, line=1, raw=body
        ),
        fetch_pr=fetch_pr,
        review_repo=_Queue(),
    )
    payload = {
        "action": "created",
        "repository": {"full_name": REPO},
        "issue": {"number": 1, "pull_request": {"url": "x"}, "user": {"login": "alice"}},
        "comment": {
            "id": 11,
            "body": "@platform review full",
            "author_association": "MEMBER",
            "user": {"login": "bob", "type": "User"},
        },
    }
    out = await router.route("issue_comment", payload, frozenset({REPO}), delivery_id="d1")
    review = next(j for j in out.jobs if j["kind"] == "review")
    assert review["run_id"] == "run-2" and jobs.jobs[0]["id"] == review["id"]
    result = await worker.poll_once()
    assert result.status == "succeeded", result
    assert runner.prepared and reviews.ingested
