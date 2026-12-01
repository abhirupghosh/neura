"""The review job after a retarget or a rebase of a stacked PR (owner decision 3), end to end
over fakes and a real git stack."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from neura.db.models.review import NewReviewJob, ReviewRepoSettings
from neura.reviews import rebase
from neura.reviews.fingerprint import fingerprint
from neura.reviews.handlers import JobContext, handle_review
from tests.reviews.fakes import FakeJobsRepo
from tests.reviews.git_stack import B, Stack, commit, edit, git
from tests.reviews.helpers import finding, review_doc

REPO = "abhirupghosh/platform"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in (
        "REVIEW_RETARGET",
        "REVIEW_DELTA_ROUNDS",
        "REVIEW_CROSS_LAYER",
        "REVIEW_STAGING_ENSEMBLE",
    ):
        monkeypatch.delenv(name, raising=False)


def _f(path: str, line: int, code: str) -> dict:
    f = finding(0, path=path, start_line=line, end_line=line, side="RIGHT", existing_code=code)
    f["fingerprint"] = fingerprint(f)
    return f


class Runner:
    """Decides the rescope for real (``rebase.decide_scope`` on the git stack)."""

    def __init__(self, mirror: Path, doc: dict | None = None) -> None:
        self.mirror = mirror
        self.doc = doc
        self.prepared: list[dict[str, Any]] = []
        self.ran = 0

    async def pr_base_ref(self, installation_id, repo, pr_number):
        from neura.reviews.runner_bridge import BaseRefLookup

        return BaseRefLookup(ref="feat/parent", status=200)

    async def prepare_review(self, **kw):
        self.prepared.append(kw)
        scope = kw.get("scope")
        decision = (
            rebase.decide_scope(self.mirror, scope, kw["base_sha"], kw["head_sha"])
            if scope is not None
            else None
        )
        return SimpleNamespace(
            job=SimpleNamespace(mirror=self.mirror, head_sha=kw["head_sha"]),
            mirror=self.mirror,
            reviewer="codex",
            choice=None,
            scope=decision,
            skip=decision.skip if decision is not None else None,
            cleanup=lambda: None,
        )

    async def run_review(self, prepared, *, labels):
        self.ran += 1
        return SimpleNamespace(
            status="completed",
            review=self.doc,
            usage=SimpleNamespace(
                input_tokens=10,
                output_tokens=5,
                cache_write_tokens=0,
                cache_read_tokens=0,
                turns=1,
                cost_usd=None,
            ),
            session=None,
            sandbox={},
        )


class FreshPR:
    """The uncached PR read a retarget job makes for the PR's current base."""

    def __init__(self, head: str, base: str) -> None:
        self.pr = {"state": "open", "head": {"sha": head}, "base": {"sha": base, "ref": "staging"}}

    async def resolve(self, install, repo, number):
        return None  # no stack known: no parent layer

    async def pull(self, install, repo, number):
        return self.pr


class Reviews:
    def __init__(self, previous: dict, status: str = "completed") -> None:
        self.previous = previous
        self.status = status
        self.ingested: list[dict] = []
        self.moved: list[tuple[str, int, int, str]] = []
        self.seen: list[tuple[list[str], str]] = []

    async def list_runs(self, *, repo, pr_number, tenant_id=""):
        return [{"id": "prev-run", "status": self.status}]

    async def get_review_doc(self, run_id, *, tenant_id=""):
        return self.previous if run_id == "prev-run" else None

    async def list_findings(self, *, repo, pr_number, tenant_id=""):
        return []

    async def ingest_run(self, run, findings, *, tenant_id):
        self.ingested.append(run.review_doc)
        return SimpleNamespace(run={"id": f"new-{len(self.ingested)}"}, created=True)

    async def move_finding_anchor(
        self, finding_id, *, start_line, end_line, head_sha, source, tenant_id=""
    ):
        self.moved.append((finding_id, start_line, end_line, source))
        return True

    async def mark_findings_seen(self, finding_ids, *, head_sha, tenant_id=""):
        self.seen.append((list(finding_ids), head_sha))
        return len(finding_ids)


class Poster:
    def __init__(self) -> None:
        self.published: list[str] = []
        self.checks: list[tuple] = []

    async def publish_review(self, run_id, *, skip_inline=()):
        self.published.append(run_id)
        self.skipped_inline = list(skip_inline)

    async def set_check(self, run_id, state, conclusion):
        self.checks.append((run_id, state, conclusion))
        return 1


async def _context(
    stack: Stack,
    *,
    head: str,
    base: str,
    runner: Runner,
    reviews: Reviews,
    retarget: bool = False,
    findings: list[dict] | None = None,
) -> tuple[JobContext, FakeJobsRepo, Poster]:
    jobs = FakeJobsRepo()
    run = None
    if retarget:
        key = rebase.retarget_dedupe_key(REPO, 7, head, base)
        if getattr(runner, "stack_resolver", None) is None:
            runner.stack_resolver = FreshPR(head, base)
    else:
        key = f"review:{REPO}#7@{head}"
        run = {
            "id": "run-new",
            "repo": REPO,
            "pr_number": 7,
            "head_sha": head,
            "base_sha": base,
            "status": "queued",
            "mode": "incremental",
            "trigger": "synchronize",
        }
        jobs.runs["run-new"] = run
    created = await jobs.enqueue(
        NewReviewJob(
            kind="review",
            repo=REPO,
            pr_number=7,
            head_sha=head,
            dedupe_key=key,
            run_id=run["id"] if run else None,
        )
    )
    job = created.job
    job["status"] = "running"
    poster = Poster()
    ctx = JobContext(
        job=job,
        run=run,
        findings=findings or [],
        inbox=None,
        settings=ReviewRepoSettings.defaults(REPO),
        installation_id=1,
        runner=runner,  # type: ignore[arg-type]
        poster=poster,
        sessions=None,
        now=datetime.now(UTC),
        jobs_repo=jobs,
        review_repo=reviews,
        tenant_id="platform",
        worker_id="w",
        extras={"base_sha": base},
    )
    return ctx, jobs, poster


