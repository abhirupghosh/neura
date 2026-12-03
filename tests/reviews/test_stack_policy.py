"""Stack mode: a stacked PR's policy follows its stack root's base (owner decision 2)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from structlog.testing import capture_logs

from neura.github.stack import StackEntry, StackResolution, resolve_stack
from neura.reviews import stack_policy as sp

REPO = "abhirupghosh/platform"


def _entry(number: int, base: str, head: str, position: int, current: bool = False) -> StackEntry:
    return StackEntry(
        number=number,
        title=f"PR {number}",
        state="open",
        head_ref=head,
        base_ref=base,
        author_login="dev",
        html_url=f"https://github.com/{REPO}/pull/{number}",
        is_current=current,
        position=position,
        head_sha=f"{number:040d}"[-40:],
        base_sha="b" * 40,
    )


def _stack(*links: tuple[int, str, str], current: int, truncated: bool = False):
    entries = [
        _entry(n, base, head, i, current=(n == current)) for i, (n, base, head) in enumerate(links)
    ]
    return StackResolution(
        entries=entries,
        default_branch="main",
        truncated_parents=truncated,
        truncated_children=False,
    )


# ----------------------------------------------------------------- policy_base_ref


def test_lone_pr_uses_its_own_base() -> None:
    res = _stack((10, "staging", "feat/a"), current=10)
    decided = sp.policy_base_ref(res, ("staging",))
    assert decided == sp.PolicyBase(base_ref="staging", stack_size=1)
    assert decided.record() == {"policy_base_source": "own_base"}


def test_child_of_a_staging_root_gets_staging() -> None:
    res = _stack(
        (10, "staging", "feat/a"), (11, "feat/a", "feat/b"), (12, "feat/b", "feat/c"), current=12
    )
    decided = sp.policy_base_ref(res, ("staging",))
    assert decided is not None
    assert (decided.base_ref, decided.root, decided.source) == ("staging", 10, "stack_root")
    assert decided.record() == {
        "policy_base_source": "stack_root",
        "stack_root": 10,
        "stack_size": 3,
    }


def test_walk_stops_at_the_first_policy_base_below_the_pr() -> None:
    # An open release PR (staging -> main) must not pull a staging stack onto main.
    res = _stack(
        (5, "main", "staging"), (10, "staging", "feat/a"), (11, "feat/a", "feat/b"), current=11
    )
    decided = sp.policy_base_ref(res, ("staging",))
    assert decided is not None and (decided.base_ref, decided.root) == ("staging", 10)


def test_child_of_a_non_policy_root_follows_the_root() -> None:
    res = _stack((10, "main", "feat/a"), (11, "feat/a", "feat/b"), current=11)
    decided = sp.policy_base_ref(res, ("staging",))
    assert decided is not None and (decided.base_ref, decided.root) == ("main", 10)


def test_children_above_the_pr_never_decide() -> None:
    res = _stack((10, "main", "feat/a"), (11, "feat/a", "feat/b"), current=10)
    decided = sp.policy_base_ref(res, ("feat/a",))
    assert decided is not None and (decided.base_ref, decided.root) == ("main", None)


def test_a_truncated_parent_walk_cannot_decide() -> None:
    res = _stack((10, "feat/z", "feat/a"), (11, "feat/a", "feat/b"), current=11, truncated=True)
    assert sp.policy_base_ref(res, ("staging",)) is None


def test_parent_entry_is_the_pr_below() -> None:
    res = _stack((10, "staging", "feat/a"), (11, "feat/a", "feat/b"), current=11)
    parent = sp.parent_entry(res)
    assert parent is not None and parent.number == 10
    assert sp.parent_entry(_stack((10, "staging", "feat/a"), current=10)) is None


# ----------------------------------------------------------------- the resolver cache


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


async def test_resolver_caches_per_pr_and_expires() -> None:
    calls: list[tuple[int, str, int]] = []

    async def resolve(install, repo, number):
        calls.append((install, repo, number))
        return _stack((number, "staging", "feat/a"), current=number)

    clock = Clock()
    r = sp.StackResolver(resolve, ttl_s=300, clock=clock)
    first = await r.resolve(1, "abhirupghosh/Platform", 10)
    assert await r.resolve(1, REPO, 10) is first
    assert len(calls) == 1 and calls[0][1] == REPO
    clock.t = 301
    await r.resolve(1, REPO, 10)
    assert len(calls) == 2


async def test_resolver_caches_failures_briefly_and_logs_them() -> None:
    calls = 0

    async def resolve(install, repo, number):
        nonlocal calls
        calls += 1
        raise RuntimeError("github down")

    clock = Clock()
    r = sp.StackResolver(resolve, ttl_s=300, failure_ttl_s=60, clock=clock)
    with capture_logs() as logs:
        assert await r.resolve(1, REPO, 10) is None
    assert any(e["event"] == "reviews.stack_resolution_failed" for e in logs)
    assert await r.resolve(1, REPO, 10) is None
    assert calls == 1
    clock.t = 61
    await r.resolve(1, REPO, 10)
    assert calls == 2


async def test_resolver_keeps_a_bounded_number_of_entries() -> None:
    async def resolve(install, repo, number):
        return _stack((number, "staging", "x"), current=number)

    r = sp.StackResolver(resolve, ttl_s=300, max_entries=3, clock=Clock())
    for n in range(1, 6):
        await r.resolve(1, REPO, n)
    assert len(r._cache) == 3
    assert r.calls == 5


async def test_default_resolve_keeps_the_stack_max_depth(monkeypatch) -> None:
    import inspect

    seen: dict[str, Any] = {}

    class Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def get_pr_status(self, owner, repo, number):
            return {"state": "open", "head": {"sha": "x"}, "n": (owner, repo, number)}

    async def fake_resolve(client, owner, repo, number, **kw):
        seen.update(owner=owner, repo=repo, number=number, kw=kw)
        return _stack((number, "staging", "x"), current=number)

    import neura.github.client as client_mod
    import neura.github.stack as stack_mod

    monkeypatch.setattr(client_mod.GitHubClient, "from_installation", classmethod(Client))
    monkeypatch.setattr(stack_mod, "resolve_stack", fake_resolve)
    await sp._github_resolve(1, REPO, 12)
    assert seen == {"owner": "abhirupghosh", "repo": "platform", "number": 12, "kw": {}}
    assert inspect.signature(resolve_stack).parameters["max_depth"].default == 25
    pulled = await sp.StackResolver(fake_resolve).pull(1, REPO, 12)
    assert pulled["n"] == ("abhirupghosh", "platform", 12)


async def test_pull_failure_is_none_and_logged() -> None:
    async def broken(install, repo, number):
        raise RuntimeError("github down")

    r = sp.StackResolver(lambda *a: None, pull=broken)
    with capture_logs() as logs:
        assert await r.pull(1, REPO, 3) is None
    assert any(e["event"] == "reviews.stack_pull_failed" for e in logs)


def test_parent_entry_stops_at_long_lived_bases() -> None:
    res = _stack((5, "main", "staging"), (10, "staging", "feat/a"), current=10)
    assert sp.parent_entry(res, ("staging",)) is None
    assert sp.parent_entry(_stack((5, "x", "main"), (10, "main", "feat/a"), current=10)) is None


# ----------------------------------------------------------------- stack_base_ref


class Resolver:
    def __init__(self, resolution: StackResolution | None) -> None:
        self.resolution = resolution
        self.calls = 0

    async def resolve(self, install, repo, number):
        self.calls += 1
        return self.resolution


def _ctx(resolver: Any = None, installation: int | None = 1):
    runner = SimpleNamespace()
    if resolver is not None:
        runner.stack_resolver = resolver
    return SimpleNamespace(runner=runner, installation_id=installation)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in ("REVIEW_STACK_POLICY", "REVIEW_ENSEMBLE_BASES", "REVIEW_STAGING_ENSEMBLE"):
        monkeypatch.delenv(name, raising=False)


async def test_stack_base_ref_uses_the_stack_root() -> None:
    res = _stack((10, "staging", "feat/a"), (11, "feat/a", "feat/b"), current=11)
    with capture_logs() as logs:
        decided = await sp.stack_base_ref(_ctx(Resolver(res)), REPO, 11, "feat/a")
    assert (decided.base_ref, decided.root) == ("staging", 10)
    assert any(e["event"] == "reviews.stack_policy_base" for e in logs)


async def test_stack_base_ref_falls_back_to_the_own_base_and_logs() -> None:
    with capture_logs() as logs:
        decided = await sp.stack_base_ref(_ctx(Resolver(None)), REPO, 11, "feat/a")
    assert (decided.base_ref, decided.source, decided.root) == ("feat/a", "fallback", None)
    [warn] = [e for e in logs if e["event"] == "reviews.stack_resolution_failed"]
    assert warn["fallback"] == "own_base"


async def test_stack_base_ref_off_or_without_a_resolver_is_the_own_base(monkeypatch) -> None:
    decided = await sp.stack_base_ref(_ctx(None), REPO, 11, "feat/a")
    assert (decided.base_ref, decided.source) == ("feat/a", "own_base")
    monkeypatch.setenv("REVIEW_STACK_POLICY", "off")
    resolver = Resolver(_stack((10, "staging", "feat/a"), (11, "feat/a", "b"), current=11))
    decided = await sp.stack_base_ref(_ctx(resolver), REPO, 11, "feat/a")
    assert (decided.base_ref, resolver.calls) == ("feat/a", 0)


# ----------------------------------------------------------------- plan_review end to end


async def _plan(pr: int, resolver: Any):
    from neura.db.models.review import NewReviewJob
    from neura.reviews import staging
    from tests.reviews.fakes import FakeJobsRepo

    jobs = FakeJobsRepo()
    jobs.runs[f"run-{pr}"] = {
        "id": f"run-{pr}",
        "repo": REPO,
        "pr_number": pr,
        "head_sha": "c" * 40,
        "base_ref": "feat/a",
        "status": "queued",
    }
    job = (
        await jobs.enqueue(
            NewReviewJob(kind="review", repo=REPO, pr_number=pr, head_sha="c" * 40, dedupe_key="k")
        )
    ).job
    job.update(status="running", claimed_by="w")
    runner = SimpleNamespace()
    if resolver is not None:
        runner.stack_resolver = resolver
    ctx = SimpleNamespace(
        runner=runner,
        installation_id=1,
        jobs_repo=jobs,
        review_repo=SimpleNamespace(),
        job=job,
        tenant_id="platform",
        worker_id="w",
        now=datetime.now(UTC),
    )
    return await staging.plan_review(ctx), job


async def test_a_child_of_a_staging_pr_gets_the_staging_ensemble() -> None:
    pytest.importorskip("neura_review.packer.review_policy")
    res = _stack((10, "staging", "feat/a"), (11, "feat/a", "feat/b"), current=11)
    plan, job = await _plan(11, Resolver(res))
    assert plan.policy is not None
    assert plan.note["stack_root"] == 10 and plan.note["base_ref"] == "staging"
    assert plan.note["own_base_ref"] == "feat/a"
    assert job["result"]["stack_root"] == 10
    # Its own base alone does not qualify.
    lone, _ = await _plan(12, None)
    assert lone.policy is None


# ----------------------------------------------------------------- resolve_stack shas


async def test_resolve_stack_entries_carry_head_and_base_shas() -> None:
    from neura.github.client import OpenPRsIndex

    def pr(number, base, head):
        return {
            "number": number,
            "state": "open",
            "head": {"ref": head, "sha": f"{number}" * 40},
            "base": {"ref": base, "sha": "e" * 40, "repo": {"default_branch": "main"}},
        }

    parent, child = pr(1, "staging", "feat/a"), pr(2, "feat/a", "feat/b")

    class Client:
        async def get_pr_status(self, owner, repo, number):
            return child

        async def list_open_prs_index(self, owner, repo):
            return OpenPRsIndex(
                by_head_ref={"feat/a": parent, "feat/b": child},
                by_base_ref={"staging": [parent], "feat/a": [child]},
                has_more=False,
            )

    res = await resolve_stack(Client(), "o", "r", 2)
    assert [(e.number, e.head_sha[:2], e.base_sha[:1]) for e in res.entries] == [
        (1, "11", "e"),
        (2, "22", "e"),
    ]


def test_long_lived_branches_need_no_stack_lookup() -> None:
    assert sp.long_lived("staging", {}) and sp.long_lived("main", {})
    assert not sp.long_lived("feat/a", {}) and not sp.long_lived(None, {})
    env = {"REVIEW_STACK_ROOT_BRANCHES": "trunk"}
    assert sp.long_lived("trunk", env) and not sp.long_lived("main", env)


async def test_a_pr_into_main_is_not_resolved() -> None:
    resolver = Resolver(_stack((10, "main", "feat/a"), current=10))
    decided = await sp.stack_base_ref(_ctx(resolver), REPO, 10, "main")
    assert (decided.base_ref, resolver.calls) == ("main", 0)


def test_the_walk_stops_at_a_fork_so_the_own_base_decides() -> None:
    from dataclasses import replace

    res = _stack((10, "staging", "feat/a"), (11, "feat/a", "feat/b"), current=11)
    fork = replace(res.entries[0], head_repo="someone/platform")
    own = replace(res.entries[1], head_repo=REPO)
    res = StackResolution([fork, own], "main", False, False)
    decided = sp.policy_base_ref(res, ("staging",), REPO)
    assert decided is not None and (decided.base_ref, decided.root) == ("feat/a", None)
    assert sp.parent_entry(res, ("staging",), REPO) is None
    # Without the repo to compare (legacy callers), the walk is as before.
    assert sp.policy_base_ref(res, ("staging",)).root == 10
