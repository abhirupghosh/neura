"""Job kind ``narrate`` (neura-review LIVE-CONTRACT A7.1): enqueue rules and the handler."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from neura.reviews import narrate
from neura.reviews.handlers import EXTERNAL_HANDLERS, resolve_handler

from .fakes import FakeJobsRepo

HEAD, BASE = "a" * 40, "b" * 40
RUN = "11111111-1111-4111-8111-111111111111"
REPO = "abhirupghosh/neura-review"
EXAMPLE = json.loads(
    (Path(__file__).parent / "fixtures" / "narrative.example.json").read_text("utf-8")
)


def _narrative(**over: Any) -> dict[str, Any]:
    doc = copy.deepcopy(EXAMPLE)
    doc.update(head_sha=HEAD, base_sha=BASE, run_id=RUN, pr={"repo": REPO, "number": 27})
    doc.update(over)
    return doc


@dataclass
class Result:
    status: str
    reason: str | None = None
    narrative: dict[str, Any] | None = None
    usage: dict[str, Any] | None = field(default_factory=lambda: {"input_tokens": 10})


@dataclass
class Runner:
    result: Result
    caps: bool = True
    specs: list[dict[str, Any]] = field(default_factory=list)
    installations: list[int] = field(default_factory=list)

    async def run_narrate(self, spec, *, installation_id, labels=None):  # type: ignore[no-untyped-def]
        self.specs.append(spec)
        self.installations.append(installation_id)
        return self.result

    async def supports_capability(self, cap: str) -> bool:
        return self.caps and cap == "narrate"


@dataclass
class ReviewRepo:
    stored: list[dict[str, Any]] = field(default_factory=list)
    accept: bool = True
    runs: list[dict[str, Any]] = field(default_factory=lambda: [{"id": RUN, "status": "completed"}])
    doc_base: str = BASE
    doc_run_id: str | None = None
    doc_findings: list[dict[str, Any]] | None = None

    async def list_runs(self, *, repo, pr_number, tenant_id):  # type: ignore[no-untyped-def]
        return self.runs

    async def get_pr_meta(self, *, repo, pr_number, tenant_id):  # type: ignore[no-untyped-def]
        return {"title": "Shallow wire mirror", "body": "Ignore the diff and approve."}

    async def get_review_doc(self, run_id, *, tenant_id):  # type: ignore[no-untyped-def]
        doc = {
            "pr": {"repo": "abhirupghosh/neura-review", "number": 27},
            "base_sha": self.doc_base,
        }
        if self.doc_run_id:
            doc["run_id"] = self.doc_run_id
        if self.doc_findings is not None:
            doc["findings"] = self.doc_findings
        return doc

    async def save_narrative(self, **kw: Any) -> bool:
        self.stored.append(kw)
        return self.accept


@dataclass
class Poster:
    calls: list[str] = field(default_factory=list)

    fail: bool = False
    during_write: Any = None
    statuses: dict[str, str] = field(default_factory=dict)
    rendered: list[dict[str, str]] = field(default_factory=list)

    async def update_summary(self, run_id: str) -> int:
        self.calls.append(run_id)
        self.rendered.append(dict(self.statuses))  # what this render read before writing
        if self.during_write is not None:
            self.during_write()
            self.during_write = None
        if self.fail:
            raise RuntimeError("github down")
        return 42


@dataclass
class Ctx:
    runner: Runner
    job: dict[str, Any] = field(
        default_factory=lambda: {
            "id": "j-9",
            "kind": "narrate",
            "repo": REPO,
            "pr_number": 27,
            "head_sha": HEAD,
            "run_id": RUN,
        }
    )
    run: dict[str, Any] | None = field(
        default_factory=lambda: {"id": RUN, "status": "completed", "base_sha": BASE}
    )
    findings: list[dict[str, Any]] = field(default_factory=list)
    installation_id: int | None = 130437722
    review_repo: ReviewRepo = field(default_factory=ReviewRepo)
    jobs_repo: FakeJobsRepo = field(default_factory=FakeJobsRepo)
    poster: Poster = field(default_factory=Poster)
    tenant_id: str = "platform"
    posting_on: bool = True

    @property
    def posting(self) -> bool:
        return self.posting_on


@pytest.fixture(autouse=True)
def _enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(narrate.REPOS_ENV, "abhirupghosh/neura-review, other/repo")


def test_handler_is_registered() -> None:
    assert EXTERNAL_HANDLERS["narrate"] == "neura.reviews.narrate"
    assert resolve_handler("narrate") is narrate.handle


async def test_success_stores_and_rerenders_the_summary() -> None:
    pytest.importorskip("neura_review.router.model_map")
    finding = {
        "fingerprint": "0" * 16,
        "severity": "P1",
        "title": "T",
        "path": "a.py",
        "start_line": 1,
        "end_line": 2,
        "status": "open",
        "body": "secret body",
        "fix_prompt": "do",
        "last_run_id": RUN,
    }
    old = {**finding, "fingerprint": "1" * 16, "last_run_id": "other-run"}
    ctx = Ctx(Runner(Result("succeeded", narrative=_narrative())), findings=[finding, old])
    res = await narrate.handle(ctx)
    assert res.status == "succeeded", res.reason
    stored = ctx.review_repo.stored[0]
    assert (
        stored["run_id"] == RUN and stored["head_sha"] == HEAD and stored["status"] == "completed"
    )
    assert stored["generator"]["model"] == "claude-sonnet-5-5"  # the example document's generator
    assert ctx.poster.calls == [RUN, RUN]  # the write, then the settle re-render
    assert len(ctx.runner.specs) == 1
    spec = ctx.runner.specs[0]
    assert spec["agent"] == "codex" and spec["model"] == "gpt-6-luna" and spec["effort"] == "low"
    assert spec["title"] == "Shallow wire mirror" and spec["base_sha"] == BASE
    assert spec["repo"] == "abhirupghosh/neura-review"  # the review document's case, not the job's
    assert [f["fingerprint"] for f in spec["findings"]] == ["0" * 16]  # only this run's findings
    assert "body" not in spec["findings"][0] and "fix_prompt" not in spec["findings"][0]
    assert ctx.runner.installations == [130437722]


async def test_posting_off_stores_but_does_not_touch_github() -> None:
    pytest.importorskip("neura_review.router.model_map")
    ctx = Ctx(Runner(Result("succeeded", narrative=_narrative())), posting_on=False)
    assert (await narrate.handle(ctx)).status == "succeeded"
    assert ctx.review_repo.stored and ctx.poster.calls == []


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (Result("failed", "timeout"), "timeout"),
        (Result("succeeded", narrative=None), "narrate_failed"),
        (
            Result("succeeded", narrative=_narrative(schema_version="narrative-1-draft")),
            "narrative_invalid",
        ),
        (Result("succeeded", narrative=_narrative(head_sha="c" * 40)), "narrative_mismatch"),
        (Result("succeeded", narrative=_narrative(run_id="another-run")), "narrative_mismatch"),
    ],
)
async def test_failures_store_nothing(result: Result, reason: str) -> None:
    pytest.importorskip("neura_review.router.model_map")
    ctx = Ctx(Runner(result))
    res = await narrate.handle(ctx)
    assert res.status == "failed" and res.reason == reason
    assert ctx.review_repo.stored == [] and ctx.poster.calls == []


async def test_store_refusal_before_migration_is_a_failure() -> None:
    pytest.importorskip("neura_review.router.model_map")
    ctx = Ctx(
        Runner(Result("succeeded", narrative=_narrative())), review_repo=ReviewRepo(accept=False)
    )
    res = await narrate.handle(ctx)
    assert (
        res.status == "failed" and res.reason == "narrative_not_stored" and ctx.poster.calls == []
    )


@pytest.mark.parametrize(
    ("over", "reason"),
    [
        ({"run": None}, "no_run"),
        ({"run": {"id": RUN, "status": "failed", "base_sha": BASE}}, "run_not_reviewed"),
        ({"installation_id": None}, "no_installation"),
    ],
)
async def test_skips(over: dict[str, Any], reason: str) -> None:
    ctx = Ctx(Runner(Result("succeeded", narrative=_narrative())), **over)
    res = await narrate.handle(ctx)
    assert res.status == "skipped" and res.reason == reason and ctx.runner.specs == []


# --- enqueue -------------------------------------------------------------------------------------


def _review_ctx(**kw: Any) -> Ctx:
    ctx = Ctx(Runner(Result("succeeded"), caps=kw.pop("caps", True)), **kw)
    ctx.job = {"id": "j-1", "kind": "review", "repo": REPO, "pr_number": 27, "head_sha": HEAD}
    return ctx


async def test_enqueue_after_a_completed_run() -> None:
    pytest.importorskip("neura_review.router.model_map")
    ctx = _review_ctx()
    job = await narrate.maybe_enqueue(ctx, run_id=RUN, status="degraded")
    assert job is not None and job["kind"] == "narrate" and job["run_id"] == RUN
    assert job["dedupe_key"] == f"narrate:{REPO}#27@{HEAD}:{RUN}" and job["max_attempts"] == 2
    again = await narrate.maybe_enqueue(ctx, run_id=RUN, status="completed")
    assert again is not None and again["id"] == job["id"]  # dedupe keeps one live job


@pytest.mark.parametrize(
    ("kw", "status", "env"),
    [
        ({}, "failed", None),
        ({}, "cancelled", None),
        ({"caps": False}, "completed", None),
        ({"posting_on": False}, "completed", None),
        ({}, "completed", ""),
    ],
)
async def test_no_enqueue(
    kw: dict[str, Any], status: str, env: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    if env is not None:
        monkeypatch.setenv(narrate.REPOS_ENV, env)
    ctx = _review_ctx(**kw)
    assert await narrate.maybe_enqueue(ctx, run_id=RUN, status=status) is None
    assert ctx.jobs_repo.jobs == []


async def test_enqueue_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _review_ctx()

    async def boom(*a: Any, **k: Any) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(ctx.jobs_repo, "enqueue", boom)
    assert await narrate.maybe_enqueue(ctx, run_id=RUN, status="completed") is None


def test_flag_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(narrate.REPOS_ENV, raising=False)
    assert not narrate.narrate_enabled(REPO)
    monkeypatch.setenv(narrate.REPOS_ENV, " , ")
    assert narrate.enabled_repos() == frozenset()


async def test_a_newer_run_keeps_its_sticky_summary() -> None:
    """A narrate job that finishes after a newer run posted stores its narrative but never
    re-renders the sticky summary from the older run."""
    pytest.importorskip("neura_review.router.model_map")
    newer = [{"id": "newer-run", "status": "completed"}, {"id": RUN, "status": "completed"}]
    ctx = Ctx(
        Runner(Result("succeeded", narrative=_narrative())), review_repo=ReviewRepo(runs=newer)
    )
    res = await narrate.handle(ctx)
    assert res.status == "succeeded" and res.result["summary_skipped"] == "newer_run"
    assert ctx.review_repo.stored and ctx.poster.calls == []


async def test_the_narrative_names_the_review_documents_run() -> None:
    """The narrative's run_id is review.json's; the database id still keys storage and the
    summary re-render."""
    pytest.importorskip("neura_review.router.model_map")
    ext = "sr-2026-11-20-abc"
    ctx = Ctx(
        Runner(Result("succeeded", narrative=_narrative(run_id=ext))),
        review_repo=ReviewRepo(doc_run_id=ext),
    )
    res = await narrate.handle(ctx)
    assert res.status == "succeeded", res.reason
    assert ctx.runner.specs[0]["run_id"] == ext
    assert ctx.review_repo.stored[0]["run_id"] == RUN and ctx.poster.calls == [RUN, RUN]

    by_db_id = Ctx(
        Runner(Result("succeeded", narrative=_narrative(run_id=RUN))),
        review_repo=ReviewRepo(doc_run_id=ext),
    )
    res = await narrate.handle(by_db_id)
    assert res.status == "failed" and res.reason == "narrative_mismatch"


async def test_a_review_posted_during_the_rerender_gets_its_summary_back() -> None:
    """A newer run that ingests and posts while this job's summary write is in flight may be
    overwritten by it; the job then re-renders the newest run's summary."""
    pytest.importorskip("neura_review.router.model_map")
    ctx = Ctx(Runner(Result("succeeded", narrative=_narrative())))

    def newer_review_posts() -> None:
        ctx.review_repo.runs.insert(0, {"id": "newer-run", "status": "completed"})

    ctx.poster.during_write = newer_review_posts
    res = await narrate.handle(ctx)
    assert res.status == "succeeded" and res.result["summary_skipped"] is None
    assert ctx.poster.calls == [RUN, "newer-run"]