@pytest.fixture
def stack(tmp_path: Path) -> Stack:
    return Stack(tmp_path)


def _previous(stack: Stack) -> dict:
    return {**review_doc(head_sha=stack.child, number=7), "base_sha": stack.parent}


async def test_a_retarget_with_no_change_of_its_own_runs_no_review(stack: Stack) -> None:
    new_base = stack.squash_parent()
    runner = Runner(stack.repo)
    reviews = Reviews(_previous(stack))
    ctx, jobs, poster = await _context(
        stack, head=stack.child, base=new_base, runner=runner, reviews=reviews, retarget=True
    )
    jobs.reviewed_heads.add(stack.child)  # the head dedupe must not stop a retarget job
    result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", rebase.NO_OWN_CHANGE)
    assert runner.ran == 0 and reviews.ingested == [] and poster.published == []
    [kw] = runner.prepared
    assert kw["mode"] == "incremental"
    assert kw["scope"] == rebase.ScopeRequest(stack.parent, stack.child, force=True)
    assert result.result["rescope"]["reason"] == "retarget"


async def test_a_retarget_job_after_a_newer_push_is_superseded(stack: Stack) -> None:
    runner = Runner(stack.repo)
    ctx, jobs, _ = await _context(
        stack,
        head=stack.child,
        base="d" * 40,
        runner=runner,
        reviews=Reviews(_previous(stack)),
        retarget=True,
    )
    jobs.runs["later"] = {"id": "later", "head_sha": "e" * 40}
    result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", "superseded_by_push")
    assert runner.prepared == []


async def test_the_rebase_push_after_a_squash_merge_reviews_nothing_and_moves_findings(
    stack: Stack,
) -> None:
    stack.checkout("staging")
    commit(stack.repo, "insert above the child's line", b__py=["new 1", *B])
    new_base = stack.squash_parent()
    head = stack.rebase_child_onto(new_base)
    runner = Runner(stack.repo)
    reviews = Reviews(_previous(stack))
    row = {
        "id": "row-1",
        "fingerprint": "f1",
        "status": "open",
        "path": "b.py",
        "start_line": 10,
        "end_line": 10,
        "side": "RIGHT",
        "existing_code": "b child change",
        "last_seen_head_sha": stack.child,
    }
    # The parent's line is at the same place on the new head: verified, not moved.
    kept = {
        **row,
        "id": "row-2",
        "fingerprint": "f2",
        "path": "a.py",
        "start_line": 5,
        "end_line": 5,
        "existing_code": "a parent change",
    }
    ctx, jobs, poster = await _context(
        stack, head=head, base=new_base, runner=runner, reviews=reviews, findings=[row, kept]
    )
    result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", rebase.NO_OWN_CHANGE)
    assert runner.ran == 0
    # The earlier review is recorded at the new head (its ingest fulfils the queued run).
    [restack] = reviews.ingested
    assert restack["head_sha"] == head and restack["base_sha"] == new_base
    assert result.result["restack_run_id"] == "new-1"
    assert jobs.runs["run-new"]["status"] != "superseded"
    assert poster.checks[-1] == ("run-new", "completed", "neutral")
    assert reviews.moved == [("row-1", 11, 11, "rebase")]
    assert reviews.seen == [(["row-2"], head)]


async def test_a_rebase_with_own_changes_reviews_only_them(stack: Stack) -> None:
    new_base = stack.squash_parent()
    stack.rebase_child_onto(new_base)
    head = commit(stack.repo, "fix", b__py=edit(stack.child_lines, 20, "b more"))
    doc = review_doc(
        run_id="run-rescoped",
        head_sha=head,
        number=7,
        findings=[_f("b.py", 20, "b more"), _f("a.py", 5, "a parent change")],
    )
    runner = Runner(stack.repo, doc)
    reviews = Reviews(_previous(stack))
    ctx, _, poster = await _context(stack, head=head, base=new_base, runner=runner, reviews=reviews)
    result = await handle_review(ctx)
    assert result.status == "succeeded" and runner.ran == 1
    [ingested] = reviews.ingested
    assert [f["anchor"]["path"] for f in ingested["findings"]] == ["b.py"]
    assert "not raised again" in ingested["summary"]
    assert "reviewed the 1 file(s)" in ingested["summary"]
    assert result.result["rescope"]["files"] == ["b.py"]
    assert [d["path"] for d in result.result["rescope"]["dropped"]] == ["a.py"]
    assert poster.published == ["new-1"]


