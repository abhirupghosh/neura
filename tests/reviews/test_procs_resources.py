"""Process headroom of the review worker (2026-11-20 outage): procs, resources, worker drain."""

from __future__ import annotations

import asyncio
import errno
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from neura.reviews import procs, resources
from neura.reviews.handlers import NullPoster
from neura.reviews.worker import EXIT_RESTART, ReviewWorker
from tests.reviews.fakes import FakeJobsRepo
from tests.reviews.test_worker import _ReviewRepo, _Runner, _setup

FORK_STDERR = b"error: cannot fork() for remote-https: Resource temporarily unavailable\n"


# ------------------------------------------------------------------ procs


def test_run_returns_output() -> None:
    out = procs.run([sys.executable, "-c", "print('hi')"], timeout=10)
    assert out.returncode == 0 and out.stdout.strip() == b"hi"


def test_failure_names_the_redacted_stderr_and_is_a_called_process_error() -> None:
    leak = "fatal: https://x-access-token:ghs_abcdefghijkl@github.com/a ghp_1234567890ab"
    script = f"import sys; sys.stderr.write({leak!r}); sys.exit(255)"
    with pytest.raises(subprocess.CalledProcessError) as caught:
        procs.run([sys.executable, "-c", script], timeout=10)
    text = str(caught.value)
    assert "exited 255" in text and "fatal:" in text
    assert "ghs_abcdefghijkl" not in text and "ghp_1234567890ab" not in text


def test_check_false_returns_the_failure() -> None:
    out = procs.run([sys.executable, "-c", "import sys; sys.exit(3)"], timeout=10, check=False)
    assert out.returncode == 3