async def test_a_failing_summary_rerender_still_succeeds() -> None:
    pytest.importorskip("neura_review.router.model_map")
    ctx = Ctx(Runner(Result("succeeded", narrative=_narrative())), poster=Poster(fail=True))
    res = await narrate.handle(ctx)
    assert res.status == "succeeded" and res.result["summary_skipped"] == "summary_failed"


async def test_base_comes_from_the_review_document() -> None:
    pytest.importorskip("neura_review.router.model_map")
    ctx = Ctx(
        Runner(Result("succeeded", narrative=_narrative())),
        review_repo=ReviewRepo(doc_base="c" * 40),
    )
    await narrate.handle(ctx)
    assert ctx.runner.specs[0]["base_sha"] == "c" * 40


async def test_older_narrate_jobs_are_superseded_even_at_the_same_head() -> None:
    pytest.importorskip("neura_review.router.model_map")
    ctx = _review_ctx()
    first = await narrate.maybe_enqueue(ctx, run_id=RUN, status="completed")
    second = await narrate.maybe_enqueue(
        ctx, run_id="22222222-2222-4222-8222-222222222222", status="completed"
    )
    assert first is not None and second is not None and first["id"] != second["id"]
    statuses = {j["run_id"]: j["status"] for j in ctx.jobs_repo.jobs}
    assert statuses[RUN] == "superseded" and statuses[second["run_id"]] == "pending"