async def test_a_plain_push_reviews_only_the_files_it_changed(stack: Stack) -> None:
    """Delta-only rounds (LIVE-CONTRACT A9): a push adding c.py reviews c.py, not b.py again."""
    head = commit(stack.repo, "add c", c__py=["c one", "c two"])
    still_open = _f("b.py", 10, "b child change")
    previous = {
        **review_doc(head_sha=stack.child, number=7, findings=[still_open]),
        "base_sha": stack.parent,
    }
    new_finding = _f("c.py", 1, "c one")
    doc = review_doc(
        run_id="run-push",
        head_sha=head,
        number=7,
        findings=[new_finding, _f("b.py", 2, "b line 2")],
    )
    runner = Runner(stack.repo, doc)
    reviews = Reviews(previous)
    rows = [_row(previous["findings"][0], "open")]
    ctx, _, poster = await _context(
        stack, head=head, base=stack.parent, runner=runner, reviews=reviews, findings=rows
    )
    result = await handle_review(ctx)
    assert result.status == "succeeded" and runner.ran == 1
    assert runner.prepared[0]["scope"].delta is True
    rescope = result.result["rescope"]
    assert rescope["reason"] == rebase.PUSH and rescope["files"] == ["c.py"]
    assert [d["path"] for d in rescope["dropped"]] == ["b.py"]  # outside the push
    [ingested] = reviews.ingested
    carried_fp = previous["findings"][0]["fingerprint"]
    assert [f["fingerprint"] for f in ingested["findings"]] == [
        new_finding["fingerprint"],
        carried_fp,
    ]
    assert rescope["carried"] == [carried_fp] and poster.skipped_inline == [carried_fp]
    assert "Incremental review: reviewed the 1 file(s)" in ingested["summary"]
    assert "Base change" not in ingested["summary"]
    assert poster.published == ["new-1"]


async def test_delta_rounds_off_keeps_full_incremental_rounds(stack: Stack, monkeypatch) -> None:
    monkeypatch.setenv("REVIEW_DELTA_ROUNDS", "off")
    head = commit(stack.repo, "more", b__py=edit(stack.child_lines, 25, "b push"))
    doc = review_doc(run_id="run-plain", head_sha=head, number=7, findings=[])
    runner = Runner(stack.repo, doc)
    reviews = Reviews(_previous(stack))
    ctx, _, _ = await _context(stack, head=head, base=stack.parent, runner=runner, reviews=reviews)
    result = await handle_review(ctx)
    assert result.status == "succeeded"
    assert runner.prepared[0]["scope"].delta is False
    assert result.result["rescope"]["applies"] is False
    assert result.result["rescope"]["reason"] == "linear_push"
    assert "Incremental review" not in reviews.ingested[0]["summary"]


async def test_delta_rounds_off_still_narrows_a_rebase(stack: Stack, monkeypatch) -> None:
    monkeypatch.setenv("REVIEW_DELTA_ROUNDS", "off")
    new_base = stack.squash_parent()
    stack.rebase_child_onto(new_base)
    head = commit(stack.repo, "fix", b__py=edit(stack.child_lines, 20, "b more"))
    runner = Runner(stack.repo, review_doc(run_id="r", head_sha=head, number=7, findings=[]))
    ctx, _, _ = await _context(
        stack, head=head, base=new_base, runner=runner, reviews=Reviews(_previous(stack))
    )
    result = await handle_review(ctx)
    assert result.result["rescope"]["reason"] == "rebased"
    assert result.result["rescope"]["files"] == ["b.py"]


async def test_a_plain_push_with_no_change_of_its_own_reviews_nothing(stack: Stack) -> None:
    git(stack.repo, "commit", "-q", "--allow-empty", "-m", "empty")
    head = git(stack.repo, "rev-parse", "HEAD")
    runner = Runner(stack.repo)
    reviews = Reviews(_previous(stack))
    ctx, jobs, poster = await _context(
        stack, head=head, base=stack.parent, runner=runner, reviews=reviews
    )
    result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", rebase.NO_OWN_CHANGE)
    assert runner.ran == 0 and poster.published == []
    # The earlier review carries over to the new head, so the head counts as reviewed.
    [restack] = reviews.ingested
    assert restack["head_sha"] == head and restack["mode"] == "incremental"
    assert result.result["restack_run_id"] == "new-1"


@pytest.mark.parametrize("how", ["opened", "review_full_command", "review_command"])
async def test_a_full_review_or_a_command_is_never_narrowed(stack: Stack, how: str) -> None:
    head = commit(stack.repo, "add c", c__py=["c one"])
    runner = Runner(stack.repo, review_doc(run_id="run-full", head_sha=head, number=7))
    ctx, jobs, _ = await _context(
        stack, head=head, base=stack.parent, runner=runner, reviews=Reviews(_previous(stack))
    )
    if how != "review_command":
        jobs.runs["run-new"]["mode"] = "full"
    if how != "opened":
        ctx = replace(ctx, job={**ctx.job, "dedupe_key": ctx.job["dedupe_key"] + ":command"})
    result = await handle_review(ctx)
    assert result.status == "succeeded" and runner.ran == 1
    assert "scope" not in runner.prepared[0]
    assert "rescope" not in (result.result or {})


async def test_the_first_review_of_a_pr_is_never_narrowed(stack: Stack) -> None:
    class NoRuns(Reviews):
        async def list_runs(self, **kw):
            return []

    runner = Runner(stack.repo, review_doc(run_id="run-1", head_sha=stack.child, number=7))
    ctx, _, _ = await _context(
        stack, head=stack.child, base=stack.parent, runner=runner, reviews=NoRuns({})
    )
    result = await handle_review(ctx)
    assert result.status == "succeeded" and runner.ran == 1
    assert "scope" not in runner.prepared[0]


