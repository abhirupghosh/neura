"""A stacked child's findings on its parent's code (owner decision 4)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from neura.db.models.review import NewInboxEvent, ReviewRepoSettings
from neura.github.stack import StackEntry, StackResolution
from neura.reviews import cross_layer as cl
from neura.reviews.fingerprint import fingerprint
from neura.reviews.validation import review_errors
from tests.reviews.fakes import FakeJobsRepo
from tests.reviews.git_stack import Stack
from tests.reviews.helpers import finding, review_doc

REPO = "abhirupghosh/platform"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in ("REVIEW_CROSS_LAYER", "REVIEW_POSTING"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def stack(tmp_path: Path) -> Stack:
    return Stack(tmp_path)


def _f(path: str, line: int, code: str, *, side: str = "RIGHT", evidence=None) -> dict:
    f = finding(0, path=path, start_line=line, end_line=line, side=side, existing_code=code)
    f["evidence"] = evidence or []
    f["fingerprint"] = fingerprint(f)
    return f


def _parent(stack: Stack, **kw: Any) -> cl.ParentLayer:
    return cl.ParentLayer(
        number=6,
        state=kw.pop("state", "open"),
        head_sha=stack.parent,
        base_sha=stack.base0,
        html_url=f"https://github.com/{REPO}/pull/6",
        **kw,
    )


# ----------------------------------------------------------------- classify


def test_classify_moves_anchored_and_rooted_findings_only(stack: Stack) -> None:
    findings = [
        _f("a.py", 5, "a parent change"),  # anchored in the parent's diff
        _f("b.py", 10, "b child change"),  # the child's own diff
        _f(
            "a.py",
            20,
            "a line 20",
            evidence=[
                {"kind": "code", "path": "a.py", "start_line": 5, "quote": "a parent change"}
            ],
        ),  # rooted in the parent's diff
        _f("a.py", 20, "a line 20"),  # neither
        _f("a.py", 5, "a line 5", side="LEFT"),
        _f(
            "a.py",
            20,
            "a line 20",
            evidence=[{"kind": "code", "repo": "other/repo", "path": "a.py", "start_line": 5}],
        ),  # evidence in another repo
    ]
    out = cl.classify(
        stack.repo,
        findings,
        repo=REPO,
        child_base=stack.parent,
        child_head=stack.child,
        parent=_parent(stack),
    )
    assert [(p.index, p.how) for p in out] == [(0, "anchored"), (2, "rooted")]
    assert out[0].finding["anchor"]["start_line"] == 5
    rooted = out[1].finding["anchor"]
    assert (rooted["path"], rooted["start_line"], rooted["existing_code"]) == (
        "a.py",
        5,
        "a parent change",
    )


def test_classify_maps_lines_the_child_shifted(stack: Stack) -> None:
    from tests.reviews.git_stack import commit

    # The child inserts two lines at the top of a.py: the parent's line 5 is the child's line 7.
    lines = ["c new 1", "c new 2", *stack.parent_lines]
    head = commit(stack.repo, "child edits a.py", a__py=lines)
    findings = [_f("a.py", 7, "a parent change"), _f("a.py", 1, "c new 1")]
    out = cl.classify(
        stack.repo,
        findings,
        repo=REPO,
        child_base=stack.parent,
        child_head=head,
        parent=_parent(stack),
    )
    assert [(p.index, p.finding["anchor"]["start_line"]) for p in out] == [(0, 5)]


def test_classify_without_the_parent_commits_moves_nothing(stack: Stack) -> None:
    parent = cl.ParentLayer(number=6, state="open", head_sha="f" * 40, base_sha=stack.base0)
    out = cl.classify(
        stack.repo,
        [_f("a.py", 5, "a parent change")],
        repo=REPO,
        child_base=stack.parent,
        child_head=stack.child,
        parent=parent,
    )
    assert out == []


# ----------------------------------------------------------------- posting


class Reviews:
    def __init__(self, parent_doc: dict, rows: list[dict] | None = None) -> None:
        self.docs = {"parent-run": parent_doc}
        self.rows = rows or []
        self.runs: dict[int, list[dict]] = {}

    async def get_review_doc(self, run_id, *, tenant_id=""):
        return self.docs.get(run_id)

    async def list_findings(self, *, repo, pr_number, tenant_id=""):
        return self.rows

    async def list_runs(self, *, repo, pr_number, tenant_id=""):
        return self.runs.get(pr_number, [])


class Fresh:
    """The uncached parent read ``post_to_parent`` makes right before it posts."""

    def __init__(self, head: str = "1" * 40, state: str = "open", merged: bool = False) -> None:
        self.pr = {"state": state, "merged": merged, "head": {"sha": head}}

    async def pull(self, install, repo, number):
        return self.pr


def _retargeted() -> Fresh:
    fresh = Fresh()
    fresh.pr["base"] = {"ref": "staging", "sha": "e" * 40}  # not the planned base 0...0
    return fresh


def _fresh_reviews(parent_doc: dict, head: str = "1" * 40, rows=None) -> Reviews:
    reviews = Reviews(parent_doc, rows)
    reviews.runs[6] = [{"id": "parent-run", "status": "completed", "head_sha": head}]
    return reviews


class Poster:
    def __init__(self, fail: bool = False) -> None:
        self.stacked: list[str] = []
        self.fail = fail

    async def publish_stacked(self, run_id):
        if self.fail:
            raise RuntimeError("github 502")
        self.stacked.append(run_id)
        return SimpleNamespace(posted=True, reason=None)


def _ctx(reviews: Reviews, poster: Poster, **kw: Any) -> SimpleNamespace:
    jobs = kw.pop("jobs", FakeJobsRepo())
    return SimpleNamespace(
        job={"id": "job-9", "repo": REPO, "pr_number": 7, "head_sha": "c" * 40},
        review_repo=reviews,
        jobs_repo=jobs,
        poster=poster,
        tenant_id="platform",
        installation_id=1,
        settings=ReviewRepoSettings.defaults(REPO),
        posting=kw.pop("posting", True),
        runner=kw.pop("runner", SimpleNamespace(stack_resolver=Fresh(kw.pop("head", "1" * 40)))),
    )


def _parent_doc() -> dict:
    return review_doc(run_id="run-parent-1", head_sha="1" * 40, number=6)


async def test_post_to_parent_posts_new_findings_and_dedupes_known_ones() -> None:
    parent_doc = _parent_doc()
    known = parent_doc["findings"][0]
    rows = [{"fingerprint": f["fingerprint"], "status": "open"} for f in parent_doc["findings"]]
    rows[0]["github_comment_id"] = 1  # only the first is posted on the parent
    reviews = _fresh_reviews(parent_doc, rows=rows)
    ingested: list[dict] = []

    async def ingest(ctx, doc, trigger):
        assert not review_errors(doc)
        ingested.append(doc)
        return "parent-run-2"

    new = _f("a.py", 5, "a parent change")
    poster = Poster()
    out = await cl.post_to_parent(
        _ctx(reviews, poster),
        cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run"),
        [new, dict(known)],
        ingest=ingest,
    )
    assert [f["fingerprint"] for f in out.posted] == [new["fingerprint"]]
    assert [f["fingerprint"] for f in out.already] == [known["fingerprint"]]
    assert poster.stacked == ["parent-run-2"] and out.parent_run_id == "parent-run-2"
    [doc] = ingested
    assert doc["pr"]["number"] == 6 and doc["head_sha"] == "1" * 40
    assert doc["run_id"].startswith("run-parent-1.from-7-")
    assert doc["base_sha"] == parent_doc["base_sha"]  # the base the parent's review saw
    assert "From the review of #7" in doc["summary"]
    assert len(doc["findings"]) == len(parent_doc["findings"]) + 1


async def test_a_finding_ingested_but_never_posted_on_the_parent_is_posted_again() -> None:
    """An earlier post failed and its repair retired the row (superseded, no comment)."""
    parent_doc = _parent_doc()
    unposted = dict(parent_doc["findings"][0])
    reviews = _fresh_reviews(
        parent_doc, rows=[{"fingerprint": unposted["fingerprint"], "status": "superseded"}]
    )
    ingested: list[dict] = []

    async def ingest(ctx, doc, trigger):
        assert not review_errors(doc)
        ingested.append(doc)
        return "parent-run-3"

    poster = Poster()
    out = await cl.post_to_parent(
        _ctx(reviews, poster),
        cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run"),
        [unposted],
        ingest=ingest,
    )
    assert [f["fingerprint"] for f in out.posted] == [unposted["fingerprint"]]
    assert poster.stacked == ["parent-run-3"]
    fps = [f["fingerprint"] for f in ingested[0]["findings"]]
    assert fps.count(unposted["fingerprint"]) == 1  # carried once, not twice


async def test_nothing_new_posts_nothing() -> None:
    parent_doc = _parent_doc()
    known = dict(parent_doc["findings"][0])

    async def ingest(ctx, doc, trigger):
        raise AssertionError("no ingest")

    poster = Poster()
    out = await cl.post_to_parent(
        _ctx(
            _fresh_reviews(
                parent_doc, rows=[{"fingerprint": known["fingerprint"], "github_comment_id": 1}]
            ),
            poster,
        ),
        cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run"),
        [known],
        ingest=ingest,
    )
    assert out.posted == [] and len(out.already) == 1 and poster.stacked == []


async def test_a_failed_parent_post_keeps_the_findings_for_the_child_summary() -> None:
    async def ingest(ctx, doc, trigger):
        return "parent-run-2"

    out = await cl.post_to_parent(
        _ctx(_fresh_reviews(_parent_doc()), Poster(fail=True)),
        cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run"),
        [_f("a.py", 5, "a parent change")],
        ingest=ingest,
    )
    assert out.posted == [] and len(out.kept) == 1 and out.reason == "parent_post_failed"


def test_parent_document_leaves_closed_findings_out_so_none_reopens() -> None:
    parent_doc = _parent_doc()
    fixed, still = parent_doc["findings"][0], parent_doc["findings"][1]
    statuses = {fixed["fingerprint"]: "fixed", still["fingerprint"]: "open"}
    doc = cl.parent_document(
        parent_doc, statuses, [_f("a.py", 5, "a parent change")], run_id="r.x", child=7
    )
    fps = [f["fingerprint"] for f in doc["findings"]]
    assert fixed["fingerprint"] not in fps and still["fingerprint"] in fps
    assert not review_errors(doc)


async def test_apply_blocked_parent_keeps_the_finding_in_the_child_summary_only(
    stack: Stack,
) -> None:
    doc = review_doc(
        run_id="run-child-1",
        head_sha=stack.child,
        number=7,
        findings=[_f("a.py", 5, "a parent change"), _f("b.py", 10, "b child change")],
    )

    async def ingest(ctx, doc, trigger):
        raise AssertionError("a merged parent gets nothing posted")

    ctx = _ctx(Reviews(_parent_doc()), Poster())
    ctx.job = {**ctx.job, "head_sha": stack.child}
    out, record = await cl.apply(
        ctx,
        stack.repo,
        doc,
        _parent(stack, state="merged", blocked="parent_merged"),
        base_sha=stack.parent,
        ingest=ingest,
    )
    assert [f["anchor"]["path"] for f in out["findings"]] == ["b.py"]
    assert "kept here: the parent is merged" in out["summary"]
    assert record is not None and record["summary_only"] and record["parent_state"] == "merged"
    assert not review_errors(out)


async def test_apply_open_parent_posts_and_points_the_child_summary_at_it(stack: Stack) -> None:
    moved = _f("a.py", 5, "a parent change")
    doc = review_doc(run_id="run-child-1", head_sha=stack.child, number=7, findings=[moved])

    async def ingest(ctx, doc, trigger):
        return "parent-run-2"

    poster = Poster()
    ctx = _ctx(_fresh_reviews(_parent_doc(), head=stack.parent), poster, head=stack.parent)
    ctx.job = {**ctx.job, "head_sha": stack.child}
    out, record = await cl.apply(
        ctx,
        stack.repo,
        doc,
        _parent(stack, run_id="parent-run"),
        base_sha=stack.parent,
        ingest=ingest,
    )
    assert out["findings"] == [] and poster.stacked == ["parent-run-2"]
    assert f"Posted on [#6](https://github.com/{REPO}/pull/6)" in out["summary"]
    assert record is not None and record["posted"] == [moved["fingerprint"]]


async def test_apply_without_a_parent_or_when_off_changes_nothing(monkeypatch) -> None:
    doc = {"findings": [{"x": 1}], "summary": "s"}

    async def ingest(ctx, doc, trigger):
        raise AssertionError

    out, record = await cl.apply(SimpleNamespace(), None, doc, None, base_sha="b", ingest=ingest)
    assert out is doc and record is None
    monkeypatch.setenv("REVIEW_CROSS_LAYER", "off")
    assert await cl.plan(SimpleNamespace(installation_id=1)) is None


# ----------------------------------------------------------------- plan


def _entry(number, base, head, position, current=False, sha="1"):
    return StackEntry(
        number=number,
        title="",
        state="open",
        head_ref=head,
        base_ref=base,
        author_login="dev",
        html_url=f"https://github.com/{REPO}/pull/{number}",
        is_current=current,
        position=position,
        head_sha=sha * 40,
        base_sha="0" * 40,
    )


class Resolver:
    def __init__(self, entries):
        self.res = StackResolution(entries, "main", False, False)

    async def resolve(self, install, repo, number):
        return self.res


async def test_plan_open_parent_is_postable_when_reviewed_at_its_head() -> None:
    reviews = Reviews(_parent_doc())
    reviews.runs[6] = [{"id": "p-run", "status": "completed", "head_sha": "1" * 40}]
    runner = SimpleNamespace(
        stack_resolver=Resolver(
            [_entry(6, "staging", "feat/a", 0), _entry(7, "feat/a", "feat/b", 1, True, "2")]
        )
    )
    layer = await cl.plan(_ctx(reviews, Poster(), runner=runner))
    assert layer is not None and (layer.number, layer.state, layer.blocked) == (6, "open", None)
    assert layer.run_id == "p-run" and layer.refs == ("1" * 40, "0" * 40)

    reviews.runs[6] = [{"id": "p-run", "status": "completed", "head_sha": "9" * 40}]
    layer = await cl.plan(_ctx(reviews, Poster(), runner=runner))
    assert layer is not None and layer.blocked == "parent_not_reviewed_at_head"

    reviews.runs[6] = [{"id": "p-run", "status": "completed", "head_sha": "1" * 40}]
    jobs = FakeJobsRepo()
    jobs.jobs.append({"repo": REPO, "pr_number": 6, "status": "running", "id": "x"})
    layer = await cl.plan(_ctx(reviews, Poster(), runner=runner, jobs=jobs))
    assert layer is not None and layer.blocked == "parent_job_running"

    layer = await cl.plan(_ctx(reviews, Poster(), runner=runner, posting=False))
    assert layer is not None and layer.blocked == "posting_disabled"


async def test_plan_finds_a_merged_parent_from_its_closed_event() -> None:
    jobs = FakeJobsRepo()
    await jobs.insert_inbox(
        NewInboxEvent(
            delivery_id="d",
            kind="pr_closed",
            repo=REPO,
            pr_number=6,
            actor_login="dev",
            actor_is_bot=False,
            actor_is_pr_author=True,
            head_sha="1" * 40,
            payload={
                "merged": True,
                "head_ref": "feat/a",
                "base_ref": "staging",
                "head_repo": REPO,
            },
        )
    )
    reviews = Reviews(_parent_doc())
    reviews.runs[6] = [
        {"id": "p", "status": "completed", "head_sha": "1" * 40, "base_sha": "0" * 40}
    ]
    runner = SimpleNamespace(stack_resolver=Resolver([_entry(7, "feat/a", "feat/b", 0, True)]))
    layer = await cl.plan(_ctx(reviews, Poster(), runner=runner, jobs=jobs))
    assert layer is not None
    assert (layer.number, layer.state, layer.blocked) == (6, "merged", "parent_merged")


async def test_plan_lone_pr_has_no_parent() -> None:
    runner = SimpleNamespace(stack_resolver=Resolver([_entry(7, "staging", "feat/b", 0, True)]))
    assert await cl.plan(_ctx(Reviews(_parent_doc()), Poster(), runner=runner)) is None


@pytest.mark.parametrize(
    ("fresh", "runs", "jobs_live", "reason"),
    [
        (Fresh(merged=True, state="closed"), None, False, "parent_merged"),
        (Fresh(state="closed"), None, False, "parent_closed"),
        (Fresh(head="9" * 40), None, False, "parent_moved"),
        (
            Fresh(),
            [{"id": "newer-run", "status": "completed", "head_sha": "9" * 40}],
            False,
            "parent_moved",
        ),
        (Fresh(), None, True, "parent_job_running"),
        (_retargeted(), None, False, "parent_moved"),
    ],
)
async def test_a_parent_that_changed_during_the_review_gets_nothing(fresh, runs, jobs_live, reason):
    async def ingest(ctx, doc, trigger):
        raise AssertionError("nothing is posted on a parent that moved")

    reviews = _fresh_reviews(_parent_doc())
    if runs is not None:
        reviews.runs[6] = runs
    jobs = FakeJobsRepo()
    if jobs_live:
        jobs.jobs.append({"repo": REPO, "pr_number": 6, "status": "running", "id": "x"})
    poster = Poster()
    out = await cl.post_to_parent(
        _ctx(reviews, poster, runner=SimpleNamespace(stack_resolver=fresh), jobs=jobs),
        cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run"),
        [_f("a.py", 5, "a parent change")],
        ingest=ingest,
    )
    assert out.reason == reason and len(out.kept) == 1 and poster.stacked == []


async def test_an_unreadable_parent_is_not_posted_on() -> None:
    async def ingest(ctx, doc, trigger):
        raise AssertionError

    out = await cl.post_to_parent(
        _ctx(_fresh_reviews(_parent_doc()), Poster(), runner=SimpleNamespace()),
        cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run"),
        [_f("a.py", 5, "a parent change")],
        ingest=ingest,
    )
    assert out.reason == "parent_unverified"


async def test_apply_keeps_the_child_review_when_the_parent_post_raises(stack: Stack) -> None:
    class Broken(Reviews):
        async def list_findings(self, **kw):
            raise RuntimeError("db down")

    doc = review_doc(
        run_id="run-child-1",
        head_sha=stack.child,
        number=7,
        findings=[_f("a.py", 5, "a parent change")],
    )

    async def ingest(ctx, doc, trigger):
        raise AssertionError

    reviews = Broken(_parent_doc())
    reviews.runs[6] = [{"id": "parent-run", "status": "completed", "head_sha": stack.parent}]
    ctx = _ctx(reviews, Poster(), head=stack.parent)
    ctx.job = {**ctx.job, "head_sha": stack.child}
    out, record = await cl.apply(
        ctx,
        stack.repo,
        doc,
        _parent(stack, run_id="parent-run"),
        base_sha=stack.parent,
        ingest=ingest,
    )
    assert out["findings"] == [] and "posting on the parent failed" in out["summary"]
    assert record is not None and record["reason"] == "parent_post_failed"


@pytest.mark.parametrize("merged_release", [False, True])
async def test_a_staging_pr_never_takes_a_release_pr_as_its_parent(merged_release) -> None:
    jobs = FakeJobsRepo()
    if merged_release:
        await jobs.insert_inbox(
            NewInboxEvent(
                delivery_id="d",
                kind="pr_closed",
                repo=REPO,
                pr_number=5,
                actor_login="dev",
                actor_is_bot=False,
                actor_is_pr_author=True,
                head_sha="5" * 40,
                payload={"merged": True, "head_ref": "staging", "base_ref": "main"},
            )
        )
        entries = [_entry(10, "staging", "feat/a", 0, True)]
    else:
        entries = [_entry(5, "main", "staging", 0), _entry(10, "staging", "feat/a", 1, True)]
    reviews = Reviews(_parent_doc())
    reviews.runs[5] = [
        {"id": "r", "status": "completed", "head_sha": "1" * 40, "base_sha": "0" * 40}
    ]
    runner = SimpleNamespace(stack_resolver=Resolver(entries))
    assert await cl.plan(_ctx(reviews, Poster(), runner=runner, jobs=jobs)) is None


async def test_ingest_failure_and_a_missing_parent_document_keep_findings_in_the_child() -> None:
    async def no_ingest(ctx, doc, trigger):
        return None

    parent = cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run")
    new = _f("a.py", 5, "a parent change")
    out = await cl.post_to_parent(
        _ctx(_fresh_reviews(_parent_doc()), Poster()), parent, [new], ingest=no_ingest
    )
    assert out.reason == "parent_ingest_failed" and len(out.kept) == 1

    async def never(ctx, doc, trigger):
        raise AssertionError

    reviews = _fresh_reviews(_parent_doc())
    reviews.docs.clear()
    out = await cl.post_to_parent(_ctx(reviews, Poster()), parent, [new], ingest=never)
    assert out.reason == "parent_document_missing" and out.kept == [new]


def test_parent_document_keeps_closed_a_finding_reconciled_onto_a_closed_row() -> None:
    parent_doc = _parent_doc()
    drifted = parent_doc["findings"][0]
    a = drifted["anchor"]
    row = {
        "fingerprint": "f" * 16,  # the row the ingest reconciled the drifted copy onto
        "status": "withdrawn",
        "path": a["path"],
        "side": a["side"],
        "start_line": a["start_line"],
        "end_line": a["end_line"],
        "existing_code": a["existing_code"],
        "taxonomy_class": drifted["taxonomy_class"],
        "mechanism_key": drifted["mechanism_key"],
        "title": drifted["title"],
    }
    from neura.reviews.rebase import doc_statuses

    statuses = doc_statuses(parent_doc, [row])
    assert statuses[drifted["fingerprint"]] == "withdrawn"
    doc = cl.parent_document(parent_doc, statuses, [_f("a.py", 5, "x")], run_id="r.y", child=7)
    assert drifted["fingerprint"] not in [f["fingerprint"] for f in doc["findings"]]


async def test_plan_skips_the_stack_lookup_for_a_pr_on_a_policy_base() -> None:
    jobs = FakeJobsRepo()
    jobs.runs["r"] = {"id": "r", "repo": REPO, "pr_number": 7, "base_ref": "staging"}
    resolver = Resolver([_entry(7, "staging", "feat/b", 0, True)])
    calls = 0
    real = resolver.resolve

    async def counted(*a):
        nonlocal calls
        calls += 1
        return await real(*a)

    resolver.resolve = counted
    runner = SimpleNamespace(stack_resolver=resolver)
    assert await cl.plan(_ctx(Reviews(_parent_doc()), Poster(), runner=runner, jobs=jobs)) is None
    assert calls == 0


def test_parent_document_leaves_out_dismissed_and_deferred_findings() -> None:
    parent_doc = _parent_doc()
    dismissed, deferred = parent_doc["findings"][0], parent_doc["findings"][1]
    statuses = {dismissed["fingerprint"]: "dismissed", deferred["fingerprint"]: "deferred"}
    doc = cl.parent_document(
        parent_doc, statuses, [_f("a.py", 5, "a parent change")], run_id="r.z", child=7
    )
    fps = [f["fingerprint"] for f in doc["findings"]]
    assert dismissed["fingerprint"] not in fps and deferred["fingerprint"] not in fps
    assert len(fps) == 1


@pytest.mark.parametrize("busy", ["pending_job", "pending_run"])
async def test_a_queued_parent_review_blocks_the_post(busy) -> None:
    async def ingest(ctx, doc, trigger):
        raise AssertionError("never supersede the parent's queued review")

    jobs = FakeJobsRepo()
    if busy == "pending_job":
        jobs.jobs.append({"repo": REPO, "pr_number": 6, "status": "pending", "id": "q"})
    else:
        jobs.runs["q"] = {"id": "q", "repo": REPO, "pr_number": 6, "status": "queued"}
    out = await cl.post_to_parent(
        _ctx(_fresh_reviews(_parent_doc()), Poster(), jobs=jobs),
        cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run"),
        [_f("a.py", 5, "a parent change")],
        ingest=ingest,
    )
    assert out.reason == "parent_job_running" and len(out.kept) == 1


@pytest.mark.parametrize("reason", ["posting_disabled", None])
async def test_nothing_published_keeps_the_findings_and_claims_no_post(stack, reason) -> None:
    class Off(Poster):
        async def publish_stacked(self, run_id):
            self.stacked.append(run_id)
            return SimpleNamespace(posted=False, reason=reason)

    async def ingest(ctx, doc, trigger):
        return "parent-run-2"

    moved = _f("a.py", 5, "a parent change")
    doc = review_doc(run_id="run-child-1", head_sha=stack.child, number=7, findings=[moved])
    ctx = _ctx(_fresh_reviews(_parent_doc(), head=stack.parent), Off(), head=stack.parent)
    ctx.job = {**ctx.job, "head_sha": stack.child}
    out, record = await cl.apply(
        ctx,
        stack.repo,
        doc,
        _parent(stack, run_id="parent-run"),
        base_sha=stack.parent,
        ingest=ingest,
    )
    assert "Posted on" not in out["summary"] and "kept here" in out["summary"]
    assert record is not None and record["posted"] == [] and record["summary_only"]


async def test_two_children_never_post_the_same_finding_twice() -> None:
    """Sibling children finishing together: the per-parent lock serializes check and post."""
    parent_doc = _parent_doc()
    rows = [
        {"fingerprint": f["fingerprint"], "status": "open", "github_comment_id": 1}
        for f in parent_doc["findings"]
    ]
    reviews = _fresh_reviews(parent_doc, rows=rows)
    ingested: list[dict] = []

    async def ingest(ctx, doc, trigger):
        await asyncio.sleep(0.01)  # let the other child run up to its check
        ingested.append(doc)
        return f"run-{len(ingested)}"

    class Linking(Poster):
        async def publish_stacked(self, run_id):
            for f in ingested[-1]["findings"]:
                if f["fingerprint"] not in {r["fingerprint"] for r in rows}:
                    rows.append(
                        {"fingerprint": f["fingerprint"], "status": "open", "github_comment_id": 2}
                    )
            return SimpleNamespace(posted=True, reason=None)

    jobs = FakeJobsRepo()
    poster = Linking()
    new = _f("a.py", 5, "a parent change")
    parent = cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run")

    async def child():
        ctx = _ctx(reviews, poster, jobs=jobs)
        return await cl.post_to_parent(ctx, parent, [dict(new)], ingest=ingest)

    first, second = await asyncio.gather(child(), child())
    assert sorted([len(first.posted), len(second.posted)]) == [0, 1]
    assert len(ingested) == 1


async def test_the_parent_run_keeps_its_reviewed_base_and_rows_get_the_current_one() -> None:
    parent_doc = _parent_doc()
    reviews = _fresh_reviews(parent_doc)
    jobs = FakeJobsRepo()
    jobs.runs["p"] = {
        "id": "p",
        "repo": REPO,
        "pr_number": 6,
        "head_sha": "1" * 40,
        "base_sha": parent_doc["base_sha"],
    }
    ingested: list[dict] = []

    async def ingest(ctx, doc, trigger):
        ingested.append(doc)
        return "parent-run-2"

    await cl.post_to_parent(
        _ctx(reviews, Poster(), jobs=jobs),
        cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run"),
        [_f("a.py", 5, "a parent change")],
        ingest=ingest,
    )
    assert ingested[0]["base_sha"] == parent_doc["base_sha"]  # a later rescope's baseline
    assert jobs.runs["p"]["base_sha"] == "0" * 40


async def test_a_fork_sharing_the_childs_base_name_is_not_a_parent() -> None:
    fork = _entry(6, "staging", "feat/a", 0)
    fork = type(fork)(**{**fork.__dict__, "head_repo": "someone/platform"})
    child = _entry(7, "feat/a", "feat/b", 1, True)
    child = type(child)(**{**child.__dict__, "head_repo": REPO})
    runner = SimpleNamespace(stack_resolver=Resolver([fork, child]))
    assert await cl.plan(_ctx(Reviews(_parent_doc()), Poster(), runner=runner)) is None


@pytest.mark.parametrize("case", ["fork", "before_child"])
async def test_a_closed_pr_is_not_the_merged_parent_unless_ours_and_recent(case) -> None:
    from datetime import UTC, datetime, timedelta

    jobs = FakeJobsRepo()
    row, _ = await jobs.insert_inbox(
        NewInboxEvent(
            delivery_id="d",
            kind="pr_closed",
            repo=REPO,
            pr_number=6,
            actor_login="dev",
            actor_is_bot=False,
            actor_is_pr_author=True,
            head_sha="1" * 40,
            payload={
                "merged": True,
                "head_ref": "feat/a",
                "base_ref": "staging",
                "head_repo": "someone/platform" if case == "fork" else REPO,
            },
        )
    )
    now = datetime.now(UTC)
    row["created_at"] = now - timedelta(days=30)
    reviews = Reviews(_parent_doc())
    reviews.runs[6] = [
        {
            "id": "p",
            "status": "completed",
            "head_sha": "1" * 40,
            "base_sha": "0" * 40,
            "created_at": now - timedelta(days=31),
        }
    ]
    reviews.runs[7] = [{"id": "c", "status": "completed", "created_at": now - timedelta(days=1)}]
    runner = SimpleNamespace(stack_resolver=Resolver([_entry(7, "feat/a", "feat/b", 0, True)]))
    assert await cl.plan(_ctx(reviews, Poster(), runner=runner, jobs=jobs)) is None


async def test_a_second_sibling_posts_on_top_of_the_first_siblings_run() -> None:
    parent_doc = _parent_doc()
    first = _f("a.py", 5, "a parent change")
    sibling_doc = cl.parent_document(
        parent_doc, {}, [first], run_id="run-parent-1.from-8-x", child=8
    )
    reviews = _fresh_reviews(parent_doc)
    reviews.docs["sibling-run"] = sibling_doc
    reviews.runs[6] = [
        {"id": "sibling-run", "status": "completed", "head_sha": "1" * 40},
        {"id": "parent-run", "status": "completed", "head_sha": "1" * 40},
    ]
    reviews.rows = [
        {"fingerprint": f["fingerprint"], "status": "open", "github_comment_id": 3}
        for f in sibling_doc["findings"]
    ]
    ingested: list[dict] = []

    async def ingest(ctx, doc, trigger):
        ingested.append(doc)
        return "run-3"

    second = _f("a.py", 6, "a line 6")
    out = await cl.post_to_parent(
        _ctx(reviews, Poster()),
        cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run"),  # planned earlier
        [first, second],
        ingest=ingest,
    )
    assert [f["fingerprint"] for f in out.posted] == [fingerprint(second)]
    assert [f["fingerprint"] for f in out.already] == [first["fingerprint"]]
    fps = [f["fingerprint"] for f in ingested[0]["findings"]]
    assert first["fingerprint"] in fps  # the first sibling's finding stays in the document


async def test_findings_github_could_not_anchor_on_the_parent_stay_with_the_child() -> None:
    a, b = _f("a.py", 5, "a parent change"), _f("a.py", 6, "a line 6")

    class Partial(Poster):
        async def publish_stacked(self, run_id):
            return SimpleNamespace(posted=True, reason=None, inline_unanchored=[fingerprint(b)])

    async def ingest(ctx, doc, trigger):
        return "run-2"

    out = await cl.post_to_parent(
        _ctx(_fresh_reviews(_parent_doc()), Partial()),
        cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run"),
        [a, b],
        ingest=ingest,
    )
    assert [f["fingerprint"] for f in out.posted] == [fingerprint(a)]
    assert [f["fingerprint"] for f in out.kept] == [fingerprint(b)]
    assert out.reason == "parent_unanchorable"


# ----------------------------------------------------------------- repair after a failed post


class Repairing(Reviews):
    """Ingest records the run as the parent's newest; rows retire like the real repository."""

    def __init__(self, parent_doc: dict) -> None:
        super().__init__(parent_doc)
        self.runs[6] = [{"id": "parent-run", "status": "completed", "head_sha": "1" * 40}]
        self.retired: list[list[str]] = []
        self.ingested: list[dict] = []

    async def ingest(self, ctx, doc, trigger):
        rid = f"run-{len(self.ingested) + 2}"
        self.ingested.append(doc)
        self.docs[rid] = doc
        self.runs[6].insert(0, {"id": rid, "status": "completed", "head_sha": "1" * 40})
        return rid

    async def retire_unposted_findings(self, repo, pr_number, previous, *, reason, tenant_id=""):
        self.retired.append(list(previous))
        self.restored = dict(previous)
        return len(previous)