def test_timeout_kills_the_whole_process_group(tmp_path: Path) -> None:
    pidfile = tmp_path / "grandchild.pid"
    # The child starts a grandchild that would outlive it, then hangs.
    script = (
        "import subprocess, sys, time;"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
        f"open({str(pidfile)!r}, 'w').write(str(p.pid));"
        "time.sleep(60)"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        procs.run([sys.executable, "-c", script], timeout=2)
    grandchild = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(grandchild, 0)
        except ProcessLookupError:
            return
        # A killed process that is not our child lingers as a zombie until init reaps it.
        try:
            stat = Path(f"/proc/{grandchild}/stat").read_text()
        except (FileNotFoundError, ProcessLookupError):
            return  # reaped between the kill probe and the read
        state = stat.rsplit(")", 1)[1].split()[0]
        if state == "Z":
            return
        time.sleep(0.05)
    pytest.fail("grandchild outlived the timeout")


def test_redact_covers_tokens_and_url_credentials() -> None:
    text = procs.redact("Bearer abc.def token=xyz https://u:p@h/r github_pat_ABCDEFGHIJ12")
    assert "abc.def" not in text and "xyz" not in text and "u:p@" not in text
    assert "github_pat_ABCDEFGHIJ12" not in text


# -------------------------------------------------------------- resources


def _proc_tree(root: Path, states: list[str], threads: int) -> Path:
    for i, state in enumerate(states, start=1):
        (root / str(i)).mkdir(parents=True)
        (root / str(i) / "stat").write_text(f"{i} (git remote) {state} 1 1 1")
    (root / "self").mkdir()
    (root / "self" / "status").write_text(f"Name:\tpython\nThreads:\t{threads}\n")
    (root / "sys").mkdir()
    return root


def test_snapshot_counts_processes_zombies_threads_and_the_cgroup(tmp_path: Path) -> None:
    proc = _proc_tree(tmp_path / "proc", ["S", "Z", "Z", "R"], threads=12)
    cur, mx = tmp_path / "pids.current", tmp_path / "pids.max"
    cur.write_text("40\n")
    mx.write_text("50\n")
    snap = resources.snapshot(proc, ((cur, mx),))
    assert (snap.processes, snap.zombies, snap.threads) == (4, 2, 12)
    assert (snap.pids_current, snap.pids_max) == (40, 50)
    assert snap.pressure() == "process_limit"


def test_unlimited_cgroup_and_few_zombies_mean_no_pressure(tmp_path: Path) -> None:
    proc = _proc_tree(tmp_path / "proc", ["S", "S"], threads=5)
    cur, mx = tmp_path / "pids.current", tmp_path / "pids.max"
    cur.write_text("3\n")
    mx.write_text("max\n")
    snap = resources.snapshot(proc, ((cur, mx),))
    assert snap.pids_max is None
    snap = resources.Snapshot(snap.processes, snap.zombies, snap.threads, 3, None, None)
    assert snap.pressure() is None


def test_many_zombies_are_pressure() -> None:
    snap = resources.Snapshot(300, resources.ZOMBIE_LIMIT, 10, None, None, None)
    assert snap.pressure() == "zombies"


def test_nproc_limit_counts_threads() -> None:
    assert resources.Snapshot(10, 0, 90, None, None, 100).pressure() == "process_limit"
    assert resources.Snapshot(10, 0, 20, None, None, 100).pressure() is None


@pytest.mark.parametrize(
    "exc",
    [
        procs.ProcessFailed(255, ["git", "fetch"], b"", FORK_STDERR),
        BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable"),
        RuntimeError("can't start new thread"),
        ValueError("pack failed: error: cannot fork() for git"),
    ],
)
def test_is_exhaustion_recognises_fork_failures(exc: BaseException) -> None:
    assert resources.is_exhaustion(exc)


def test_is_exhaustion_follows_the_cause_chain() -> None:
    try:
        try:
            raise BlockingIOError(errno.EAGAIN, "no slots")
        except OSError as inner:
            raise RuntimeError("prepare failed") from inner
    except RuntimeError as outer:
        assert resources.is_exhaustion(outer)


def test_ordinary_failures_are_not_exhaustion() -> None:
    assert not resources.is_exhaustion(RuntimeError("sandbox died"))
    # Memory errors are one job's problem (a huge repo), not the container's: no restart.
    assert not resources.is_exhaustion(OSError(errno.ENOMEM, "Cannot allocate memory"))
    assert not resources.is_exhaustion(
        procs.ProcessFailed(128, ["git", "fetch"], b"", b"fatal: Cannot allocate memory")
    )
    assert not resources.is_exhaustion(
        procs.ProcessFailed(128, ["git", "fetch"], b"", b"fatal: couldn't find remote ref")
    )


# ----------------------------------------------------------------- worker


@pytest.mark.asyncio
async def test_a_fork_failure_defers_the_job_keeps_the_run_and_drains() -> None:
    worker, jobs, _, _, _, _ = await _setup(
        fail=procs.ProcessFailed(255, ["git", "fetch"], b"", FORK_STDERR)
    )
    result = await worker.poll_once()
    assert (result.status, result.reason) == ("deferred", "worker_resources")
    job = jobs.jobs[0]
    assert job["status"] == "pending" and job["deferred_s"] > 0
    assert job["attempts"] == 1  # the attempt stays spent
    assert jobs.runs["run-1"]["status"] != "failed"
    assert worker.exit_code == EXIT_RESTART and worker._stop.is_set()


@pytest.mark.asyncio
async def test_a_job_that_keeps_failing_to_fork_ends_failed_at_max_attempts() -> None:
    worker, jobs, _, _, _, _ = await _setup(
        fail=procs.ProcessFailed(255, ["git", "fetch"], b"", FORK_STDERR)
    )
    jobs.jobs[0]["max_attempts"] = 2
    first = await worker.poll_once()
    assert first.status == "deferred"
    second = await worker.poll_once()
    assert (second.status, second.reason) == ("failed", "worker_resources")
    assert jobs.jobs[0]["attempts"] == 2
    assert jobs.runs["run-1"]["status"] == "failed"


@pytest.mark.asyncio
async def test_an_ordinary_crash_still_fails_and_does_not_drain() -> None:
    worker, jobs, _, _, _, _ = await _setup(fail=RuntimeError("sandbox died"))
    result = await worker.poll_once()
    assert (result.status, result.reason) == ("failed", "error")
    assert worker.exit_code == 0 and not worker._stop.is_set()


def _idle_worker(**kw) -> ReviewWorker:
    return ReviewWorker(
        jobs_repo=FakeJobsRepo(),
        review_repo=_ReviewRepo(),
        sessions=None,
        poster=NullPoster(),
        runner=_Runner(),
        idle_poll_s=0.01,
        concurrency=2,
        **kw,
    )


@pytest.mark.asyncio
async def test_pressure_drains_and_exits_for_a_restart() -> None:
    worker = _idle_worker(
        snapshot=lambda: resources.Snapshot(10, 0, 10, 95, 100, None), health_s=0.01
    )
    await asyncio.wait_for(worker.run_forever(), 2)
    assert worker.exit_code == EXIT_RESTART


@pytest.mark.asyncio
async def test_the_health_loop_drains_only_from_its_second_check() -> None:
    calls = []

    def pressured() -> resources.Snapshot:
        calls.append(worker.exit_code)
        return resources.Snapshot(10, 0, 10, 95, 100, None)

    worker = _idle_worker(snapshot=pressured, health_s=0.01)
    await asyncio.wait_for(worker.run_forever(), 2)
    assert len(calls) >= 2 and calls[0] == 0 and calls[1] == 0
    assert worker.exit_code == EXIT_RESTART


@pytest.mark.asyncio
async def test_pressure_at_the_first_check_only_logs() -> None:
    worker = _idle_worker(snapshot=lambda: resources.Snapshot(10, 0, 10, 95, 100, None))
    worker.check_resources(log_it=True, may_drain=False)
    assert worker.exit_code == 0 and not worker._stop.is_set()


@pytest.mark.asyncio
async def test_healthy_worker_keeps_running_until_stopped() -> None:
    worker = _idle_worker(
        snapshot=lambda: resources.Snapshot(10, 0, 10, 5, 100, None), health_s=0.01
    )
    task = asyncio.create_task(worker.run_forever())
    await asyncio.sleep(0.1)
    assert not task.done()
    worker.stop()
    await asyncio.wait_for(task, 1)
    assert worker.exit_code == 0


@pytest.mark.asyncio
async def test_a_drain_gives_up_on_a_stuck_job_after_drain_s() -> None:
    worker = _idle_worker(snapshot=lambda: resources.Snapshot(1, 0, 1, None, None, None))
    worker.drain_s = 0.1
    release = asyncio.Event()

    async def stuck_poll():
        await release.wait()
        return None

    worker.poll_once = stuck_poll  # type: ignore[method-assign]
    task = asyncio.create_task(worker.run_forever())
    await asyncio.sleep(0.05)
    worker.drain("test")
    await asyncio.wait_for(task, 2)
    assert worker.exit_code == EXIT_RESTART


@pytest.mark.asyncio
async def test_a_failing_snapshot_never_stops_the_worker() -> None:
    def boom() -> resources.Snapshot:
        raise OSError("no /proc")

    worker = _idle_worker(snapshot=boom, health_s=0.01)
    task = asyncio.create_task(worker.run_forever())
    await asyncio.sleep(0.05)
    assert not task.done()
    worker.stop()
    await asyncio.wait_for(task, 1)