def _coverage_failed(stack: Stack) -> dict:
    return {
        **_previous(stack),
        "status": "degraded",
        "status_reason": "coverage_failed",
        "coverage": [
            {"path": "a.py", "status": "reviewed", "reason": None},
            {"path": "b.py", "status": "failed", "reason": "in no shard (the 4-run ceiling)"},
        ],
    }


async def test_a_push_after_a_coverage_failed_review_adds_its_unreviewed_files(
    stack: Stack,
) -> None:
    head = commit(stack.repo, "add c", c__py=["c one"])
    runner = Runner(stack.repo, review_doc(run_id="r", head_sha=head, number=7, findings=[]))
    reviews = Reviews(_coverage_failed(stack), status="degraded")
    ctx, _, _ = await _context(stack, head=head, base=stack.parent, runner=runner, reviews=reviews)
    result = await handle_review(ctx)
    assert result.status == "succeeded" and runner.ran == 1
    assert runner.prepared[0]["scope"].missed == ("b.py",)
    assert result.result["rescope"]["files"] == ["b.py", "c.py"]
    assert result.result["rescope"]["missed_count"] == 1


async def test_a_push_after_a_coverage_failed_review_missing_a_file_runs_unscoped(
    stack: Stack,
) -> None:
    head = commit(stack.repo, "add c", c__py=["c one"])
    previous = _coverage_failed(stack)
    previous["coverage"] = [{"path": "a.py", "status": "failed", "reason": "timeout"}]  # no b.py
    runner = Runner(stack.repo, review_doc(run_id="r", head_sha=head, number=7, findings=[]))
    reviews = Reviews(previous, status="degraded")
    ctx, _, _ = await _context(stack, head=head, base=stack.parent, runner=runner, reviews=reviews)
    result = await handle_review(ctx)
    assert result.status == "succeeded" and runner.ran == 1
    assert result.result["rescope"]["applies"] is False
    assert result.result["rescope"]["reason"] == rebase.BASELINE_DEGRADED


async def test_a_rebase_after_a_coverage_failed_review_runs_unscoped(stack: Stack) -> None:
    new_base = stack.squash_parent()
    head = stack.rebase_child_onto(new_base)
    runner = Runner(stack.repo, review_doc(run_id="r", head_sha=head, number=7, findings=[]))
    reviews = Reviews(_coverage_failed(stack), status="degraded")
    ctx, _, _ = await _context(stack, head=head, base=new_base, runner=runner, reviews=reviews)
    result = await handle_review(ctx)
    assert result.status == "succeeded" and runner.ran == 1
    assert result.result["rescope"]["applies"] is False
    assert result.result["rescope"]["reason"] == rebase.BASELINE_DEGRADED


async def test_the_kill_switch_keeps_todays_review(stack: Stack, monkeypatch) -> None:
    monkeypatch.setenv("REVIEW_RETARGET", "off")
    head = commit(stack.repo, "more", b__py=edit(stack.child_lines, 25, "b push"))
    runner = Runner(stack.repo, review_doc(run_id="r", head_sha=head, number=7, findings=[]))
    ctx, _, _ = await _context(
        stack, head=head, base=stack.parent, runner=runner, reviews=Reviews(_previous(stack))
    )
    await handle_review(ctx)
    assert "scope" not in runner.prepared[0]


async def test_a_retarget_job_never_falls_back_to_a_full_review(stack: Stack) -> None:
    # The previous review's base can no longer be fetched: the rescope cannot decide.
    previous = {**_previous(stack), "base_sha": "f" * 40}
    runner = Runner(stack.repo)
    ctx, _, _ = await _context(
        stack,
        head=stack.child,
        base=stack.squash_parent(),
        runner=runner,
        reviews=Reviews(previous),
        retarget=True,
    )
    result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", "retarget_previous_state_unavailable")
    assert runner.ran == 0


async def test_a_retarget_job_without_a_previous_review_runs_nothing(stack: Stack) -> None:
    class NoRuns(Reviews):
        async def list_runs(self, **kw):
            return []

    runner = Runner(stack.repo)
    ctx, _, _ = await _context(
        stack,
        head=stack.child,
        base=stack.squash_parent(),
        runner=runner,
        reviews=NoRuns({}),
        retarget=True,
    )
    result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", "retarget_no_previous_review")
    assert runner.prepared == []


async def test_a_rebase_reanchors_findings_last_seen_before_the_previous_head(
    stack: Stack,
) -> None:
    # Finding raised at the child's first head; a later incremental review (prev_head) did not
    # restate it, so its row still holds the first head's lines.
    first = stack.child
    later = commit(stack.repo, "unrelated", c__py=["c"])
    stack.child = later
    stack.checkout("staging")
    commit(stack.repo, "insert above the child's line", b__py=["new 1", *B])
    new_base = stack.squash_parent()
    head = stack.rebase_child_onto(new_base)
    previous = {**review_doc(head_sha=later, number=7), "base_sha": stack.parent}
    reviews = Reviews(previous)
    row = {
        "id": "row-old",
        "fingerprint": "f-old",
        "status": "open",
        "path": "b.py",
        "start_line": 10,
        "end_line": 10,
        "side": "RIGHT",
        "existing_code": "b child change",
        "last_seen_head_sha": first,
    }
    runner = Runner(stack.repo)
    ctx, _, _ = await _context(
        stack, head=head, base=new_base, runner=runner, reviews=reviews, findings=[row]
    )
    await handle_review(ctx)
    assert reviews.moved == [("row-old", 11, 11, "rebase")]
    assert first in runner.prepared[0]["extra_refs"]