class Scripted(Poster):
    def __init__(self, *results) -> None:
        super().__init__()
        self.results = list(results)

    async def publish_stacked(self, run_id):
        self.stacked.append(run_id)
        r = self.results.pop(0) if self.results else SimpleNamespace(posted=True, reason=None)
        if isinstance(r, Exception):
            raise r
        return r


PARENT = cl.ParentLayer(6, "open", "1" * 40, "0" * 40, run_id="parent-run")


async def test_an_unanchorable_span_is_never_saved_on_the_parent() -> None:
    reviews = Repairing(_parent_doc())
    poster = Scripted()
    f = _f("a.py", 5, "a parent change")
    out = await cl.post_to_parent(
        _ctx(reviews, poster), PARENT, [f], ingest=reviews.ingest, anchorable=lambda f: False
    )
    assert out.kept_reasons == {fingerprint(f): "parent_unanchorable"}
    assert reviews.ingested == [] and poster.stacked == []


def test_the_anchoring_check_follows_the_parents_diff_lines() -> None:
    ok = cl.anchoring_check({"a.py": frozenset({4, 5, 6})})
    assert ok(_f("a.py", 5, "x"))
    assert not ok(_f("a.py", 9, "x")) and not ok(_f("b.py", 5, "x"))
    assert not ok(_f("a.py", 5, "x") | {"anchor": {**_f("a.py", 5, "x")["anchor"], "side": "LEFT"}})


