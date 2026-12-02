"""RunnerBridge under a review policy (LIVE-CONTRACT A4) and the remote bridge's waits."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import respx

from neura.reviews import live_model_policy
from neura.reviews import runner_bridge as rb
from neura.reviews.review_policy import ReviewerPin

policies = pytest.importorskip("neura_review.packer.review_policy")


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return out.stdout.strip()


@pytest.fixture
def history(tmp_path: Path) -> dict[str, str | Path]:
    """base -> a -> b on main, and ``side`` off base (not an ancestor of b)."""
    work = tmp_path / "src"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "t@example.com")
    _git(work, "config", "user.name", "t")
    (work / "app.py").write_text("def f(x):\n    return x\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "base")
    base = _git(work, "rev-parse", "HEAD")
    (work / "app.py").write_text("def f(x):\n    return x.y\n")
    _git(work, "commit", "-q", "-am", "fix: a")
    a = _git(work, "rev-parse", "HEAD")
    (work / "app.py").write_text("def f(x):\n    return x.y.z\n")
    _git(work, "commit", "-q", "-am", "b")
    b = _git(work, "rev-parse", "HEAD")
    _git(work, "checkout", "-q", "-b", "side", base)
    (work / "other.py").write_text("x = 1\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "side")
    side = _git(work, "rev-parse", "HEAD")
    _git(work, "checkout", "-q", "main")
    return {"work": work, "base": base, "a": a, "b": b, "side": side}


@pytest.fixture
def bridge(tmp_path, history, monkeypatch):
    real_fetch = rb.fetch_mirror

    def local_fetch(repo, token, dest, refs, *, url=None, optional_refs=()):
        return real_fetch(
            repo, token, dest, refs, url=str(history["work"]), optional_refs=optional_refs
        )

    monkeypatch.setattr(rb, "fetch_mirror", local_fetch)
    calls: list[dict] = []
    real_run = rb.procs.run

    def recording_run(argv, **kwargs):
        if "neura_review.packer" in argv:
            calls.append({"argv": list(argv), "timeout": kwargs.get("timeout")})
        return real_run(argv, **kwargs)

    monkeypatch.setattr(rb.procs, "run", recording_run)

    async def token(installation_id, repo):
        return "unused"

    b = rb.RunnerBridge(token_provider=token, scratch_root=tmp_path / "scratch")
    b.packer_calls = calls  # type: ignore[attr-defined]
    return b


def _arg(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv else None


async def _prepare(bridge, history, **kw):
    return await bridge.prepare_review(
        job_id=str(uuid.uuid4()),
        repo="acme/widget",
        pr_number=3,
        base_sha=str(history["base"]),
        head_sha=str(history["b"]),
        installation_id=1,
        **kw,
    )


@pytest.mark.asyncio
async def test_policy_review_builds_the_ensemble_pack_and_pins_the_job(bridge, history) -> None:
    prepared = await _prepare(bridge, history, mode="incremental", policy=policies.E3_STAGING)
    try:
        (call,) = bridge.packer_calls
        assert _arg(call["argv"], "--policy") == "e3-staging"
        assert call["timeout"] == rb.POLICY_PACKER_TIMEOUT_S == 1800
        job = prepared.job
        assert (job.reviewer, job.model, job.effort) == ("codex", "gpt-6.1-sol", "high")
        assert (job.budgets.time_s, job.budgets.tokens) == (3600, 4_000_000)
        assert job.mode == "full"
        assert prepared.policy is policies.E3_STAGING
        assert prepared.choice.reason == "review_policy_pin"
        manifest = json.loads((job.pack_dir / "context-pack.manifest.json").read_text())
        assert manifest["review_policy"] == {"name": "e3-staging", "version": 1}
        assert manifest["ensemble"]["top_k"] == 20
        assert all(
            (job.pack_dir / d / "context-pack.md").is_file()
            for d in manifest["ensemble"]["pass_dirs"]
        )
    finally:
        prepared.cleanup()


@pytest.mark.asyncio
async def test_without_a_policy_the_pack_and_job_are_todays(bridge, history) -> None:
    prepared = await _prepare(bridge, history)
    try:
        (call,) = bridge.packer_calls
        assert "--policy" not in call["argv"] and call["timeout"] == rb.PACKER_TIMEOUT_S
        assert _arg(call["argv"], "--base") == history["base"]
        assert prepared.job.budgets.time_s == 1200 and prepared.policy is None
        manifest = json.loads((prepared.job.pack_dir / "context-pack.manifest.json").read_text())
        assert "ensemble" not in manifest and "review_policy" not in manifest
    finally:
        prepared.cleanup()


@pytest.mark.asyncio
async def test_reviewer_pin_alone_keeps_todays_pack_and_budget(bridge, history) -> None:
    pin = ReviewerPin("codex", "gpt-6.1-sol", "high")
    prepared = await _prepare(bridge, history, reviewer_pin=pin, time_s=300, tokens=10)
    try:
        job = prepared.job
        assert (job.reviewer, job.model, job.effort) == ("codex", "gpt-6.1-sol", "high")
        assert (job.budgets.time_s, job.budgets.tokens) == (300, 10)
        assert "--policy" not in bridge.packer_calls[0]["argv"]
    finally:
        prepared.cleanup()


@pytest.mark.asyncio
async def test_live_choice_counts_the_packs_in_scope_files(bridge, history, monkeypatch) -> None:
    prepared = await _prepare(bridge, history)
    try:
        assert prepared.choice.in_scope_files == 1
        assert (prepared.job.reviewer, prepared.job.model) == ("claude", "claude-opus-5-5")
    finally:
        prepared.cleanup()
    monkeypatch.setattr(live_model_policy, "HUGE_PR_FILES", 0)
    prepared = await _prepare(bridge, history)
    try:
        assert prepared.choice.reason == "huge_pr"
        assert (prepared.job.reviewer, prepared.job.model, prepared.job.effort) == (
            "codex",
            "gpt-6.1-sol",
            "medium",
        )
    finally:
        prepared.cleanup()


@pytest.fixture
def big_history(tmp_path: Path) -> dict[str, str | Path]:
    """base -> a (three source files, a lockfile, a rename) -> b (one file changed again)."""
    work = tmp_path / "big"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "t@example.com")
    _git(work, "config", "user.name", "t")
    (work / "old_name.py").write_text("y = 2\n" * 20)
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "base")
    base = _git(work, "rev-parse", "HEAD")
    for name in ("one.py", "two.py", "three.py"):
        (work / name).write_text(f"{name.split('.')[0]} = 1\n")
    (work / "uv.lock").write_text("lock\n")
    _git(work, "mv", "old_name.py", "new_name.py")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "a")
    a = _git(work, "rev-parse", "HEAD")
    (work / "one.py").write_text("one = 2\n")
    _git(work, "commit", "-q", "-am", "b")
    b = _git(work, "rev-parse", "HEAD")
    return {"work": work, "base": base, "a": a, "b": b}


def test_pr_in_scope_files_counts_the_whole_pr_with_the_packers_exclusions(big_history) -> None:
    work, base = Path(big_history["work"]), str(big_history["base"])
    # one, two, three and the rename; the lockfile is excluded.
    assert rb.pr_in_scope_files(work, base, str(big_history["b"])) == 4
    assert rb.pr_in_scope_files(work, str(big_history["a"]), str(big_history["b"])) == 1
    assert rb.pr_in_scope_files(work, base, "0" * 40) is None


@pytest.mark.asyncio
async def test_a_follow_up_round_of_a_huge_pr_stays_on_sol(
    tmp_path, big_history, monkeypatch
) -> None:
    # The follow-up packs a..b (one file), under the threshold; the PR has four in-scope files.
    # Deciding on the narrowed pack would switch Sol to Opus mid-session.
    real_fetch = rb.fetch_mirror

    def local_fetch(repo, token, dest, refs, *, url=None, optional_refs=()):
        return real_fetch(
            repo, token, dest, refs, url=str(big_history["work"]), optional_refs=optional_refs
        )

    async def token(installation_id, repo):
        return "unused"

    monkeypatch.setattr(rb, "fetch_mirror", local_fetch)
    monkeypatch.setattr(live_model_policy, "HUGE_PR_FILES", 3)
    bridge = rb.RunnerBridge(token_provider=token, scratch_root=tmp_path / "scratch")
    a = str(big_history["a"])
    prepared = await _prepare(bridge, big_history, since_sha=a, extra_refs=[a], mode="incremental")
    try:
        assert prepared.pack_base == a
        manifest = json.loads((prepared.job.pack_dir / rb.PACK_MANIFEST).read_text())
        assert [f["path"] for f in manifest["files"]] == ["one.py"]
        assert prepared.choice.in_scope_files == 4
        assert (prepared.choice.reason, prepared.job.reviewer, prepared.job.model) == (
            "huge_pr",
            "codex",
            "gpt-6.1-sol",
        )
    finally:
        prepared.cleanup()


def test_in_scope_files_skip_excluded_files(tmp_path: Path) -> None:
    files = [
        {"path": "a.py", "scope": "review"},
        {"path": "uv.lock", "scope": "excluded"},
        {"path": "dist/x.min.js", "scope": "excluded"},
        {"path": "b.py"},
        "not-a-file",
    ]
    (tmp_path / rb.PACK_MANIFEST).write_text(json.dumps({"files": files}))
    assert rb.read_pack_in_scope_files(tmp_path) == 2
    (tmp_path / rb.PACK_MANIFEST).write_text(json.dumps({"files": "nope"}))
    assert rb.read_pack_in_scope_files(tmp_path) is None
    (tmp_path / rb.PACK_MANIFEST).write_text("{")
    assert rb.read_pack_in_scope_files(tmp_path) is None
    assert rb.read_pack_in_scope_files(tmp_path / "missing") is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("since", "expected"),
    [("a", "a"), ("side", "base"), ("missing", "base")],
)
async def test_follow_up_packs_the_smaller_diff_only_from_an_ancestor(
    bridge, history, since, expected
) -> None:
    sha = "0" * 40 if since == "missing" else str(history[since])
    prepared = await _prepare(bridge, history, since_sha=sha, extra_refs=[sha])
    try:
        assert _arg(bridge.packer_calls[0]["argv"], "--base") == history[expected]
        assert prepared.pack_base == history[expected]
        assert prepared.job.base_sha == history["base"]  # the review document keeps the PR base
    finally:
        prepared.cleanup()


@pytest.mark.asyncio
async def test_pr_base_ref_uses_the_pull_request_token_and_reports_failures() -> None:
    minted: list[str] = []

    async def mirror_token(installation_id, repo):
        raise AssertionError("the contents:read mirror token must not read pull requests")

    async def pr_token(installation_id, repo):
        minted.append(repo)
        return "pr-token"

    async def fetch(repo, number, tok):
        assert tok == "pr-token"
        return rb.BaseRefLookup("staging", 200)

    bridge = rb.RunnerBridge(
        token_provider=mirror_token, base_ref_token_provider=pr_token, base_ref_fetch=fetch
    )
    assert (await bridge.pr_base_ref(1, "o/r", 2)).ref == "staging" and minted == ["o/r"]

    async def broken(installation_id, repo):
        raise RuntimeError("no app key")

    failed = await rb.RunnerBridge(base_ref_token_provider=broken).pr_base_ref(1, "o/r", 2)
    assert (failed.ref, failed.status, failed.error) == (None, None, "RuntimeError")


@pytest.mark.asyncio
@respx.mock
async def test_fetch_base_ref_reads_the_pull_request_and_keeps_the_status() -> None:
    route = respx.get("https://api.github.com/repos/o/r/pulls/7").mock(
        return_value=httpx.Response(
            200,
            json={"base": {"ref": "staging", "sha": "x"}, "updated_at": "2026-11-15T10:30:00Z"},
        )
    )
    found = await rb.fetch_base_ref("o/r", 7, "tok")
    assert (found.ref, found.status) == ("staging", 200)
    assert found.updated_at is not None and found.updated_at.isoformat().startswith(
        "2026-11-15T10:30"
    )
    assert route.calls[0].request.headers["Authorization"] == "Bearer tok"
    respx.get("https://api.github.com/repos/o/r/pulls/9").mock(
        return_value=httpx.Response(200, json={"base": {}})
    )
    assert await rb.fetch_base_ref("o/r", 9, "tok") == rb.BaseRefLookup(None, 200, "no_base_ref")
    respx.get("https://api.github.com/repos/o/r/pulls/8").mock(return_value=httpx.Response(403))
    assert await rb.fetch_base_ref("o/r", 8, "tok") == rb.BaseRefLookup(None, 403, "non_200")


def test_the_lookup_token_asks_only_for_pull_request_read() -> None:
    assert dict(rb.PR_READ_PERMISSIONS) == {"pull_requests": "read", "metadata": "read"}
    assert dict(rb.CONTENTS_READ_PERMISSIONS) == {"contents": "read", "metadata": "read"}


# ----------------------------------------------------------------- remote waits


class Queue:
    """A launcher queue whose request moves through ``timeline`` (seconds -> status)."""

    def __init__(self, timeline: list[tuple[float, str]], existing: dict | None = None) -> None:
        self.timeline = timeline
        self.existing = existing
        self.created: list[dict] = []
        self.cancelled: list[str] = []
        self.t0 = time.monotonic()

    async def find_for_job(self, job_id, kind):
        return self.existing

    async def create(self, **kw):
        self.created.append(kw)
        return {"id": "new"}

    async def get(self, rid):
        elapsed = time.monotonic() - self.t0
        status = "pending"
        for at, st in self.timeline:
            if elapsed >= at:
                status = st
        return {"status": status, "result": {"ok": True} if status == "succeeded" else None}

    async def request_cancel(self, rid):
        self.cancelled.append(rid)


def _remote(queue, **kw) -> rb.RemoteRunnerBridge:
    return rb.RemoteRunnerBridge(
        launcher_repo=queue,
        poll_s=0.005,
        codec=(lambda obj: {"encoded": True}, lambda result, work: ("decoded", result)),
        **kw,
    )


JOB = str(uuid.uuid4())
LABELS = {"repo": "o.r", "pr": "1", "job": JOB}


def _obj(time_s: float) -> SimpleNamespace:
    return SimpleNamespace(budgets=SimpleNamespace(time_s=time_s))


@pytest.mark.asyncio
async def test_a_retried_job_reattaches_to_its_running_request() -> None:
    queue = Queue([(0.02, "succeeded")], existing={"id": "old", "status": "claimed"})
    out = await _remote(queue)._remote("review", _obj(60), repo="o/r", pr_number=1, labels=LABELS)
    assert out == ("decoded", {"ok": True}) and queue.created == []


@pytest.mark.asyncio
async def test_the_queue_wait_has_its_own_deadline() -> None:
    queue = Queue([])
    bridge = _remote(queue, queue_grace_s=0.03, run_grace_s=10)
    with pytest.raises(rb.LauncherRequestError, match="launcher_queue_timeout"):
        await bridge._remote("review", _obj(3600), repo="o/r", pr_number=1, labels=LABELS)
    assert queue.cancelled == ["new"] and queue.created[0]["job_id"] == JOB


@pytest.mark.asyncio
async def test_a_long_queue_does_not_eat_the_run_budget() -> None:
    # Claimed after 0.06 s, longer than the 0.04 s queue grace would allow from creation if the
    # run's own deadline also started then; the run then takes 0.06 s of a 0.1 s budget.
    queue = Queue([(0.03, "claimed"), (0.09, "succeeded")])
    bridge = _remote(queue, queue_grace_s=0.04, run_grace_s=0.0)
    out = await bridge._remote("review", _obj(0.1), repo="o/r", pr_number=1, labels=LABELS)
    assert out[0] == "decoded" and queue.cancelled == []


@pytest.mark.asyncio
async def test_the_run_deadline_counts_from_the_claim() -> None:
    queue = Queue([(0.0, "claimed")])
    bridge = _remote(queue, queue_grace_s=10, run_grace_s=0.02)
    with pytest.raises(rb.LauncherRequestError, match="^launcher_timeout$"):
        await bridge._remote("review", _obj(0.01), repo="o/r", pr_number=1, labels=LABELS)
    assert queue.cancelled == ["new"]


@pytest.mark.asyncio
async def test_a_cancelled_wait_cancels_the_request() -> None:
    queue = Queue([(0.0, "claimed")])
    task = asyncio.create_task(
        _remote(queue)._remote("review", _obj(60), repo="o/r", pr_number=1, labels=LABELS)
    )
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert queue.cancelled == ["new"]


@pytest.mark.asyncio
async def test_severity_version_env_kill_switch_pins_packer(bridge, history, monkeypatch) -> None:
    monkeypatch.setenv("NEURA_REVIEW_SEVERITY_VERSION", "v1")
    prepared = await _prepare(bridge, history)
    try:
        (call,) = bridge.packer_calls
        argv = call["argv"]
        pins = [argv[i + 1] for i, tok in enumerate(argv) if tok == "--pin"]
        assert "severity=v1" in pins
        manifest = json.loads((prepared.job.pack_dir / "context-pack.manifest.json").read_text())
        assert manifest["prompt_versions"]["severity"] == "v1"
        assert prepared.job.prompt_versions == manifest["prompt_versions"]
    finally:
        prepared.cleanup()


@pytest.mark.asyncio
async def test_prepare_review_forwards_pack_prompt_versions(bridge, history) -> None:
    prepared = await _prepare(bridge, history)
    try:
        manifest = json.loads((prepared.job.pack_dir / "context-pack.manifest.json").read_text())
        assert prepared.job.prompt_versions == manifest["prompt_versions"]
        assert prepared.job.prompt_versions.get("severity")
    finally:
        prepared.cleanup()


@pytest.mark.parametrize("reviewer", ["claude", "codex"])
@pytest.mark.parametrize(("count", "expected"), [(20, 1200), (80, 1200), (400, 2400)])
def test_shard_time_budget(tmp_path, reviewer, count, expected):
    files = [{"path": f"src/m{i}/x.py", "additions": 60, "scope": "review"} for i in range(count)]
    (tmp_path / rb.PACK_MANIFEST).write_text(json.dumps({"files": files}))
    assert rb.shard_time_budget(tmp_path, reviewer, 1200) == expected