class StackResolver:
    def __init__(self, stack: Stack) -> None:
        from neura.github.stack import StackEntry, StackResolution

        def entry(number, base, head, pos, sha, current=False):
            return StackEntry(
                number,
                "",
                "open",
                head,
                base,
                "dev",
                f"https://github.com/{REPO}/pull/{number}",
                current,
                pos,
                sha,
                stack.base0 if number == 6 else stack.parent,
            )

        self.res = StackResolution(
            [
                entry(6, "staging", "parent", 0, stack.parent),
                entry(7, "parent", "child", 1, stack.child, True),
            ],
            "main",
            False,
            False,
        )
        self.head = stack.parent

    async def resolve(self, install, repo, number):
        return self.res

    async def pull(self, install, repo, number):
        return {"state": "open", "head": {"sha": self.head}}


async def test_the_review_job_posts_parent_layer_findings_on_the_parent(stack: Stack) -> None:
    """Decision 4 end to end through handle_review: refs fetched, finding moved, summary line."""
    doc = review_doc(
        run_id="run-child",
        head_sha=stack.child,
        number=7,
        findings=[_f("a.py", 5, "a parent change"), _f("b.py", 10, "b child change")],
    )
    parent_doc = review_doc(run_id="run-parent", head_sha=stack.parent, number=6, findings=[])

    class Both(Reviews):
        async def list_runs(self, *, repo, pr_number, tenant_id=""):
            if pr_number == 6:
                return [{"id": "parent-run", "status": "completed", "head_sha": stack.parent}]
            return await super().list_runs(repo=repo, pr_number=pr_number)

        async def get_review_doc(self, run_id, *, tenant_id=""):
            return parent_doc if run_id == "parent-run" else await super().get_review_doc(run_id)

    class StackedPoster(Poster):
        def __init__(self) -> None:
            super().__init__()
            self.stacked: list[str] = []

        async def publish_stacked(self, run_id):
            self.stacked.append(run_id)
            return SimpleNamespace(posted=True, reason=None)

    runner = Runner(stack.repo, doc)
    runner.stack_resolver = StackResolver(stack)
    reviews = Both(_previous(stack))
    ctx, _, _ = await _context(
        stack, head=stack.child, base=stack.parent, runner=runner, reviews=reviews
    )
    poster = StackedPoster()
    ctx = replace(ctx, poster=poster)
    result = await handle_review(ctx)
    assert result.status == "succeeded"
    assert stack.base0 in runner.prepared[0]["extra_refs"]
    parent_run, child_run = reviews.ingested
    assert parent_run["pr"]["number"] == 6 and child_run["pr"]["number"] == 7
    assert [f["anchor"]["path"] for f in child_run["findings"]] == ["b.py"]
    assert "Posted on [#6]" in child_run["summary"]
    assert poster.stacked == ["new-1"] and poster.published == ["new-2"]
    assert result.result["cross_layer"]["posted"]

    # A parent that moved on since the plan keeps the finding in the child's summary only.
    runner.stack_resolver.head = "9" * 40
    reviews.ingested.clear()
    ctx2, _, _ = await _context(
        stack, head=stack.child, base=stack.parent, runner=runner, reviews=reviews
    )
    ctx2 = replace(ctx2, poster=StackedPoster())
    await handle_review(ctx2)
    [child_only] = reviews.ingested
    assert "kept here: the parent changed during this review" in child_only["summary"]


async def test_a_retarget_job_never_starts_the_ensemble(stack: Stack) -> None:
    new_base = stack.squash_parent()
    runner = Runner(stack.repo)
    ctx, jobs, _ = await _context(
        stack,
        head=stack.child,
        base=new_base,
        runner=runner,
        reviews=Reviews(_previous(stack)),
        retarget=True,
    )
    await handle_review(ctx)
    assert "review_policy" not in (ctx.job.get("result") or {})
    assert "policy" not in runner.prepared[0]


async def test_a_retarget_job_takes_the_current_base_over_a_stale_row(stack: Stack) -> None:
    """A review running when the base changed re-created the head's run with the old base."""
    new_base = stack.squash_parent()
    runner = Runner(stack.repo)
    ctx, jobs, _ = await _context(
        stack,
        head=stack.child,
        base=new_base,
        runner=runner,
        reviews=Reviews(_previous(stack)),
        retarget=True,
    )
    jobs.runs["stale"] = {"id": "stale", "head_sha": stack.child, "base_sha": stack.parent}
    ctx = replace(ctx, extras={"base_sha": stack.parent})  # what latest_run_for_head returned
    result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", rebase.NO_OWN_CHANGE)
    assert runner.prepared[0]["base_sha"] == new_base
    assert jobs.runs["stale"]["base_sha"] == new_base


async def test_a_retarget_job_without_a_fresh_base_runs_nothing(stack: Stack) -> None:
    runner = Runner(stack.repo)

    class Unknown(FreshPR):
        async def pull(self, install, repo, number):
            return None

    runner.stack_resolver = Unknown(stack.child, "x")
    ctx, _, _ = await _context(
        stack,
        head=stack.child,
        base=stack.squash_parent(),
        runner=runner,
        reviews=Reviews(_previous(stack)),
        retarget=True,
    )
    result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", "retarget_base_unknown")
    assert runner.prepared == []