@pytest.mark.parametrize(
    "first",
    [RuntimeError("github 502"), SimpleNamespace(posted=False, reason="posting_disabled")],
)
async def test_a_failed_or_disabled_post_is_repaired_on_the_parent(first) -> None:
    reviews = Repairing(_parent_doc())
    poster = Scripted(first)
    f = _f("a.py", 5, "a parent change")
    out = await cl.post_to_parent(_ctx(reviews, poster), PARENT, [f], ingest=reviews.ingest)
    assert out.posted == [] and [k["fingerprint"] for k in out.kept] == [fingerprint(f)]
    broken, repaired = reviews.ingested
    assert fingerprint(f) in [x["fingerprint"] for x in broken["findings"]]
    assert fingerprint(f) not in [x["fingerprint"] for x in repaired["findings"]]
    assert "From the review of" not in str(repaired.get("summary"))
    assert reviews.retired == [[fingerprint(f)]]
    assert reviews.runs[6][0]["id"] == "run-3"  # the repaired run is the parent's newest
    disabled = isinstance(first, SimpleNamespace)
    assert len(poster.stacked) == (1 if disabled else 2)  # no republish while posting is off


async def test_an_unanchored_comment_is_repaired_and_the_rest_stays_posted() -> None:
    reviews = Repairing(_parent_doc())
    a, b = _f("a.py", 5, "a parent change"), _f("a.py", 6, "a line 6")
    poster = Scripted(SimpleNamespace(posted=True, reason=None, inline_unanchored=[fingerprint(b)]))
    out = await cl.post_to_parent(_ctx(reviews, poster), PARENT, [a, b], ingest=reviews.ingest)
    assert [f["fingerprint"] for f in out.posted] == [fingerprint(a)]
    assert out.kept_reasons == {fingerprint(b): "parent_unanchorable"}
    repaired = reviews.ingested[-1]
    fps = [x["fingerprint"] for x in repaired["findings"]]
    assert fingerprint(a) in fps and fingerprint(b) not in fps
    assert reviews.retired == [[fingerprint(b)]]


