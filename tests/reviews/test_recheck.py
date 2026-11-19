"""Recheck handler against fakes: verifier verdicts, D12 transitions, resolve rules (F4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

pytest.importorskip("neura_review.recheck")

from neura_review.recheck.verdict import FindingVerdict, uncertain  # noqa: E402

from neura.reviews import recheck  # noqa: E402
from neura.reviews.status_bridge import ThreadState  # noqa: E402

HEAD = "c" * 40
OLD = "a" * 40
FP1, FP2, FP3 = "0123456789abcdef", "fedcba9876543210", "00000000000000aa"
EV = [{"path": "app.py", "line": 2, "quote": "b = 3"}]


def frow(fp: str, n: int, **kw: Any) -> dict[str, Any]:
    base = {
        "id": f"00000000-0000-0000-0000-00000000000{n}",
        "fingerprint": fp,
        "status": "open",
        "blocking": True,
        "severity": "P1",
        "title": "t",
        "body": "b",
        "path": "app.py",
        "start_line": 2,
        "end_line": 2,
        "category": "logic",
        "taxonomy_class": "logic-error",
        "mechanism_key": "m",
        "existing_code": "b = 2",
        "last_seen_head_sha": OLD,
        "github_thread_id": f"PRRT_{n}",
        "github_comment_id": 500 + n,
        "disputed_by_human": False,
        "resolved_by_bot_sha": None,
    }
    base.update(kw)
    return base


def fixed(fp: str) -> FindingVerdict:
    return FindingVerdict.from_dict(
        {
            "fingerprint": fp,
            "verdict": "fixed",
            "recheck_passed": True,
            "siblings_passed": True,
            "explanation": "gone",
            "evidence": EV,
        }
    )


def not_fixed(fp: str) -> FindingVerdict:
    return FindingVerdict.from_dict(
        {
            "fingerprint": fp,
            "verdict": "not_fixed",
            "recheck_passed": False,
            "siblings_passed": False,
            "explanation": "still there",
            "evidence": EV,
        }
    )


@dataclass
class Result:
    status: str
    verdicts: list[FindingVerdict]
    reason: str | None = None
    usage: dict[str, Any] = field(
        default_factory=lambda: {"input_tokens": 10, "output_tokens": 2, "turns": 3}
    )


class Runner:
    def __init__(self, result: Result) -> None:
        self.result = result
        self.specs: list[dict[str, Any]] = []
        self.installations: list[int | None] = []

    async def run_recheck(self, spec: dict[str, Any], *, installation_id=None) -> Result:
        self.specs.append(spec)
        self.installations.append(installation_id)
        return self.result


class Poster:
    def __init__(self, resolve_ok: bool = True) -> None:
        self.calls: list[tuple[str, Any, dict[str, Any]]] = []
        self.resolve_ok = resolve_ok

    async def resolve_thread(self, finding_id: Any, **kw: Any) -> bool:
        self.calls.append(("resolve", finding_id, kw))
        return self.resolve_ok

    async def unresolve_thread(self, finding_id: Any, **kw: Any) -> bool:
        self.calls.append(("unresolve", finding_id, kw))
        return True

    async def update_summary(self, run_id: Any) -> int:
        self.calls.append(("summary", run_id, {}))
        return 1


class Store:
    def __init__(
        self, rows: list[dict[str, Any]], replies: dict[str, list[dict[str, Any]]] | None = None
    ) -> None:
        self.rows = {r["id"]: dict(r) for r in rows}
        self.replies = replies or {}
        self.events: list[tuple[str, str, dict[str, Any]]] = []
        self.resolved_by_bot: dict[str, str] = {}

    async def apply_change(
        self, change: Any, *, run_id: str | None = None, tenant_id: str = "default"
    ) -> bool:
        r = self.rows[change.finding_id]
        if r["status"] != change.from_status:
            return False
        r["status"] = change.to_status
        r["disputed_by_human"] = r["disputed_by_human"] or change.disputed_by_human
        if change.event_kind:
            self.events.append((change.finding_id, change.event_kind, change.payload))
        return True

    async def record_event(
        self, finding_id: str, event: str, payload: dict[str, Any], **kw: Any
    ) -> None:
        self.events.append((finding_id, event, payload))

    async def mark_resolved_by_bot(self, finding_id: str, sha: str, **kw: Any) -> None:
        self.resolved_by_bot[finding_id] = sha

    async def thread_replies(self, finding_id: str, **kw: Any) -> list[dict[str, Any]]:
        return self.replies.get(finding_id, [])


class Poller:
    def __init__(self, threads: list[ThreadState] | None = None, fail: bool = False) -> None:
        self.threads_ = threads or []
        self.fail = fail

    async def threads(self, repo: str, pr: int, installation_id: int | None) -> list[ThreadState]:
        if self.fail:
            raise RuntimeError("graphql down")
        return self.threads_


@dataclass
class Ctx:
    findings: list[dict[str, Any]]
    runner: Runner
    status_store: Store
    poster: Poster = field(default_factory=Poster)
    thread_poller: Poller = field(default_factory=Poller)
    job: dict[str, Any] = field(
        default_factory=lambda: {
            "id": "j-1",
            "repo": "acme/widget",
            "pr_number": 7,
            "head_sha": HEAD,
            "kind": "recheck",
        }
    )
    run: dict[str, Any] | None = field(
        default_factory=lambda: {
            "id": "r-1",
            "head_sha": OLD,
            "base_sha": "d" * 40,
            "runner": "codex",
            "model": "gpt",
            "effort": "high",
        }
    )
    installation_id: int | None = 130437722
    inbox: Any = None


def ctx_for(rows: list[dict[str, Any]], verdicts: list[FindingVerdict], **kw: Any) -> Ctx:
    status = kw.pop("status", "completed")
    store = kw.pop("store", None) or Store(rows, kw.pop("replies", None))
    return Ctx(
        findings=rows,
        runner=Runner(Result(status, verdicts, kw.pop("reason", None))),
        status_store=store,
        **kw,
    )


async def test_confirmed_fix_is_marked_fixed_and_resolved() -> None:
    rows = [frow(FP1, 1), frow(FP2, 2)]
    ctx = ctx_for(rows, [fixed(FP1), not_fixed(FP2)])
    res = await recheck.handle(ctx)
    assert res.status == "succeeded" and res.actions_applied == 1
    assert res.usage == {"tokens_in": 10, "tokens_out": 2, "turns": 3, "cost_usd": None}
    store = ctx.status_store
    assert store.rows[rows[0]["id"]]["status"] == "fixed"
    assert store.rows[rows[1]["id"]]["status"] == "open"
    assert ("resolve", rows[0]["id"], {"fixed_sha": HEAD, "job_id": "j-1"}) in ctx.poster.calls
    assert not any(c[0] == "resolve" and c[1] == rows[1]["id"] for c in ctx.poster.calls)
    assert store.resolved_by_bot == {rows[0]["id"]: HEAD}
    assert ("summary", "r-1", {}) in ctx.poster.calls
    kinds = [(e[0], e[1]) for e in store.events]
    assert (rows[0]["id"], "fixed") in kinds and (rows[1]["id"], "reseen") in kinds
    spec = ctx.runner.specs[0]
    assert (
        spec["previous_head_sha"] == OLD
        and spec["reviewer"] == "codex"
        and spec["head_sha"] == HEAD
    )
    assert [f["fingerprint"] for f in spec["findings"]] == [FP1, FP2]
    # the bridge clones with the job's installation (live e2e: it had none to clone with)
    assert ctx.runner.installations == [130437722]


async def test_spec_is_a_valid_recheck_request_once_a_mirror_is_added(tmp_path: Any) -> None:
    from neura_review.recheck.job import RecheckRequest

    ctx = ctx_for([frow(FP1, 1)], [fixed(FP1)])
    await recheck.handle(ctx)
    spec = {**ctx.runner.specs[0], "mirror": str(tmp_path)}
    req = RecheckRequest.from_mapping(spec)
    assert req.fingerprints == [FP1] and req.findings[0].finding_id == frow(FP1, 1)["id"]


@pytest.mark.parametrize("variant", ["flag", "status", "reply"])
async def test_never_resolves_a_thread_a_human_disputes(variant: str) -> None:
    kw: dict[str, Any] = {}
    r = frow(FP1, 1)
    if variant == "flag":
        r["disputed_by_human"] = True
    elif variant == "status":
        r["status"] = "disputed"
    else:
        kw["replies"] = {
            r["id"]: [
                {
                    "actor_login": "alice",
                    "actor_association": "MEMBER",
                    "actor_is_bot": False,
                    "actor_is_pr_author": True,
                    "body": "this is intentional, it is guarded upstream",
                }
            ]
        }
    ctx = ctx_for([r], [fixed(FP1)], **kw)
    res = await recheck.handle(ctx)
    assert res.status == "succeeded" and res.actions_applied == 0
    assert not any(c[0] == "resolve" for c in ctx.poster.calls)
    assert ctx.status_store.rows[r["id"]]["status"] == "fixed"  # D12: a verified fix still records
    ev = [e for e in ctx.status_store.events if e[1] == "fixed"][0]
    assert ev[2]["resolve_skipped"] == "human_dispute"


async def test_uncertain_and_failed_runs_change_nothing() -> None:
    rows = [frow(FP1, 1)]
    ctx = ctx_for(rows, [uncertain(FP1, "?")])
    res = await recheck.handle(ctx)
    assert res.status == "succeeded" and ctx.status_store.rows[rows[0]["id"]]["status"] == "open"
    assert not ctx.poster.calls

    ctx = ctx_for([frow(FP1, 1)], [fixed(FP1)], status="failed", reason="budget")
    res = await recheck.handle(ctx)
    assert res.status == "failed" and res.reason == "budget"
    assert ctx.status_store.rows[rows[0]["id"]]["status"] == "open" and not ctx.poster.calls
    assert [e[1] for e in ctx.status_store.events] == ["recheck_failed"]


async def test_no_open_findings_skips_the_runner() -> None:
    ctx = ctx_for(
        [frow(FP1, 1, status="dismissed"), frow(FP2, 2, status="fixed", resolved_by_bot_sha=HEAD)],
        [],
    )
    res = await recheck.handle(ctx)
    assert res.status == "succeeded" and res.reason == "no_open_findings" and ctx.runner.specs == []


async def test_regression_of_a_bot_resolved_finding_reopens_and_unresolves() -> None:
    r = frow(FP1, 1, status="fixed", resolved_by_bot_sha=OLD)
    ctx = ctx_for([r], [not_fixed(FP1)])
    res = await recheck.handle(ctx)
    assert res.actions_applied == 1
    assert ctx.status_store.rows[r["id"]]["status"] == "open"
    assert any(c[0] == "unresolve" and c[1] == r["id"] for c in ctx.poster.calls)
    assert "reopened" in [e[1] for e in ctx.status_store.events]


async def test_polled_human_resolve_is_resolved_unchanged_then_verifier_can_fix() -> None:
    r = frow(FP1, 1)
    poller = Poller([ThreadState("PRRT_1", True, "carol", (501,))])
    ctx = ctx_for([r], [fixed(FP1)], thread_poller=poller)
    res = await recheck.handle(ctx)
    assert res.status == "succeeded"
    kinds = [e[1] for e in ctx.status_store.events]
    assert kinds[:2] == ["resolved_unchanged", "fixed"]
    assert ctx.status_store.rows[r["id"]]["status"] == "fixed"
    assert ctx.runner.specs[0]["findings"][0]["status"] == "resolved_unchanged"


async def test_poll_failure_does_not_stop_the_recheck() -> None:
    ctx = ctx_for([frow(FP1, 1)], [fixed(FP1)], thread_poller=Poller(fail=True))
    res = await recheck.handle(ctx)
    assert res.status == "succeeded" and res.actions_applied == 1


async def test_unposted_finding_is_fixed_without_a_resolve() -> None:
    r = frow(FP3, 3, github_thread_id=None, github_comment_id=None, severity="P3")
    ctx = ctx_for([r], [fixed(FP3)])
    await recheck.handle(ctx)
    assert ctx.status_store.rows[r["id"]]["status"] == "fixed"
    assert not any(c[0] == "resolve" for c in ctx.poster.calls)


async def test_failed_resolve_is_not_recorded_as_bot_resolved() -> None:
    r = frow(FP1, 1)
    ctx = ctx_for([r], [fixed(FP1)], poster=Poster(resolve_ok=False))
    res = await recheck.handle(ctx)
    assert res.actions_applied == 0 and ctx.status_store.resolved_by_bot == {}


async def test_concurrent_change_wins() -> None:
    r = frow(FP1, 1)
    store = Store([r])
    store.rows[r["id"]]["status"] = "dismissed"  # a maintainer dismissed it while the verifier ran
    ctx = ctx_for([r], [fixed(FP1)], store=store)
    await recheck.handle(ctx)
    assert store.rows[r["id"]]["status"] == "dismissed" and not any(
        c[0] == "resolve" for c in ctx.poster.calls
    )


def test_store_needs_db_or_store() -> None:
    with pytest.raises(RuntimeError):
        recheck._store_for(object())


def test_store_falls_back_to_the_worker_repositories_pool() -> None:
    """The worker's JobContext carries review_repo/jobs_repo, not db (live e2e, 2026-11-01)."""
    from types import SimpleNamespace

    pool = object()
    ctx = SimpleNamespace(review_repo=SimpleNamespace(_db=pool), jobs_repo=None)
    store = recheck._store_for(ctx)
    assert isinstance(store, recheck.PgFindingStatusStore) and store._db is pool


