"""Queue dispatcher, session store, reaper and runner-bridge helpers."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from neura.db.models.review import ReviewRepoSettings
from neura.reviews.dispatch import (
    NoopReviewDispatcher,
    QueueReviewDispatcher,
    ReviewDispatchRequest,
    build_review_dispatcher,
    review_dedupe_key,
)
from neura.reviews.intake import InstallationResolver
from neura.reviews.reaper import SandboxReaper
from neura.reviews.runner_bridge import RunnerBridge, sandbox_labels, usage_dict
from neura.reviews.session_store import SessionArchiveError, SessionStore
from tests.reviews.fakes import FakeJobsRepo, FakeSessionsRepo

REPO = "abhirupghosh/platform"
NOW = datetime(2026, 10, 31, 12, tzinfo=UTC)


def _req(trigger="synchronize", head="a" * 40, **kw) -> ReviewDispatchRequest:
    return ReviewDispatchRequest(
        run_id="run-1",
        tenant_id="platform",
        repo=REPO,
        pr_number=7,
        head_sha=head,
        base_sha="b" * 40,
        trigger=trigger,
        mode="incremental",
        **kw,
    )


@pytest.mark.parametrize(
    "size",
    [{}, {"changed_lines": 10**12, "changed_files": 10**6}],
    ids=["ordinary", "large"],
)
@pytest.mark.asyncio
async def test_queue_dispatcher_debounces_pushes_only(size: dict[str, int]) -> None:
    jobs = FakeJobsRepo()
    jobs.settings[REPO] = ReviewRepoSettings(repo=REPO, debounce_seconds=600)
    d = QueueReviewDispatcher(jobs, now=lambda: NOW)
    out = await d.dispatch(_req(**size))
    assert (out.dispatched, out.reason) == (True, "queued_for_worker")
    assert jobs.jobs[0]["not_before"] == NOW + timedelta(seconds=600)
    await d.dispatch(_req("opened", head="c" * 40, **size))
    assert jobs.jobs[1]["not_before"] == NOW
    assert jobs.jobs[0]["status"] == "superseded"  # newer head supersedes
    assert (await d.dispatch(_req("opened", head="c" * 40, **size))).reason == "job_deduplicated"


@pytest.mark.parametrize(
    ("changed_lines", "changed_files"),
    [(3001, 1), (1, 151), (3001, 151), (10**12, 10**6), (None, None)],
    ids=["former-line-limit", "former-file-limit", "both", "very-large", "unknown"],
)
@pytest.mark.asyncio
async def test_queue_dispatcher_admits_prs_without_size_limits(
    changed_lines: int | None, changed_files: int | None
) -> None:
    jobs = FakeJobsRepo()
    jobs.runs["run-1"] = {"status": "queued"}
    out = await QueueReviewDispatcher(jobs, now=lambda: NOW).dispatch(
        _req("opened", changed_lines=changed_lines, changed_files=changed_files)
    )
    assert (out.dispatched, out.reason) == (True, "queued_for_worker")
    [job] = jobs.jobs
    assert (job["kind"], job["status"], job["run_id"]) == ("review", "pending", "run-1")
    assert job["not_before"] == NOW
    assert jobs.runs["run-1"] == {"status": "queued"}


@pytest.mark.asyncio
async def test_queue_dispatcher_ignores_legacy_size_settings() -> None:
    jobs = FakeJobsRepo()
    jobs.settings[REPO] = ReviewRepoSettings(repo=REPO, max_changed_lines=1, max_changed_files=1)
    jobs.runs["run-1"] = {"status": "queued"}
    out = await QueueReviewDispatcher(jobs, now=lambda: NOW).dispatch(
        _req("opened", changed_lines=2, changed_files=2)
    )
    assert (out.dispatched, out.reason) == (True, "queued_for_worker")
    assert jobs.jobs[0]["status"] == "pending"
    assert jobs.runs["run-1"] == {"status": "queued"}


def test_dispatcher_factory() -> None:
    assert isinstance(build_review_dispatcher("noop"), NoopReviewDispatcher)
    assert isinstance(
        build_review_dispatcher("queue", jobs_repo=FakeJobsRepo()), QueueReviewDispatcher
    )
    with pytest.raises(ValueError):
        build_review_dispatcher("queue")
    assert review_dedupe_key("A/B", 1, "h", command=True) == "review:a/b#1@h:command"


@pytest.mark.asyncio
async def test_installation_resolver_caches_successes_only() -> None:
    calls = []

    async def fetch(repo):
        calls.append(repo)
        return None if len(calls) == 1 else 42

    r = InstallationResolver(fetch, clock=lambda: 0.0)
    assert await r.resolve("A/B") is None
    assert await r.resolve("a/b") == 42
    assert await r.resolve("a/b") == 42 and calls == ["a/b", "a/b"]


@pytest.mark.asyncio
async def test_session_store_roundtrip_and_broken(tmp_path: Path) -> None:
    repo = FakeSessionsRepo()
    store = SessionStore(repo, root=tmp_path)
    sid = "11111111-1111-4111-8111-111111111111"
    row = await store.start(
        repo=REPO,
        pr_number=1,
        reviewer="claude",
        cli_session_id=sid,
        head_sha="a" * 40,
        archive=b"turn0",
    )
    assert row["archive_path"] == str(tmp_path / sid / "0.tar.zst")
    assert row["archive_sha256"] == hashlib.sha256(b"turn0").hexdigest()
    assert (Path(row["archive_path"]).stat().st_mode & 0o777) == 0o600
    assert await store.load(row) == b"turn0"
    assert await store.append_turn(row, head_sha="c" * 40, archive=b"turn1", context_tokens=170_000)
    assert row["turn"] == 1 and SessionStore.needs_rollover(row, max_context=160_000)
    Path(row["archive_path"]).write_bytes(b"tampered")
    assert await store.load(row) is None and row["status"] == "broken"


def test_session_store_refuses_unsafe_paths(tmp_path: Path) -> None:
    store = SessionStore(FakeSessionsRepo(), root=tmp_path)
    with pytest.raises(SessionArchiveError):
        store.write_archive("../etc", 0, b"x")
    with pytest.raises(SessionArchiveError):
        store.read_archive("/etc/passwd", "0" * 64)


def test_reaper_deletes_only_old_labelled_sandboxes() -> None:
    now = datetime(2026, 10, 31, 12, tzinfo=UTC)
    boxes = [
        SimpleNamespace(
            id="old",
            labels={"neura-review": "1"},
            created_at=(now - timedelta(minutes=50)).isoformat(),
        ),
        SimpleNamespace(
            id="young",
            labels={"neura-review": "1"},
            created_at=(now - timedelta(minutes=5)).isoformat(),
        ),
        SimpleNamespace(
            id="app",
            labels={"app": "neura-review"},
            created_at=(now - timedelta(days=1)).isoformat(),
        ),
    ]

    class Client:
        deleted: list[str] = []

        def list(self, query):
            return iter(boxes)

        def delete(self, sandbox, timeout=60, wait=False):
            self.deleted.append(sandbox.id)

    client = Client()
    reaper = SandboxReaper(client_factory=lambda: client, now=lambda: now)
    assert reaper.reap_sync() == ["old"] and client.deleted == ["old"]


def test_labels_and_usage() -> None:
    assert sandbox_labels("abhirupghosh/X", 3, "j") == {
        "neura-review": "1",
        "repo": "abhirupghosh.x",
        "pr": "3",
        "job": "j",
    }
    u = usage_dict(
        SimpleNamespace(
            input_tokens=10,
            cache_write_tokens=5,
            output_tokens=2,
            cache_read_tokens=99,
            turns=4,
            cost_usd=0.1,
        )
    )
    assert (u["tokens_in"], u["tokens_out"], u["turns"]) == (15, 2, 4)
    assert usage_dict(None) == {}


@pytest.mark.asyncio
async def test_bridge_turn_raises_until_wp_c(monkeypatch) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "neura_review.agent", None)
    bridge = RunnerBridge()
    with pytest.raises(NotImplementedError):
        await bridge.run_turn(object())


@pytest.mark.asyncio
async def test_bridge_run_review_uses_the_labelled_runner() -> None:
    seen = {}

    class Runner:
        def run(self, job):
            return ("ran", job)

    def factory(labels):
        seen.update(labels)
        return Runner()

    bridge = RunnerBridge(runner_factory=factory)
    assert await bridge.run_review("job", labels={"job": "j"}) == ("ran", "job")
    assert seen == {"job": "j"}


def test_fetch_mirror_leaves_no_token_behind(tmp_path: Path) -> None:
    import subprocess

    from neura.reviews.runner_bridge import fetch_mirror

    src = tmp_path / "src"
    src.mkdir()
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@x",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@x",
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
    }
    subprocess.run(["git", "init", "-q", str(src)], check=True, env=env)
    (src / "a.txt").write_text("x")
    subprocess.run(["git", "-C", str(src), "add", "."], check=True, env=env)
    subprocess.run(["git", "-C", str(src), "commit", "-qm", "c"], check=True, env=env)
    sha = subprocess.run(
        ["git", "-C", str(src), "rev-parse", "HEAD"],
        check=True,
        env=env,
        capture_output=True,
        text=True,
    ).stdout.strip()
    work = tmp_path / "work"
    work.mkdir()
    mirror = fetch_mirror("o/r", "ghs_SECRETVALUE", work, [sha], url=f"file://{src}")
    subprocess.run(["git", "-C", str(mirror), "cat-file", "-e", sha], check=True)
    leftovers = [p for p in work.rglob("*") if p.is_file() and b"ghs_SECRETVALUE" in p.read_bytes()]
    assert leftovers == [] and not (work / "askpass.sh").exists()