async def test_a_sibling_after_a_repaired_failure_never_carries_the_dropped_finding() -> None:
    reviews = Repairing(_parent_doc())
    a, b = _f("a.py", 5, "a parent change"), _f("a.py", 6, "a line 6")
    first = Scripted(SimpleNamespace(posted=True, reason=None, inline_unanchored=[fingerprint(b)]))
    await cl.post_to_parent(_ctx(reviews, first), PARENT, [a, b], ingest=reviews.ingest)
    reviews.rows = [
        {"fingerprint": fingerprint(a), "status": "open", "github_comment_id": 1},
        {"fingerprint": fingerprint(b), "status": "superseded"},
    ]
    sibling = _f("a.py", 7, "a line 7")
    await cl.post_to_parent(_ctx(reviews, Scripted()), PARENT, [sibling], ingest=reviews.ingest)
    latest = reviews.ingested[-1]
    fps = [x["fingerprint"] for x in latest["findings"]]
    assert fingerprint(sibling) in fps and fingerprint(a) in fps
    assert fingerprint(b) not in fps  # built on the repaired run, not the broken one


async def test_a_failed_repair_is_logged_and_the_child_keeps_the_finding() -> None:
    from structlog.testing import capture_logs

    reviews = Repairing(_parent_doc())
    calls = {"n": 0}

    async def ingest(ctx, doc, trigger):
        calls["n"] += 1
        return await reviews.ingest(ctx, doc, trigger) if calls["n"] == 1 else None

    f = _f("a.py", 5, "a parent change")
    with capture_logs() as logs:
        out = await cl.post_to_parent(
            _ctx(reviews, Scripted(RuntimeError("502"))), PARENT, [f], ingest=ingest
        )
    assert [k["fingerprint"] for k in out.kept] == [fingerprint(f)]
    assert any(e["event"] == "reviews.cross_layer_repair_failed" for e in logs)