async def test_failed_resolve_is_retried_on_the_next_recheck() -> None:
    r = frow(FP1, 1, status="fixed", resolved_by_bot_sha=None)
    ctx = ctx_for([r], [fixed(FP1)])
    res = await recheck.handle(ctx)
    assert res.actions_applied == 1
    assert any(c[0] == "resolve" and c[1] == r["id"] for c in ctx.poster.calls)
    assert ctx.status_store.resolved_by_bot == {r["id"]: HEAD}


async def test_retry_resolve_skips_a_disputed_fix() -> None:
    r = frow(FP1, 1, status="fixed", resolved_by_bot_sha=None, disputed_by_human=True)
    ctx = ctx_for([r], [fixed(FP1)])
    res = await recheck.handle(ctx)
    assert res.status == "succeeded" and res.actions_applied == 0
    assert not any(c[0] == "resolve" for c in ctx.poster.calls)


async def test_push_recheck_without_a_run_uses_the_latest_reviewed_run() -> None:
    """Live e2e 2026-11-01: a push's recheck job has no run_id, so base_sha was None."""
    rows = [frow(FP1, 1)]
    ctx = ctx_for(rows, [fixed(FP1)])
    ctx.run = None

    class Reviews:
        async def list_runs(self, *, repo, pr_number, tenant_id):
            return [
                {"status": "queued", "base_sha": None},
                {
                    "status": "completed",
                    "base_sha": "e" * 40,
                    "head_sha": OLD,
                    "runner": "claude",
                    "model": "m",
                    "effort": "medium",
                },
            ]

    ctx.review_repo = Reviews()
    await recheck.handle(ctx)
    spec = ctx.runner.specs[0]
    assert spec["base_sha"] == "e" * 40 and spec["previous_head_sha"] == OLD