async def test_an_explicit_review_command_is_never_rescoped(stack: Stack) -> None:
    """After '@platform review' the bot replied 'Queued': it must review, not skip."""
    new_base = stack.squash_parent()
    head = stack.rebase_child_onto(new_base)
    doc = review_doc(run_id="run-cmd", head_sha=head, number=7, findings=[])
    runner = Runner(stack.repo, doc)
    ctx, _, _ = await _context(
        stack, head=head, base=new_base, runner=runner, reviews=Reviews(_previous(stack))
    )
    ctx = replace(ctx, job={**ctx.job, "dedupe_key": ctx.job["dedupe_key"] + ":command"})
    result = await handle_review(ctx)
    assert result.status == "succeeded" and runner.ran == 1
    assert "scope" not in runner.prepared[0]


async def test_an_ensemble_review_of_a_rebased_stacked_child_is_rescoped(
    stack: Stack, monkeypatch
) -> None:
    """A staging-bound stacked child under the ensemble gets the same file restriction."""
    from neura.reviews import staging

    policy = SimpleNamespace(
        id="e3-staging-v1", name="e3-staging", job_caps=lambda: {"time_s": 3600}
    )

    async def ensemble(ctx, settings=None):
        return staging.Plan(policy=policy, note={"staging": "ensemble"})

    monkeypatch.setattr(staging, "plan_review", ensemble)
    new_base = stack.squash_parent()
    stack.rebase_child_onto(new_base)
    head = commit(stack.repo, "fix", b__py=edit(stack.child_lines, 20, "b more"))
    doc = review_doc(run_id="run-ens", head_sha=head, number=7, findings=[])
    runner = Runner(stack.repo, doc)
    ctx, _, _ = await _context(
        stack, head=head, base=new_base, runner=runner, reviews=Reviews(_previous(stack))
    )
    await handle_review(ctx)
    kw = runner.prepared[0]
    assert kw["policy"] is policy and kw["scope"] == rebase.ScopeRequest(
        stack.parent, stack.child, delta=True
    )


async def test_a_retarget_whose_rescope_failed_ends_skipped_and_keeps_the_reaction(
    stack: Stack,
) -> None:
    class Failing(Runner):
        async def prepare_review(self, **kw):
            prepared = await super().prepare_review(**kw)
            prepared.scope = rebase.ScopeDecision(applies=False, reason="rescope_failed")
            prepared.skip = None
            return prepared

    class Reacting(Poster):
        def __init__(self) -> None:
            super().__init__()
            self.reactions: list[str] = []

        async def set_review_reaction(self, repo, pr, state, *, head_sha=None):
            self.reactions.append(state)

    new_base = stack.squash_parent()
    runner = Failing(stack.repo)
    ctx, _, _ = await _context(
        stack,
        head=stack.child,
        base=new_base,
        runner=runner,
        reviews=Reviews(_previous(stack)),
        retarget=True,
    )
    poster = Reacting()
    ctx = replace(ctx, poster=poster)
    result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", "retarget_rescope_failed")
    assert runner.ran == 0 and poster.reactions[-1] == "completed"


@pytest.mark.parametrize("baseline", ["degraded", "failed", "no_coverage"])
async def test_a_rebase_after_an_incomplete_review_is_not_narrowed(stack: Stack, baseline) -> None:
    from structlog.testing import capture_logs

    new_base = stack.squash_parent()
    head = stack.rebase_child_onto(new_base)
    previous = _previous(stack)
    if baseline == "no_coverage":
        previous = {**previous, "coverage": []}
    reviews = Reviews(previous, status="completed" if baseline == "no_coverage" else baseline)
    runner = Runner(stack.repo, review_doc(run_id="run-full", head_sha=head, number=7, findings=[]))
    ctx, _, _ = await _context(stack, head=head, base=new_base, runner=runner, reviews=reviews)
    with capture_logs() as logs:
        result = await handle_review(ctx)
    assert result.status == "succeeded" and runner.ran == 1
    assert "scope" not in runner.prepared[0]  # the files the earlier review missed get covered
    assert result.result["rescope"]["reason"] == rebase.BASELINE_DEGRADED
    assert any(e["event"] == rebase.BASELINE_DEGRADED for e in logs)


async def test_a_retarget_after_a_degraded_review_runs_unscoped(stack: Stack) -> None:
    new_base = stack.squash_parent()
    runner = Runner(
        stack.repo, review_doc(run_id="run-full", head_sha=stack.child, number=7, findings=[])
    )
    ctx, _, _ = await _context(
        stack,
        head=stack.child,
        base=new_base,
        runner=runner,
        reviews=Reviews(_previous(stack), status="degraded"),
        retarget=True,
    )
    result = await handle_review(ctx)
    assert result.status == "succeeded" and runner.ran == 1
    assert "scope" not in runner.prepared[0]


def _row(f: dict, status: str) -> dict:
    a = f["anchor"]
    return {
        "id": f"row-{status}",
        "fingerprint": f["fingerprint"],
        "status": status,
        "path": a["path"],
        "start_line": a["start_line"],
        "end_line": a["end_line"],
        "side": "RIGHT",
        "existing_code": a["existing_code"],
        "last_seen_head_sha": "0" * 40,
    }