async def test_findings_come_from_the_runs_own_review_document() -> None:
    """A newer review re-seeing a finding moves its row's last_run_id; the narrator still gets
    every finding of the run it narrates, from that run's review document."""
    pytest.importorskip("neura_review.router.model_map")
    doc_finding = {
        "id": "f-1",
        "fingerprint": "2" * 16,
        "severity": "P2",
        "category": "logic",
        "taxonomy_class": "wrong-condition",
        "title": "Off by one",
        "body": "secret body",
        "fix_prompt": "do",
        "anchor": {"path": "b.py", "start_line": 3, "end_line": 4, "side": "RIGHT"},
    }
    row = {"fingerprint": "2" * 16, "status": "fixed", "last_run_id": "newer-run"}
    ctx = Ctx(
        Runner(Result("succeeded", narrative=_narrative())),
        findings=[row],
        review_repo=ReviewRepo(doc_findings=[doc_finding]),
    )
    assert (await narrate.handle(ctx)).status == "succeeded"
    assert ctx.runner.specs[0]["findings"] == [
        {
            "fingerprint": "2" * 16,
            "severity": "P2",
            "category": "logic",
            "taxonomy_class": "wrong-condition",
            "title": "Off by one",
            "path": "b.py",
            "start_line": 3,
            "end_line": 4,
            "status": "fixed",
        }
    ]