async def test_push_recheck_after_a_rebase_uses_the_current_heads_base() -> None:
    """Stacked PRs (decision 3): the rebase push's run carries the new base; verify against it."""
    rows = [frow(FP1, 1)]
    ctx = ctx_for(rows, [fixed(FP1)])
    ctx.run = None
    ctx.review_repo = ReviewedRuns()

    class Jobs:
        async def latest_run_for_head(self, repo, pr_number, head_sha, *, tenant_id):
            assert head_sha == HEAD
            return {"id": "queued-run", "base_sha": "d" * 40}

    ctx.jobs_repo = Jobs()
    await recheck.handle(ctx)
    spec = ctx.runner.specs[0]
    assert spec["base_sha"] == "d" * 40 and spec["previous_head_sha"] == OLD


class ReviewedRuns:
    async def list_runs(self, *, repo, pr_number, tenant_id):
        return [
            {"id": "queued-run", "status": "queued", "base_sha": None},
            {
                "id": "reviewed-run",
                "status": "degraded",
                "base_sha": "e" * 40,
                "head_sha": OLD,
                "runner": "claude",
                "model": "m",
                "effort": "medium",
            },
        ]


async def test_push_fix_refreshes_the_selected_review_summary() -> None:
    ctx = ctx_for([frow(FP1, 1)], [fixed(FP1)])
    ctx.run = None
    ctx.review_repo = ReviewedRuns()
    await recheck.handle(ctx)
    assert ("summary", "reviewed-run", {}) in ctx.poster.calls
    assert not any(c[0] == "summary" and c[1] == "queued-run" for c in ctx.poster.calls)


@pytest.mark.parametrize("other_finding", [False, True])
async def test_retry_after_fix_refreshes_summary_without_resolving_again(other_finding) -> None:
    rows = [frow(FP1, 1, status="fixed", resolved_by_bot_sha=HEAD)]
    verdicts = []
    if other_finding:
        rows.append(frow(FP2, 2, status="disputed", disputed_by_human=True))
        verdicts.append(not_fixed(FP2))
    ctx = ctx_for(rows, verdicts)
    ctx.run = None
    ctx.review_repo = ReviewedRuns()
    result = await recheck.handle(ctx)
    assert result.status == "succeeded"
    assert ("summary", "reviewed-run", {}) in ctx.poster.calls
    assert not any(c[0] == "resolve" for c in ctx.poster.calls)
    assert len(ctx.runner.specs) == int(other_finding)
