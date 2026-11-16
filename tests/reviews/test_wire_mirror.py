"""The launcher request's mirror: a shallow copy for listed repositories (neura-review A5).

Real git repositories in tmp, no network. The full mirror has more than 201 first-parent commits
before the merge base (so the default 200-commit window applies) and a large blob early in its
history, the shape of neura-frontend's build cache.
"""

from __future__ import annotations

import dataclasses
import os
import random
import subprocess
import uuid
from pathlib import Path

import pytest
import structlog
import structlog.testing

from neura.reviews import runner_bridge as rb
from neura.reviews import wire_mirror as wm

job_mod = pytest.importorskip("neura_review.runner.job")
pytest.importorskip("neura_review.runner.mirror_trim")

REPO = "abhirupghosh/neura-frontend"
CAPS = ["shallow-mirror"]
BIG = 300_000


def _git(cwd: Path, *args: str, stdin: str | None = None) -> str:
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_AUTHOR_DATE": "2026-06-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2026-06-01T00:00:00Z",
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(cwd),
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    out = subprocess.run(
        ["git", *args], cwd=cwd, input=stdin, check=True, capture_output=True, text=True, env=env
    )
    return out.stdout.strip()


@dataclasses.dataclass(frozen=True)
class History:
    full: Path
    base: str
    head: str
    previous_head: str
    old: str  # 240 first-parent commits before the merge base: outside the window
    window_oldest: str  # 200 first-parent commits before the merge base: inside


@pytest.fixture(scope="module")
def history(tmp_path_factory: pytest.TempPathFactory) -> History:
    root = tmp_path_factory.mktemp("hist")
    full = root / "mirror.git"
    _git(root, "init", "-q", "--bare", str(full))
    blob = _git(full, "hash-object", "-w", "--stdin", stdin=random.Random(0).randbytes(BIG).hex())
    small = _git(full, "hash-object", "-w", "--stdin", stdin="x = 1\n")
    big_tree = _git(full, "mktree", stdin=f"100644 blob {blob}\tcache.bin\n")
    tree = _git(full, "mktree", stdin=f"100644 blob {small}\tapp.py\n")
    parent: str | None = None
    chain: list[str] = []
    for i in range(260):
        args = ["commit-tree", big_tree if i == 5 else tree, "-m", f"c{i}"]
        if parent:
            args += ["-p", parent]
        parent = _git(full, *args)
        chain.append(parent)
    mb = chain[-1]
    pr1 = _git(full, "commit-tree", tree, "-p", mb, "-m", "pr 1")
    pr2 = _git(full, "commit-tree", tree, "-p", pr1, "-m", "pr 2")
    base = _git(full, "commit-tree", tree, "-p", mb, "-m", "staging moves on")
    return History(full, base, pr2, pr1, chain[-1 - 240], chain[-1 - 200])


def _job(h: History, tmp_path: Path, mirror: Path | None = None):
    pack = tmp_path / "pack"
    pack.mkdir(exist_ok=True)
    (pack / "context-pack.md").write_text("pack\n")
    return job_mod.ReviewJob.from_mapping(
        {
            "repo": REPO,
            "pr_number": 1,
            "base_sha": h.base,
            "head_sha": h.head,
            "pack_dir": str(pack),
            "reviewer": "codex",
            "model": "gpt-6.1-sol",
            "effort": "medium",
            "mirror": str(mirror or h.full),
            "prompt_versions": {"generalist": "v1"},
            "budgets": {"time_s": 60, "tokens": 1000},
        }
    )


@pytest.fixture
def full_copy(history: History, tmp_path: Path) -> History:
    """A per-test copy of the full mirror in a job workdir (the trimmed copy lands beside it)."""
    work = tmp_path / "job-workdir"
    work.mkdir()
    dest = work / "mirror.git"
    subprocess.run(["cp", "-a", str(history.full), str(dest)], check=True)
    return dataclasses.replace(history, full=dest)


def _has(repo: Path, sha: str) -> bool:
    r = subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{sha}^{{commit}}"], check=False)
    return r.returncode == 0


def _refs(repo: Path) -> str:
    return _git(repo, "for-each-ref")