async def test_a_narrowed_review_keeps_open_out_of_scope_findings_in_its_summary(
    stack: Stack,
) -> None:
    new_base = stack.squash_parent()
    stack.rebase_child_onto(new_base)
    head = commit(stack.repo, "fix", b__py=edit(stack.child_lines, 20, "b more"))
    still_open = _f("a.py", 20, "a line 20")  # a.py is outside the narrowed scope (b.py)
    dismissed = _f("a.py", 22, "a line 22")
    previous = {
        **review_doc(head_sha=stack.child, number=7, findings=[still_open, dismissed]),
        "base_sha": stack.parent,
    }
    new_finding = _f("b.py", 20, "b more")
    runner = Runner(
        stack.repo, review_doc(run_id="run-narrow", head_sha=head, number=7, findings=[new_finding])
    )
    reviews = Reviews(previous)
    rows = [_row(previous["findings"][0], "open"), _row(previous["findings"][1], "dismissed")]
    ctx, _, poster = await _context(
        stack, head=head, base=new_base, runner=runner, reviews=reviews, findings=rows
    )
    result = await handle_review(ctx)
    assert result.status == "succeeded"
    [doc] = reviews.ingested
    fps = [f["fingerprint"] for f in doc["findings"]]
    carried_fp = previous["findings"][0]["fingerprint"]
    assert carried_fp in fps  # still open: kept in the summary and score
    assert previous["findings"][1]["fingerprint"] not in fps  # cleared stays cleared
    assert new_finding["fingerprint"] in fps
    carried = next(f for f in doc["findings"] if f["fingerprint"] == carried_fp)
    assert carried["anchor"]["start_line"] == 20  # re-anchored through the shift logic
    assert result.result["rescope"]["carried"] == [carried_fp]
    assert poster.skipped_inline == [carried_fp]  # never posted inline again
    assert "carried forward" in doc["summary"]
    # The narrowed review keeps its own score (as an incremental review does today).
    assert doc["confidence_score"] == runner.doc["confidence_score"]
    assert rows[1]["status"] == "dismissed"


@pytest.mark.parametrize(("base_ref", "kept"), [("parent", True), ("staging", False), (None, True)])
async def test_a_restack_onto_an_open_parent_keeps_findings_on_the_parents_code(
    stack: Stack, base_ref, kept
) -> None:
    """Stacked on an open parent, code on the base is the parent's: as before, the child keeps
    its findings there. Only on a long-lived base is base code already reviewed."""
    stack.checkout("parent")
    new_parent = commit(stack.repo, "parent more", a__py=edit(stack.parent_lines, 25, "a more"))
    stack.rebase_child_onto(new_parent)
    lines = edit(edit(stack.parent_lines, 25, "a more"), 28, "a child edit")
    head = commit(stack.repo, "child edits a.py", a__py=lines)
    on_parent = _f("a.py", 5, "a parent change")
    doc = review_doc(
        run_id="run-restacked",
        head_sha=head,
        number=7,
        findings=[_f("a.py", 28, "a child edit"), on_parent],
    )
    runner = Runner(stack.repo, doc)
    reviews = Reviews(_previous(stack))
    ctx, jobs, _ = await _context(stack, head=head, base=new_parent, runner=runner, reviews=reviews)
    if base_ref:
        jobs.runs["run-new"]["base_ref"] = base_ref
    result = await handle_review(ctx)
    assert result.status == "succeeded" and runner.ran == 1
    assert "a.py" in result.result["rescope"]["files"]
    [ingested] = reviews.ingested
    lines_kept = [f["anchor"]["start_line"] for f in ingested["findings"]]
    assert 28 in lines_kept
    assert (5 in lines_kept) is kept


async def test_rescope_failures_never_fail_the_review(stack: Stack, monkeypatch) -> None:
    """The filter and the carry are best effort: a raise keeps the unfiltered review."""
    new_base = stack.squash_parent()
    stack.rebase_child_onto(new_base)
    head = commit(stack.repo, "fix", b__py=edit(stack.child_lines, 20, "b more"))
    doc = review_doc(
        run_id="run-rescoped",
        head_sha=head,
        number=7,
        findings=[_f("b.py", 20, "b more"), _f("a.py", 5, "a parent change")],
    )

    def boom(*a, **kw):
        raise RuntimeError("git failed")

    monkeypatch.setattr(rebase, "filter_findings", boom)
    monkeypatch.setattr(rebase, "carry_out_of_scope", boom)
    runner = Runner(stack.repo, doc)
    reviews = Reviews(_previous(stack))
    ctx, _, poster = await _context(stack, head=head, base=new_base, runner=runner, reviews=reviews)
    result = await handle_review(ctx)
    assert result.status == "succeeded" and poster.published == ["new-1"]
    [ingested] = reviews.ingested
    assert len(ingested["findings"]) == 2  # unfiltered


async def test_an_unreadable_run_history_runs_the_review_unscoped(stack: Stack) -> None:
    class Broken(Reviews):
        async def list_runs(self, *, repo, pr_number, tenant_id=""):
            raise RuntimeError("db down")

    new_base = stack.squash_parent()
    head = stack.rebase_child_onto(new_base)
    runner = Runner(stack.repo, review_doc(run_id="run-unscoped", head_sha=head, number=7))
    ctx, _, _ = await _context(
        stack, head=head, base=new_base, runner=runner, reviews=Broken(_previous(stack))
    )
    result = await handle_review(ctx)
    assert result.status == "succeeded" and runner.ran == 1
    assert "scope" not in runner.prepared[0]