async def test_a_second_failed_post_puts_the_reopened_row_back() -> None:
    """The first repair retired the row (superseded); the retry reopens it and fails again."""
    reviews = Repairing(_parent_doc())
    f = _f("a.py", 5, "a parent change")
    reviews.rows = [{"fingerprint": fingerprint(f), "status": "superseded"}]
    out = await cl.post_to_parent(
        _ctx(reviews, Scripted(RuntimeError("502"))), PARENT, [f], ingest=reviews.ingest
    )
    assert [k["fingerprint"] for k in out.kept] == [fingerprint(f)]
    assert reviews.restored == {fingerprint(f): "superseded"}


async def test_a_parent_s_own_open_row_is_never_retired() -> None:
    reviews = Repairing(_parent_doc())
    f = _f("a.py", 5, "a parent change")
    reviews.rows = [{"fingerprint": fingerprint(f), "status": "open"}]  # the parent's own
    await cl.post_to_parent(
        _ctx(reviews, Scripted(RuntimeError("502"))), PARENT, [f], ingest=reviews.ingest
    )
    assert reviews.retired == []


async def test_comments_that_landed_before_a_failure_count_as_posted() -> None:
    reviews = Repairing(_parent_doc())
    a, b = _f("a.py", 5, "a parent change"), _f("a.py", 6, "a line 6")

    class LandsThenFails(Scripted):
        async def publish_stacked(self, run_id):
            if not self.stacked:
                self.stacked.append(run_id)
                reviews.rows = [
                    {"fingerprint": fingerprint(a), "status": "open", "github_comment_id": 7}
                ]
                raise RuntimeError("summary upsert failed")
            self.stacked.append(run_id)
            return SimpleNamespace(posted=True, reason=None)

    out = await cl.post_to_parent(
        _ctx(reviews, LandsThenFails()), PARENT, [a, b], ingest=reviews.ingest
    )
    assert [f["fingerprint"] for f in out.posted] == [fingerprint(a)]
    assert [f["fingerprint"] for f in out.kept] == [fingerprint(b)]
    repaired = reviews.ingested[-1]
    assert fingerprint(a) in [x["fingerprint"] for x in repaired["findings"]]


