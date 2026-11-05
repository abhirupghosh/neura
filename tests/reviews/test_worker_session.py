"""The review starts the CLI session replies continue (F5, LIVE-CONTRACT 5.1)."""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from neura.reviews import runner_bridge as rb


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return out.stdout.strip()


@pytest.fixture
def local_mirror(tmp_path: Path) -> tuple[Path, str, str]:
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
    _git(work, "commit", "-q", "-am", "head")
    head = _git(work, "rev-parse", "HEAD")
    return work, base, head


@pytest.mark.asyncio
async def test_prepared_review_job_persists_a_new_session(tmp_path, local_mirror, monkeypatch):
    pytest.importorskip("neura_review.runner.session")
    work, base, head = local_mirror

    real = rb.fetch_mirror

    def local_fetch(repo, token, dest, refs, *, url=None):
        return real(repo, token, dest, refs, url=str(work))

    monkeypatch.setattr(rb, "fetch_mirror", local_fetch)

    async def token(installation_id, repo):
        return "unused"

    bridge = rb.RunnerBridge(
        token_provider=token, scratch_root=tmp_path / "scratch", reviewer_override="claude"
    )
    prepared = await bridge.prepare_review(
        job_id=str(uuid.uuid4()),
        repo="acme/widget",
        pr_number=3,
        base_sha=base,
        head_sha=head,
        installation_id=1,
    )
    try:
        job = prepared.job
        assert job.persist_session and job.session.id and not job.session.resume
        assert str(uuid.UUID(job.session.id)) == job.session.id and job.turn == 0
    finally:
        prepared.cleanup()


@pytest.mark.asyncio
async def test_incremental_review_does_not_replace_the_session(tmp_path, local_mirror, monkeypatch):
    """Live e2e 2026-11-01: the incremental review after a push rolled the replies' session over."""
    pytest.importorskip("neura_review.runner.session")
    work, base, head = local_mirror
    real = rb.fetch_mirror
    monkeypatch.setattr(
        rb,
        "fetch_mirror",
        lambda repo, token, dest, refs, *, url=None: real(repo, token, dest, refs, url=str(work)),
    )

    async def token(installation_id, repo):
        return "unused"

    bridge = rb.RunnerBridge(
        token_provider=token, scratch_root=tmp_path / "s", reviewer_override="claude"
    )
    prepared = await bridge.prepare_review(
        job_id=str(uuid.uuid4()),
        repo="acme/widget",
        pr_number=3,
        base_sha=base,
        head_sha=head,
        installation_id=1,
        mode="incremental",
    )
    try:
        assert prepared.job.persist_session and not prepared.job.session.resume
    finally:
        prepared.cleanup()


def test_with_session_attaches_the_archive_to_the_run_result() -> None:
    result = SimpleNamespace(status="completed", session=None)
    archive = SimpleNamespace(
        reviewer="claude",
        cli_session_id="6f1c2d3e-4b5a-4c6d-8e7f-0123456789ab",
        data=b"tar",
        sha256="ab",
        turn=0,
        format="tar.gz",
    )
    out = rb.with_session(SimpleNamespace(result=result, archive=archive, error=None))
    assert out is result
    assert out.session["cli_session_id"] == archive.cli_session_id
    assert out.session["archive"] == b"tar"
    plain = SimpleNamespace(status="completed", session=None)
    assert rb.with_session(plain) is plain and plain.session is None


@pytest.mark.asyncio
async def test_recheck_spec_gets_a_mirror_and_becomes_a_request(
    tmp_path, local_mirror, monkeypatch
):
    """Live e2e 2026-11-01: recheck handed the spec dict straight to the runner and failed."""
    pytest.importorskip("neura_review.recheck.job")
    work, base, head = local_mirror
    real = rb.fetch_mirror
    monkeypatch.setattr(
        rb,
        "fetch_mirror",
        lambda repo, token, dest, refs, *, url=None: real(repo, token, dest, refs, url=str(work)),
    )
    seen = {}

    class Runner:
        def run_recheck(self, req):
            seen["req"] = req
            seen["mirror_ok"] = (req.mirror / "HEAD").is_file()
            return "verdicts"

    async def token(installation_id, repo):
        seen["installation"] = installation_id
        return "unused"

    bridge = rb.RunnerBridge(
        token_provider=token,
        scratch_root=tmp_path / "s",
        runner_factory=lambda labels: seen.setdefault("labels", labels) and Runner(),
    )
    spec = {
        "repo": "acme/widget",
        "pr_number": 3,
        "base_sha": base,
        "head_sha": head,
        "previous_head_sha": base,
        "findings": [
            {"fingerprint": "0123456789abcdef", "severity": "P1", "title": "t", "path": "app.py"}
        ],
        "reviewer": "claude",
        "model": "claude-sonnet-5-5",
        "effort": "medium",
        "job_id": "job-1",
        "run_id": "recheck-job-1",
    }
    assert await bridge.run_recheck(spec, installation_id=7) == "verdicts"
    req = seen["req"]
    assert type(req).__name__ == "RecheckRequest" and req.head_sha == head
    assert seen["mirror_ok"] and seen["installation"] == 7
    assert not req.mirror.exists()  # the clone is removed after the run
    with pytest.raises(ValueError):
        await bridge.run_recheck(spec)


@pytest.mark.asyncio
async def test_incremental_preparation_carries_archive_and_preserves_model(
    tmp_path, local_mirror, monkeypatch
):
    pytest.importorskip("neura_review.runner.session")
    work, base, head = local_mirror
    real = rb.fetch_mirror
    monkeypatch.setattr(
        rb,
        "fetch_mirror",
        lambda repo, token, dest, refs, **kw: real(repo, token, dest, refs, url=str(work)),
    )

    async def token(*args):
        return "unused"

    bridge = rb.RunnerBridge(
        token_provider=token, scratch_root=tmp_path / "s", reviewer_override="claude"
    )
    sid = "6f1c2d3e-4b5a-4c6d-8e7f-0123456789ab"
    prepared = await bridge.prepare_review(
        job_id=str(uuid.uuid4()),
        repo="acme/widget",
        pr_number=3,
        base_sha=base,
        head_sha=head,
        installation_id=1,
        mode="incremental",
        resume_session={
            "reviewer": "claude",
            "model": "original-model",
            "cli_session_id": sid,
            "turn": 4,
            "archive_sha256": "a" * 64,
        },
        resume_archive=b"archive",
    )
    try:
        assert prepared.job.resume_session_id == sid and prepared.job.turn == 5
        assert prepared.job.model == "original-model"
        assert prepared.job.resume_archive.read_bytes() == b"archive"
        assert prepared.job.resume_archive.stat().st_mode & 0o777 == 0o600
    finally:
        prepared.cleanup()