def test_trim_repos_default_env_and_case() -> None:
    assert wm.trim_repos({}) == {"abhirupghosh/neura-frontend"}
    assert wm.trim_repos({wm.TRIM_REPOS_ENV: ""}) == frozenset()
    assert wm.trim_repos({wm.TRIM_REPOS_ENV: " A/b ,c/D,"}) == {"a/b", "c/d"}
    assert wm.trim_enabled("abhirupghosh/NEURA-frontend", {})
    assert not wm.trim_enabled("abhirupghosh/platform", {})


def test_a_listed_review_ships_a_shallow_copy(full_copy: History, tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)
    job = _job(full_copy, tmp_path)
    out, copy = wm.trimmed_object("review", job, REPO, launcher_caps=CAPS)
    assert copy == full_copy.full.parent / wm.WIRE_MIRROR_DIR and out.mirror == copy
    assert job.mirror == full_copy.full, "the caller's job keeps the full mirror"
    assert (copy / "shallow").is_file()
    assert _has(copy, full_copy.window_oldest) and not _has(copy, full_copy.old)
    assert all(_has(copy, s) for s in (full_copy.base, full_copy.head))
    assert out.head_sha == job.head_sha and out.pack_dir == job.pack_dir
    assert _refs(full_copy.full) == ""


def test_an_unlisted_repo_ships_the_full_mirror(full_copy: History, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(wm.TRIM_REPOS_ENV, "abhirupghosh/platform")
    job = _job(full_copy, tmp_path)
    out, copy = wm.trimmed_object("review", job, REPO, launcher_caps=CAPS)
    assert out is job and copy is None
    assert not (full_copy.full.parent / wm.WIRE_MIRROR_DIR).exists()


def test_a_reply_turn_gets_the_copy_in_its_job(full_copy: History, tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)

    @dataclasses.dataclass(frozen=True)
    class Turn:
        job: object
        event: str

    turn = Turn(_job(full_copy, tmp_path), "reply")
    out, copy = wm.trimmed_object("reply", turn, REPO, launcher_caps=CAPS)
    assert copy is not None and out.job.mirror == copy and out.event == "reply"
    assert turn.job.mirror == full_copy.full


def test_a_recheck_keeps_the_previous_head(full_copy: History, tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)

    @dataclasses.dataclass(frozen=True)
    class Recheck:
        mirror: Path
        base_sha: str
        head_sha: str
        previous_head_sha: str | None

    req = Recheck(full_copy.full, full_copy.base, full_copy.head, full_copy.previous_head)
    out, copy = wm.trimmed_object("recheck", req, REPO, launcher_caps=CAPS)
    assert copy is not None and out.mirror == copy and _has(copy, full_copy.previous_head)


def test_a_previous_head_behind_the_window_ships_the_full_mirror(
    full_copy: History, tmp_path, monkeypatch
) -> None:
    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)

    @dataclasses.dataclass(frozen=True)
    class Recheck:
        mirror: Path
        base_sha: str
        head_sha: str
        previous_head_sha: str | None

    req = Recheck(full_copy.full, full_copy.base, full_copy.head, full_copy.old)
    out, copy = wm.trimmed_object("recheck", req, REPO, launcher_caps=CAPS)
    assert out is req and copy is None


def test_a_trim_failure_ships_the_full_mirror(full_copy: History, tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)
    job = dataclasses.replace(_job(full_copy, tmp_path), head_sha="e" * 40)
    out, copy = wm.trimmed_object("review", job, REPO, launcher_caps=CAPS)
    assert out is job and copy is None
    assert not (full_copy.full.parent / wm.WIRE_MIRROR_DIR).exists()


def test_a_young_repo_ships_the_full_mirror(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)
    full = tmp_path / "w" / "mirror.git"
    full.parent.mkdir()
    _git(tmp_path, "init", "-q", "--bare", str(full))
    tree = _git(full, "mktree", stdin="")
    base = _git(full, "commit-tree", tree, "-m", "root")
    head = _git(full, "commit-tree", tree, "-p", base, "-m", "pr")
    h = History(full, base, head, head, base, base)
    job = _job(h, tmp_path)
    out, copy = wm.trimmed_object("review", job, REPO, launcher_caps=CAPS)
    assert out is job and copy is None