async def test_the_repaired_run_gets_the_parent_s_current_base() -> None:
    reviews = Repairing(_parent_doc())
    jobs = FakeJobsRepo()
    f = _f("a.py", 5, "a parent change")
    calls: list[str] = []
    real = jobs.retarget_runs

    async def retarget(*a, **kw):
        calls.append(a[3])
        return await real(*a, **kw)

    jobs.retarget_runs = retarget
    await cl.post_to_parent(
        _ctx(reviews, Scripted(RuntimeError("502")), jobs=jobs),
        PARENT,
        [f],
        ingest=reviews.ingest,
    )
    assert calls == ["0" * 40, "0" * 40]  # after the post's ingest and after the repair's


def _drifted_row(f: dict, **kw) -> dict:
    """A parent row the ingest would reconcile ``f`` onto (same title, nearby lines)."""
    a = f["anchor"]
    return {
        "fingerprint": "d" * 16,
        "path": a["path"],
        "side": a["side"],
        "start_line": a["start_line"],
        "end_line": a["end_line"],
        "existing_code": a["existing_code"],
        "taxonomy_class": f["taxonomy_class"],
        "mechanism_key": "an-earlier-wording",
        "title": f["title"],
        **kw,
    }


async def test_a_reworded_finding_already_posted_on_the_parent_is_not_posted_again() -> None:
    reviews = Repairing(_parent_doc())
    f = _f("a.py", 5, "a parent change")
    reviews.rows = [_drifted_row(f, status="open", github_comment_id=11)]
    poster = Scripted()
    out = await cl.post_to_parent(_ctx(reviews, poster), PARENT, [f], ingest=reviews.ingest)
    assert out.posted == [] and len(out.already) == 1
    assert reviews.ingested == [] and poster.stacked == []


async def test_a_failed_retry_of_a_reworded_finding_restores_the_reconciled_row() -> None:
    reviews = Repairing(_parent_doc())
    f = _f("a.py", 5, "a parent change")
    reviews.rows = [_drifted_row(f, status="superseded")]  # retired by an earlier repair
    await cl.post_to_parent(
        _ctx(reviews, Scripted(RuntimeError("502"))), PARENT, [f], ingest=reviews.ingest
    )
    assert reviews.restored == {"d" * 16: "superseded"}  # keyed by the row the ingest reopened


async def test_a_summary_only_finding_already_on_the_parent_is_not_added_again() -> None:
    """A P3 (or noise-class) post never gets a GitHub comment; its open row is enough."""
    from datetime import UTC, datetime

    reviews = Repairing(_parent_doc())
    f = _f("a.py", 5, "a parent change")
    reviews.rows = [{"fingerprint": fingerprint(f), "status": "open", "last_run_id": "posted"}]
    jobs = FakeJobsRepo()
    jobs.runs["posted"] = {"id": "posted", "posted_at": datetime.now(UTC)}
    poster = Scripted()
    out = await cl.post_to_parent(
        _ctx(reviews, poster, jobs=jobs), PARENT, [f], ingest=reviews.ingest
    )
    assert out.posted == [] and len(out.already) == 1 and reviews.ingested == []


class AcceptedThenFails(Scripted):
    """GitHub accepted the review (comments live), then linking failed in the poster."""

    def __init__(self, live: list[str] | None, lookup_fails: bool = False) -> None:
        super().__init__(RuntimeError("link failed"))
        self.live = live
        self.lookup_fails = lookup_fails
        self.linked: list[tuple[int, str]] = []

    async def link_landed_comments(self, repo, pr_number, *, run_id):
        if self.lookup_fails:
            raise RuntimeError("github 502 listing comments")
        self.linked.append((pr_number, run_id))
        return list(self.live or [])


async def test_comments_live_after_a_link_failure_are_kept_on_the_parent() -> None:
    reviews = Repairing(_parent_doc())
    a, b = _f("a.py", 5, "a parent change"), _f("a.py", 6, "a line 6")
    poster = AcceptedThenFails([fingerprint(a), fingerprint(b)])
    out = await cl.post_to_parent(_ctx(reviews, poster), PARENT, [a, b], ingest=reviews.ingest)
    assert sorted(f["fingerprint"] for f in out.posted) == sorted([fingerprint(a), fingerprint(b)])
    assert out.kept == [] and reviews.retired == []
    assert len(reviews.ingested) == 1  # no repair run
    assert poster.linked == [(6, "run-2")]  # rows linked to the live comments


async def test_a_partial_batch_keeps_what_landed_and_repairs_the_rest() -> None:
    reviews = Repairing(_parent_doc())
    a, b = _f("a.py", 5, "a parent change"), _f("a.py", 6, "a line 6")
    poster = AcceptedThenFails([fingerprint(a)])
    out = await cl.post_to_parent(_ctx(reviews, poster), PARENT, [a, b], ingest=reviews.ingest)
    assert [f["fingerprint"] for f in out.posted] == [fingerprint(a)]
    assert out.kept_reasons == {fingerprint(b): "parent_post_failed"}
    repaired = reviews.ingested[-1]
    fps = [x["fingerprint"] for x in repaired["findings"]]
    assert fingerprint(a) in fps and fingerprint(b) not in fps
    assert reviews.retired == [[fingerprint(b)]]


async def test_a_failed_marker_lookup_falls_back_to_the_repair_and_logs() -> None:
    from structlog.testing import capture_logs

    reviews = Repairing(_parent_doc())
    f = _f("a.py", 5, "a parent change")
    poster = AcceptedThenFails(None, lookup_fails=True)
    with capture_logs() as logs:
        out = await cl.post_to_parent(_ctx(reviews, poster), PARENT, [f], ingest=reviews.ingest)
    assert out.posted == [] and [k["fingerprint"] for k in out.kept] == [fingerprint(f)]
    assert reviews.retired == [[fingerprint(f)]]
    assert any(e["event"] == "reviews.cross_layer_marker_lookup_failed" for e in logs)