async def test_a_finding_last_seen_at_a_missing_head_is_logged_lost(stack: Stack) -> None:
    from structlog.testing import capture_logs

    new_base = stack.squash_parent()
    head = stack.rebase_child_onto(new_base)
    row = {
        "id": "row-gone",
        "fingerprint": "f9",
        "status": "open",
        "path": "b.py",
        "start_line": 10,
        "end_line": 10,
        "side": "RIGHT",
        "existing_code": "b child change",
        "last_seen_head_sha": "e" * 40,  # not in the mirror
    }
    reviews = Reviews(_previous(stack))
    ctx, _, _ = await _context(
        stack, head=head, base=new_base, runner=Runner(stack.repo), reviews=reviews, findings=[row]
    )
    with capture_logs() as logs:
        result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", rebase.NO_OWN_CHANGE)
    [event] = [e for e in logs if e["event"] == "reviews.findings_reanchored"]
    assert event["lost"] == ["f9"] and reviews.moved == []


async def test_a_failed_check_update_still_ends_the_restack_skipped(stack: Stack) -> None:
    new_base = stack.squash_parent()
    head = stack.rebase_child_onto(new_base)
    reviews = Reviews(_previous(stack))
    ctx, jobs, poster = await _context(
        stack, head=head, base=new_base, runner=Runner(stack.repo), reviews=reviews
    )

    real = poster.set_check

    async def fail(run_id, state, conclusion):
        if state == "completed":
            raise RuntimeError("github 502")
        return await real(run_id, state, conclusion)

    poster.set_check = fail  # type: ignore[method-assign]
    result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", rebase.NO_OWN_CHANGE)
    assert result.result["restack_run_id"] == "new-1"  # the earlier review, at the new head


async def test_a_restack_record_carries_only_open_rows_and_the_posted_time(stack: Stack) -> None:
    """A reworded fingerprint finds its row: a machine-closed one is never carried (reopened)."""
    new_base = stack.squash_parent()
    head = stack.rebase_child_onto(new_base)
    previous = {
        **review_doc(
            head_sha=stack.child,
            number=7,
            findings=[
                _f("a.py", 20, "a line 20"),
                _f("a.py", 22, "a line 22"),
                _f("a.py", 24, "a line 24"),
            ],
        ),
        "base_sha": stack.parent,
    }
    still_open, reworded, fixed = previous["findings"]
    drifted = {
        **_row(reworded, "withdrawn"),
        "id": "row-drifted",
        "fingerprint": "f" * 16,  # the row the ingest reconciled the reworded copy onto
        "taxonomy_class": reworded["taxonomy_class"],
        "mechanism_key": reworded["mechanism_key"],
        "title": reworded["title"],
    }
    rows = [_row(still_open, "open"), drifted, _row(fixed, "fixed")]
    reviews = Reviews(previous)
    ctx, jobs, _ = await _context(
        stack, head=head, base=new_base, runner=Runner(stack.repo), reviews=reviews, findings=rows
    )
    result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", rebase.NO_OWN_CHANGE)
    [restack] = reviews.ingested
    assert [f["fingerprint"] for f in restack["findings"]] == [still_open["fingerprint"]]
    # What the record carries is on the PR already: it takes the previous run's posted time.
    assert ("carry_run_post", ("new-1", "prev-run")) in jobs.calls


async def test_a_child_can_post_on_a_parent_after_its_no_own_change_restack(stack: Stack) -> None:
    """A Graphite restack of the parent reviews nothing; its head must still count as reviewed."""
    from neura.github.stack import StackEntry, StackResolution
    from neura.reviews import cross_layer as cl

    new_base = stack.squash_parent()
    head = stack.rebase_child_onto(new_base)  # PR 7 restacked, nothing of its own changed

    class Recording(Reviews):
        async def list_runs(self, *, repo, pr_number, tenant_id=""):
            runs = [{"id": "prev-run", "status": "completed"}]
            if self.ingested:
                runs.insert(0, {"id": "new-1", "status": "completed", "head_sha": head})
            return runs

    reviews = Recording(_previous(stack))
    ctx, jobs, _ = await _context(
        stack, head=head, base=new_base, runner=Runner(stack.repo), reviews=reviews
    )
    result = await handle_review(ctx)
    assert (result.status, result.reason) == ("skipped", rebase.NO_OWN_CHANGE)
    assert result.result["restack_run_id"] == "new-1"
    # As the worker and the real ingest do: the job ends, and the ingest at the new head
    # fulfils the queued run.
    ctx.job["status"] = "skipped"
    jobs.runs["run-new"]["status"] = "superseded"

    def entry(number, base, ref, pos, sha, current=False):
        return StackEntry(number, "", "open", ref, base, "dev", "", current, pos, sha, new_base)

    class Resolver:
        async def resolve(self, install, repo, number):
            return StackResolution(
                [
                    entry(7, "staging", "child", 0, head),
                    entry(8, "child", "grandchild", 1, "9" * 40, True),
                ],
                "main",
                False,
                False,
            )

    child_ctx = SimpleNamespace(
        job={"id": "j8", "repo": REPO, "pr_number": 8, "head_sha": "9" * 40},
        runner=SimpleNamespace(stack_resolver=Resolver()),
        installation_id=1,
        jobs_repo=jobs,
        review_repo=reviews,
        tenant_id="platform",
        posting=True,
    )
    layer = await cl.plan(child_ctx)
    assert layer is not None and layer.number == 7 and layer.blocked is None
    assert layer.run_id == "new-1"