def test_encode_for_wire_encodes_the_copy_then_removes_it(
    full_copy: History, tmp_path, monkeypatch
) -> None:
    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)
    seen: list[Path] = []

    def encode(obj):
        seen.append(Path(obj.mirror))
        assert (Path(obj.mirror) / "shallow").is_file()
        return {"ok": True}

    assert wm.encode_for_wire(
        encode, "review", _job(full_copy, tmp_path), REPO, launcher_caps=CAPS
    ) == ({"ok": True}, True)
    assert seen == [full_copy.full.parent / wm.WIRE_MIRROR_DIR]
    assert not seen[0].exists() and full_copy.full.exists()


def test_the_wire_payload_fits_and_round_trips(full_copy: History, tmp_path, monkeypatch) -> None:
    wire = pytest.importorskip("neura_review.launcher.wire")
    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)
    job = _job(full_copy, tmp_path)
    full_payload = wire.encode(job)
    payload, shallow = wm.encode_for_wire(wire.encode, "review", job, REPO, launcher_caps=CAPS)
    assert shallow

    def size(p: dict) -> int:
        return sum(len(v) for v in p["files"].values())

    assert size(payload) < size(full_payload) - BIG
    back = wire.decode(payload, tmp_path / "launcher")
    assert (Path(back.mirror) / "shallow").is_file() and _has(Path(back.mirror), job.head_sha)


@pytest.mark.asyncio
async def test_the_remote_bridge_queues_the_trimmed_mirror(
    full_copy: History, tmp_path, monkeypatch
) -> None:
    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)
    seen: list[Path] = []

    def encode(obj):
        seen.append(Path(obj.mirror))
        return {"encoded": True}

    class Queue:
        created: list[dict] = []

        async def find_for_job(self, job_id, kind):
            return None

        async def latest_launcher_caps(self):
            return ["shallow-mirror"]

        async def create(self, **kw):
            self.created.append(kw)
            return {"id": "new", "status": "pending"}

    bridge = rb.RemoteRunnerBridge(launcher_repo=Queue(), codec=(encode, lambda r, w: r))
    job = _job(full_copy, tmp_path)
    labels = {"repo": REPO, "pr": "1", "job": str(uuid.uuid4())}
    row = await bridge._attach_or_create(
        "review", job, repo=REPO, pr_number=1, labels=labels, job_uuid=labels["job"]
    )
    assert row["id"] == "new" and Queue.created[0]["payload"] == {"encoded": True}
    assert Queue.created[0]["labels"]["requires"] == "shallow-mirror"
    assert seen == [full_copy.full.parent / wm.WIRE_MIRROR_DIR]
    assert job.mirror == full_copy.full


def test_a_failing_encode_still_removes_the_copy(full_copy: History, tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)

    def encode(obj):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        wm.encode_for_wire(encode, "review", _job(full_copy, tmp_path), REPO, launcher_caps=CAPS)
    assert not (full_copy.full.parent / wm.WIRE_MIRROR_DIR).exists()


def test_a_trim_that_fails_midway_leaves_no_copy(full_copy: History, tmp_path, monkeypatch) -> None:
    import neura_review.runner.mirror_trim as mt

    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)

    def half_trim(full, dest, **kw):
        Path(dest).mkdir()
        (Path(dest) / "partial").write_text("x")
        raise mt.MirrorTrimError("git fetch failed")

    monkeypatch.setattr(mt, "trim_mirror", half_trim)
    job = _job(full_copy, tmp_path)
    out, copy = wm.trimmed_object("review", job, REPO, launcher_caps=CAPS)
    assert out is job and copy is None
    assert not (full_copy.full.parent / wm.WIRE_MIRROR_DIR).exists()


@pytest.mark.asyncio
async def test_the_remote_bridge_queues_the_full_mirror_for_an_unlisted_repo(
    full_copy: History, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv(wm.TRIM_REPOS_ENV, "")
    seen: list[object] = []

    class Queue:
        async def find_for_job(self, job_id, kind):
            return None

        async def create(self, **kw):
            return {"id": "new", "status": "pending"}

    bridge = rb.RemoteRunnerBridge(
        launcher_repo=Queue(), codec=(lambda obj: seen.append(obj) or {}, lambda r, w: r)
    )
    job = _job(full_copy, tmp_path)
    await bridge._attach_or_create("review", job, repo=REPO, pr_number=1, labels={}, job_uuid=None)
    assert seen == [job]


def test_without_the_capability_the_full_mirror_ships(
    full_copy: History, tmp_path, monkeypatch
) -> None:
    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)
    job = _job(full_copy, tmp_path)
    for caps in (None, [], ["something-else"]):
        with structlog.testing.capture_logs() as logs:
            out, copy = wm.trimmed_object("review", job, REPO, launcher_caps=caps)
        assert out is job and copy is None
        assert not (full_copy.full.parent / wm.WIRE_MIRROR_DIR).exists()
        [entry] = [e for e in logs if e["event"] == "reviews.wire_mirror"]
        assert entry["reason"] == "launcher_lacks_shallow_mirror" and entry["trimmed"] is False