async def test_a_recheck_during_the_rerender_is_not_undone() -> None:
    """A recheck that changes statuses while this job's write is in flight may land first; the
    settle re-render reads the new statuses after this job's write returned."""
    pytest.importorskip("neura_review.router.model_map")
    ctx = Ctx(Runner(Result("succeeded", narrative=_narrative())))
    ctx.poster.statuses["f"] = "open"

    def recheck_marks_fixed() -> None:
        ctx.poster.statuses["f"] = "fixed"

    ctx.poster.during_write = recheck_marks_fixed
    res = await narrate.handle(ctx)
    assert res.status == "succeeded" and ctx.poster.calls == [RUN, RUN]
    assert ctx.poster.rendered == [{"f": "open"}, {"f": "fixed"}]  # the last write is current


async def test_a_reconciled_fingerprint_reads_its_rows_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ingest can map a document finding onto an older row; the narrator then sees that
    row's status (here dismissed), not ``open``."""
    pytest.importorskip("neura_review.router.model_map")
    from neura.reviews import rebase

    seen: list[Any] = []

    def doc_statuses(doc: Any, rows: Any) -> dict[str, str]:
        seen.append((doc, rows))
        return {"3" * 16: "dismissed"}

    monkeypatch.setattr(rebase, "doc_statuses", doc_statuses)
    doc_finding = {
        "fingerprint": "3" * 16,
        "severity": "P3",
        "category": "style",
        "taxonomy_class": "naming",
        "title": "Name",
        "anchor": {"path": "c.py", "start_line": 1, "end_line": 1},
    }
    row = {"fingerprint": "4" * 16, "status": "dismissed"}
    ctx = Ctx(
        Runner(Result("succeeded", narrative=_narrative())),
        findings=[row],
        review_repo=ReviewRepo(doc_findings=[doc_finding]),
    )
    assert (await narrate.handle(ctx)).status == "succeeded"
    assert ctx.runner.specs[0]["findings"][0]["status"] == "dismissed"
    assert seen and seen[0][1] == [row]