async def test_a_child_retried_after_a_crash_before_the_publish_posts_the_finding() -> None:
    """The parent run was ingested but never published: its rows are open, with no comment."""
    reviews = Repairing(_parent_doc())
    f = _f("a.py", 5, "a parent change")
    reviews.rows = [{"fingerprint": fingerprint(f), "status": "open", "last_run_id": "crashed"}]
    jobs = FakeJobsRepo()
    jobs.runs["crashed"] = {"id": "crashed", "posted_at": None}
    poster = Scripted()
    out = await cl.post_to_parent(
        _ctx(reviews, poster, jobs=jobs), PARENT, [f], ingest=reviews.ingest
    )
    assert [x["fingerprint"] for x in out.posted] == [fingerprint(f)] and out.already == []
    assert poster.stacked == ["run-2"]


async def test_a_sibling_after_a_failed_repair_posts_the_finding_once() -> None:
    from datetime import UTC, datetime

    reviews = Repairing(_parent_doc())
    f = _f("a.py", 5, "a parent change")
    # The first child's post failed and its repair failed too: the row is open on an
    # unposted run. The sibling posts it, and a third child then sees it as raised.
    reviews.rows = [{"fingerprint": fingerprint(f), "status": "open", "last_run_id": "broken"}]
    jobs = FakeJobsRepo()
    jobs.runs["broken"] = {"id": "broken", "posted_at": None}
    first = Scripted()
    out = await cl.post_to_parent(
        _ctx(reviews, first, jobs=jobs), PARENT, [f], ingest=reviews.ingest
    )
    assert len(out.posted) == 1
    jobs.runs["run-2"] = {"id": "run-2", "posted_at": datetime.now(UTC)}
    reviews.rows = [{"fingerprint": fingerprint(f), "status": "open", "last_run_id": "run-2"}]
    again = await cl.post_to_parent(
        _ctx(reviews, Scripted(), jobs=jobs), PARENT, [f], ingest=reviews.ingest
    )
    assert again.posted == [] and len(again.already) == 1


async def test_a_parent_review_queued_meanwhile_defers_the_repair_ingest() -> None:
    """An '@platform review' queued on the parent: the repair must not fulfil its run."""
    reviews = Repairing(_parent_doc())
    jobs = FakeJobsRepo()
    f = _f("a.py", 5, "a parent change")

    class QueuesThenFails(Scripted):
        async def publish_stacked(self, run_id):
            self.stacked.append(run_id)
            jobs.jobs.append(
                {"repo": REPO, "pr_number": 6, "status": "pending", "id": "cmd", "kind": "review"}
            )
            raise RuntimeError("502")

    out = await cl.post_to_parent(
        _ctx(reviews, QueuesThenFails(), jobs=jobs), PARENT, [f], ingest=reviews.ingest
    )
    assert [k["fingerprint"] for k in out.kept] == [fingerprint(f)]
    assert len(reviews.ingested) == 1  # no repair ingest while the parent is busy
    assert reviews.retired == [[fingerprint(f)]]
    # The run the post recorded waits for the repair.
    marker = jobs.post_errors["run-2"]
    assert marker["reason"] == cl.REPAIR_PENDING and marker["unposted"] == [fingerprint(f)]
    assert marker["child"] == 7


@pytest.mark.parametrize("kind", ["reply", "recheck"])
async def test_a_live_reply_or_recheck_on_the_parent_never_defers_the_repair(kind) -> None:
    """Only a review ingests a new parent run: anything else would leave the repair undone."""
    reviews = Repairing(_parent_doc())
    jobs = FakeJobsRepo()
    f = _f("a.py", 5, "a parent change")

    class StartsAJobThenFails(Scripted):
        async def publish_stacked(self, run_id):
            self.stacked.append(run_id)
            if len(self.stacked) == 1:
                jobs.jobs.append(
                    {"repo": REPO, "pr_number": 6, "status": "running", "id": "j", "kind": kind}
                )
                raise RuntimeError("502")
            return SimpleNamespace(posted=True, reason=None)

    poster = StartsAJobThenFails()
    out = await cl.post_to_parent(
        _ctx(reviews, poster, jobs=jobs), PARENT, [f], ingest=reviews.ingest
    )
    assert [k["fingerprint"] for k in out.kept] == [fingerprint(f)]
    assert len(reviews.ingested) == 2  # the post, then its repair
    assert fingerprint(f) not in [x["fingerprint"] for x in reviews.ingested[1]["findings"]]
    assert poster.stacked == ["run-2", "run-3"]  # the repaired summary is republished
    assert "run-2" not in jobs.post_errors


async def _deferred(jobs: FakeJobsRepo, reviews: Repairing, f: dict) -> None:
    """A post whose publish failed while a review of the parent was queued (repair waits)."""

    class QueuesThenFails(Scripted):
        async def publish_stacked(self, run_id):
            self.stacked.append(run_id)
            jobs.jobs.append(
                {"repo": REPO, "pr_number": 6, "status": "pending", "id": "rv", "kind": "review"}
            )
            raise RuntimeError("502")

    await cl.post_to_parent(
        _ctx(reviews, QueuesThenFails(), jobs=jobs), PARENT, [f], ingest=reviews.ingest
    )
    jobs.runs["run-2"] = {"id": "run-2", "post_error": jobs.post_errors["run-2"]}


def _parent_job_ctx(reviews: Repairing, poster: Poster, jobs: FakeJobsRepo) -> SimpleNamespace:
    ctx = _ctx(reviews, poster, jobs=jobs)
    ctx.job = {"id": "rv", "repo": REPO, "pr_number": 6, "head_sha": "1" * 40}
    return ctx


async def test_a_deferred_repair_runs_once_the_parent_review_ends_without_a_new_run() -> None:
    reviews = Repairing(_parent_doc())
    jobs = FakeJobsRepo()
    f = _f("a.py", 5, "a parent change")
    await _deferred(jobs, reviews, f)
    poster = Scripted()
    # Still queued: nothing yet.
    assert (
        await cl.resume_repair(_parent_job_ctx(reviews, poster, jobs), 6, ingest=reviews.ingest)
        is None
    )
    # The parent's review ended skipped (say, already reviewed): it recorded no run.
    jobs.jobs[-1]["status"] = "skipped"
    rid = await cl.resume_repair(_parent_job_ctx(reviews, poster, jobs), 6, ingest=reviews.ingest)
    assert rid == "run-3"
    repaired = reviews.ingested[-1]
    assert fingerprint(f) not in [x["fingerprint"] for x in repaired["findings"]]
    assert len(repaired["findings"]) == len(reviews.ingested[0]["findings"]) - 1
    assert "could not be posted here" in repaired["summary"]
    assert not review_errors(repaired)
    assert poster.stacked == ["run-3"]  # the failed publish may have left a summary: refresh
    assert jobs.post_errors["run-2"]["reason"] == "cross_layer_repaired"
    # Applied once.
    jobs.runs["run-3"] = {"id": "run-3"}
    assert (
        await cl.resume_repair(_parent_job_ctx(reviews, poster, jobs), 6, ingest=reviews.ingest)
        is None
    )


async def test_a_deferred_repair_republishes_when_the_post_had_published() -> None:
    reviews = Repairing(_parent_doc())
    jobs = FakeJobsRepo()
    f = _f("a.py", 5, "a parent change")

    class QueuesThenRefused(Scripted):
        async def publish_stacked(self, run_id):
            self.stacked.append(run_id)
            jobs.jobs.append(
                {"repo": REPO, "pr_number": 6, "status": "pending", "id": "rv", "kind": "review"}
            )
            return SimpleNamespace(posted=True, reason=None, inline_unanchored=[fingerprint(f)])

    await cl.post_to_parent(
        _ctx(reviews, QueuesThenRefused(), jobs=jobs), PARENT, [f], ingest=reviews.ingest
    )
    jobs.runs["run-2"] = {"id": "run-2", "post_error": jobs.post_errors["run-2"]}
    jobs.jobs[-1]["status"] = "failed"
    poster = Scripted()
    assert (
        await cl.resume_repair(_parent_job_ctx(reviews, poster, jobs), 6, ingest=reviews.ingest)
        == "run-3"
    )
    assert poster.stacked == ["run-3"]  # the sticky summary loses the unanchorable finding