@pytest.mark.parametrize(
    "exc",
    [
        subprocess.TimeoutExpired(["git"], 900),
        subprocess.CalledProcessError(128, ["git"]),
        OSError(28, "No space left on device"),
        ValueError("dest overlaps"),
        RuntimeError("anything"),
    ],
)
def test_any_trim_exception_ships_the_full_mirror(
    full_copy: History, tmp_path, monkeypatch, exc: BaseException
) -> None:
    import neura_review.runner.mirror_trim as mt

    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)

    def boom(full, dest, **kw):
        Path(dest).mkdir()
        raise exc

    monkeypatch.setattr(mt, "trim_mirror", boom)
    job = _job(full_copy, tmp_path)
    with structlog.testing.capture_logs() as logs:
        payload, shallow = wm.encode_for_wire(
            lambda o: o.mirror, "review", job, REPO, launcher_caps=CAPS
        )
    assert (payload, shallow) == (job.mirror, False)
    assert not (full_copy.full.parent / wm.WIRE_MIRROR_DIR).exists()
    assert [e["error"] for e in logs if e["event"] == "reviews.wire_mirror_trim_failed"] == [
        type(exc).__name__
    ]


@pytest.mark.parametrize(
    "size, reason, loud",
    [
        (10, "fits", False),
        (wm.NEAR_CAP_BYTES, "fits", True),
        (200 * 1024 * 1024, "over_budget", True),
        (10, "error: MirrorTrimError: git fetch failed", True),
    ],
)
def test_large_or_failed_trims_log_a_warning(
    full_copy: History, tmp_path, monkeypatch, size: int, reason: str, loud: bool
) -> None:
    import neura_review.runner.mirror_trim as mt

    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)
    trimmed = not reason.startswith("error")

    def fake(full, dest, **kw):
        if trimmed:
            Path(dest).mkdir()
        return mt.TrimResult(
            Path(dest) if trimmed else Path(full),
            trimmed,
            200 if trimmed else None,
            reason,
            size,
            size * 3,
            7,
            "m" * 40,
        )

    monkeypatch.setattr(mt, "trim_mirror", fake)
    with structlog.testing.capture_logs() as logs:
        wm.trimmed_object("review", _job(full_copy, tmp_path), REPO, launcher_caps=CAPS)
    [entry] = [e for e in logs if e["event"] == "reviews.wire_mirror"]
    assert entry["log_level"] == ("warning" if loud else "info")
    assert entry["bytes"] == size and entry["reason"] == reason
    assert entry["near_wire_cap"] is (size >= wm.NEAR_CAP_BYTES)


@pytest.mark.asyncio
@pytest.mark.parametrize("reader", ["none", "missing", "raises", "old-launcher"])
async def test_the_bridge_ships_the_full_mirror_unless_the_launcher_advertised(
    full_copy: History, tmp_path, monkeypatch, reader: str
) -> None:
    monkeypatch.delenv(wm.TRIM_REPOS_ENV, raising=False)
    seen: list[object] = []
    created: list[dict] = []

    class Queue:
        async def find_for_job(self, job_id, kind):
            return None

        async def create(self, **kw):
            created.append(kw)
            return {"id": "new"}

    if reader != "missing":

        async def latest_launcher_caps(self):
            if reader == "raises":
                raise RuntimeError("db down")
            return None if reader == "none" else []

        Queue.latest_launcher_caps = latest_launcher_caps

    bridge = rb.RemoteRunnerBridge(
        launcher_repo=Queue(), codec=(lambda obj: seen.append(obj) or {}, lambda r, w: r)
    )
    job = _job(full_copy, tmp_path)
    await bridge._attach_or_create("review", job, repo=REPO, pr_number=1, labels={}, job_uuid=None)
    assert seen == [job] and "requires" not in created[0]["labels"]