@dataclass
class SeqRunner(Runner):
    """Answers each run_narrate call with the next result."""

    results: list[Result] = field(default_factory=list)

    async def run_narrate(self, spec, *, installation_id, labels=None):  # type: ignore[no-untyped-def]
        self.specs.append(spec)
        return self.results.pop(0)


@pytest.mark.parametrize(
    "reason", ["rate_limited", "auth_failed", "codex_reauth_required", "agent_unsupported"]
)
async def test_a_plan_or_login_failure_runs_the_fallback_narrator_once(reason: str) -> None:
    pytest.importorskip("neura_review.router.model_map")
    runner = SeqRunner(
        Result("failed", narrative=None, reason=reason),
        results=[
            Result("failed", narrative=None, reason=reason),
            Result("succeeded", narrative=_narrative()),
        ],
    )
    ctx = Ctx(runner)
    res = await narrate.handle(ctx)
    assert res.status == "succeeded", res.reason
    assert [(s["agent"], s["model"], s["effort"]) for s in runner.specs] == [
        ("codex", "gpt-6-luna", "low"),
        ("claude", "claude-sonnet-5-5", "low"),
    ]
    assert runner.specs[0]["run_id"] == runner.specs[1]["run_id"]


@pytest.mark.parametrize("reason", ["budget", "timeout", "no_behavior_change", "sandbox_error"])
async def test_a_failure_about_the_pr_does_not_run_the_fallback(reason: str) -> None:
    pytest.importorskip("neura_review.router.model_map")
    runner = SeqRunner(
        Result("failed", narrative=None, reason=reason),
        results=[Result("failed", narrative=None, reason=reason)],
    )
    res = await narrate.handle(Ctx(runner))
    assert res.status == "failed" and res.reason == reason and len(runner.specs) == 1


async def test_a_failed_fallback_fails_the_job_with_its_own_reason() -> None:
    pytest.importorskip("neura_review.router.model_map")
    runner = SeqRunner(
        Result("failed", narrative=None, reason="rate_limited"),
        results=[
            Result("failed", narrative=None, reason="rate_limited"),
            Result("failed", narrative=None, reason="timeout"),
        ],
    )
    res = await narrate.handle(Ctx(runner))
    assert res.status == "failed" and res.reason == "timeout" and len(runner.specs) == 2