async def test_a_parent_review_that_records_a_run_makes_the_pending_repair_moot() -> None:
    reviews = Repairing(_parent_doc())
    jobs = FakeJobsRepo()
    f = _f("a.py", 5, "a parent change")
    await _deferred(jobs, reviews, f)
    jobs.jobs[-1]["status"] = "succeeded"
    await reviews.ingest(None, _parent_doc(), None)  # the parent's own review: run-3
    jobs.runs["run-3"] = {"id": "run-3"}
    before = len(reviews.ingested)
    assert (
        await cl.resume_repair(_parent_job_ctx(reviews, Scripted(), jobs), 6, ingest=reviews.ingest)
        is None
    )
    assert len(reviews.ingested) == before


async def test_a_sibling_post_applies_a_pending_repair_before_building_on_the_run() -> None:
    reviews = Repairing(_parent_doc())
    jobs = FakeJobsRepo()
    first = _f("a.py", 5, "a parent change")
    await _deferred(jobs, reviews, first)
    jobs.jobs[-1]["status"] = "skipped"
    other = _f("a.py", 6, "another parent line")
    poster = Scripted()
    out = await cl.post_to_parent(
        _ctx(reviews, poster, jobs=jobs), PARENT, [other], ingest=reviews.ingest
    )
    assert [x["fingerprint"] for x in out.posted] == [fingerprint(other)]
    repaired, sibling = reviews.ingested[-2:]
    assert fingerprint(first) not in [x["fingerprint"] for x in repaired["findings"]]
    fps = [x["fingerprint"] for x in sibling["findings"]]
    assert fingerprint(other) in fps and fingerprint(first) not in fps
    assert poster.stacked == ["run-3", "run-4"]  # the repaired summary, then the sibling's


async def test_a_parent_row_closed_while_the_repair_waited_stays_closed() -> None:
    """A recheck (fixed) or a withdraw during the wait: the resumed repair must not reopen it."""
    parent_doc = _parent_doc()
    reviews = Repairing(parent_doc)
    reviews.rows = [
        {"fingerprint": x["fingerprint"], "status": "open"} for x in parent_doc["findings"]
    ]
    jobs = FakeJobsRepo()
    f = _f("a.py", 5, "a parent change")
    await _deferred(jobs, reviews, f)
    jobs.jobs[-1]["status"] = "skipped"
    still_open, closed = (x["fingerprint"] for x in parent_doc["findings"][:2])
    assert {still_open, closed} <= {x["fingerprint"] for x in reviews.ingested[0]["findings"]}
    reviews.rows[1]["status"] = "fixed"  # a recheck fixed it while the repair waited
    rid = await cl.resume_repair(
        _parent_job_ctx(reviews, Scripted(), jobs), 6, ingest=reviews.ingest
    )
    assert rid == "run-3"
    fps = [x["fingerprint"] for x in reviews.ingested[-1]["findings"]]
    assert fps == [still_open]


async def test_a_parent_that_moved_on_makes_the_pending_repair_moot() -> None:
    reviews = Repairing(_parent_doc())
    jobs = FakeJobsRepo()
    f = _f("a.py", 5, "a parent change")
    await _deferred(jobs, reviews, f)
    jobs.jobs[-1].update(status="skipped", head_sha="2" * 40)  # a push's review, no run
    jobs.jobs.append({"repo": REPO, "pr_number": 6, "status": "succeeded", "head_sha": "2" * 40})
    before = len(reviews.ingested)
    ctx = _parent_job_ctx(reviews, Scripted(), jobs)
    assert await cl.resume_repair(ctx, 6, ingest=reviews.ingest) is None
    assert len(reviews.ingested) == before
    assert jobs.post_errors["run-2"] == {"reason": "cross_layer_repair_moot"}


async def test_resume_repair_never_raises() -> None:
    class Broken(FakeJobsRepo):
        async def get_run(self, run_id, *, tenant_id=""):
            raise RuntimeError("db down")

    reviews = Repairing(_parent_doc())
    ctx = _parent_job_ctx(reviews, Scripted(), Broken())
    assert await cl.resume_repair(ctx, 6, ingest=reviews.ingest) is None


async def test_a_summary_only_parent_finding_on_a_restack_record_counts_as_raised() -> None:
    """A parent restack carries its run's posted_at: its summary-only rows stay raised."""
    from datetime import UTC, datetime

    reviews = Repairing(_parent_doc())
    f = _f("a.py", 5, "a parent change")
    reviews.rows = [{"fingerprint": fingerprint(f), "status": "open", "last_run_id": "restack"}]
    jobs = FakeJobsRepo()
    jobs.runs["published"] = {"id": "published", "posted_at": datetime.now(UTC)}
    jobs.runs["restack"] = {"id": "restack", "posted_at": None}
    assert await jobs.carry_run_post("restack", "published")
    out = await cl.post_to_parent(
        _ctx(reviews, Scripted(), jobs=jobs), PARENT, [f], ingest=reviews.ingest
    )
    assert out.posted == [] and len(out.already) == 1
    assert reviews.ingested == []


async def test_all_comments_live_after_a_late_failure_refresh_the_summary_once() -> None:
    reviews = Repairing(_parent_doc())
    a = _f("a.py", 5, "a parent change")
    poster = AcceptedThenFails([fingerprint(a)])
    out = await cl.post_to_parent(_ctx(reviews, poster), PARENT, [a], ingest=reviews.ingest)
    assert [f["fingerprint"] for f in out.posted] == [fingerprint(a)]
    assert poster.stacked == ["run-2", "run-2"]  # the failed publish, then one refresh


async def test_a_failed_summary_refresh_is_logged_and_changes_nothing_else() -> None:
    from structlog.testing import capture_logs

    reviews = Repairing(_parent_doc())
    a = _f("a.py", 5, "a parent change")
    poster = AcceptedThenFails([fingerprint(a)])
    poster.results = [RuntimeError("502"), RuntimeError("502 again")]
    with capture_logs() as logs:
        out = await cl.post_to_parent(_ctx(reviews, poster), PARENT, [a], ingest=reviews.ingest)
    assert len(out.posted) == 1 and out.kept == []
    assert any(e["event"] == "reviews.cross_layer_summary_refresh_failed" for e in logs)


async def test_the_worker_resumes_a_pending_repair_after_a_review_job(monkeypatch) -> None:
    from neura.db.models.review import NewReviewJob
    from neura.reviews.handlers import JobResult
    from neura.reviews.worker import ReviewWorker

    jobs = FakeJobsRepo()
    await jobs.enqueue(
        NewReviewJob(kind="review", repo=REPO, pr_number=6, head_sha="1" * 40, dedupe_key="k")
    )
    calls: list[tuple] = []

    async def resume(ctx, pr, *, ingest):
        calls.append((ctx.job["pr_number"], pr, jobs.jobs[0]["status"]))
        raise RuntimeError("never escapes")

    monkeypatch.setattr(cl, "resume_repair", resume)

    async def handler(ctx):
        return JobResult("skipped", "already_reviewed")

    class Rows:
        async def list_findings(self, **kw):
            return []

    worker = ReviewWorker(
        jobs_repo=jobs,
        review_repo=Rows(),
        sessions=None,
        poster=None,
        resolve=lambda kind: handler,
    )
    claimed = await jobs.claim(worker.worker_id)
    result = await worker.run_job(claimed)
    assert result.status == "skipped"
    assert calls == [(6, 6, "skipped")]  # after the job ended, so it no longer counts as pending
