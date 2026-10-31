"""A review keeps its CLI session and the first reply resumes it, across the launcher wire.

Neura's own code on every hop: ``RunnerBridge.prepare_review`` (real mirror, real packer),
``RemoteRunnerBridge`` (real ``neura_review.launcher.wire``, real
``review_launcher_requests`` queue), the launcher's ``handle`` on neura-review's fake
session-keeping CLI, ``SessionStore`` on Postgres, and ``conversation._build_turn``.

Needs: ``REVIEW_TEST_DATABASE_URL`` at Alembic head, a neura-review with the launcher
(``live/e2e``) installed editable from a checkout (its ``skill/`` tree is not in
the wheel), and ``NEURA_REVIEW_TESTS`` pointing at neura-review's ``tests/``
directory (its fake CLI and fixed-root runner are test code, not package code).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlparse

import pytest
import pytest_asyncio

pytest.importorskip("neura_review.launcher.service")

from neura.db.connection import DatabasePool  # noqa: E402
from neura.db.repositories.review_launcher_repo import ReviewLauncherRepository  # noqa: E402
from neura.db.repositories.review_sessions_repo import ReviewSessionsRepository  # noqa: E402
from neura.reviews import conversation  # noqa: E402
from neura.reviews import runner_bridge as rb  # noqa: E402
from neura.reviews.session_store import SessionStore  # noqa: E402

_DSN = os.environ.get("REVIEW_TEST_DATABASE_URL") or None
_SR_TESTS = Path(os.environ.get("NEURA_REVIEW_TESTS") or "/nonexistent")

pytestmark = [
    pytest.mark.skipif(_DSN is None, reason="needs REVIEW_TEST_DATABASE_URL at Alembic head"),
    pytest.mark.skipif(
        not (_SR_TESTS / "agent" / "fake_agent_cli.py").is_file(),
        reason="needs NEURA_REVIEW_TESTS (neura-review tests/ with the fake CLI)",
    ),
    pytest.mark.asyncio,
]

TOKEN = "sk-ant-oat01-" + "T" * 40  # fake; the fake CLI checks the staged value equals this
FP = "0123456789abcdef"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest_asyncio.fixture
async def db() -> AsyncIterator[DatabasePool]:
    parsed = urlparse((_DSN or "").replace("postgresql+asyncpg://", "postgresql://"))
    pool = DatabasePool(
        host=parsed.hostname or "localhost",
        port=parsed.port or 5432,
        user=unquote(parsed.username or "postgres"),
        password=unquote(parsed.password or ""),
        db=(parsed.path or "/postgres").lstrip("/"),
        minsize=1,
        maxsize=4,
    )
    await pool.connect()
    try:
        yield pool
    finally:
        await pool.disconnect()


@pytest.fixture
def source_repo(tmp_path: Path) -> tuple[Path, str, str]:
    work = tmp_path / "src"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "t@example.com")
    _git(work, "config", "user.name", "t")
    (work / "app.py").write_text("def f(b):\n    return b\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "base")
    base = _git(work, "rev-parse", "HEAD")
    (work / "app.py").write_text("def f(b):\n    return b.value\n")
    _git(work, "commit", "-q", "-am", "head")
    return work, base, _git(work, "rev-parse", "HEAD")


@pytest.fixture
def fixed_root_runner(tmp_path: Path):
    """neura-review's fake session-keeping CLI on a fixed-root local executor."""
    sys.path.insert(0, str(_SR_TESTS))
    try:
        from agent.conftest import FixedRootRunner  # type: ignore[import-not-found]
        from runner.conftest import pipeline_config  # type: ignore[import-not-found]
    finally:
        sys.path.remove(str(_SR_TESTS))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    src = (_SR_TESTS / "agent" / "fake_agent_cli.py").read_text()
    src = src.replace("@RUNNER_TESTS@", str(_SR_TESTS / "runner"))
    for name in ("claude", "codex"):
        p = bin_dir / name
        p.write_text(f"#!{sys.executable}\n" + src)
        p.chmod(0o755)
    (bin_dir / "expected-secret").write_text(TOKEN)
    env = tmp_path / "creds" / "review-claude.env"
    env.parent.mkdir()
    env.write_text(f"export CLAUDE_CODE_OAUTH_TOKEN={TOKEN}\n")
    env.chmod(0o600)
    skill = _SR_TESTS.parent / "skill" / "neura-review"
    runner = FixedRootRunner(
        pipeline_config(env, None, skill_dir=skill), bin_dir, tmp_path / "sandbox-root"
    )
    return runner, bin_dir


async def _serve_one(repo: ReviewLauncherRepository, launcher, kinds: list[str]) -> None:
    """The host launcher's loop, in process: claim, handle (decode/run/encode), complete."""
    for _ in range(600):
        row = await repo.claim("test-launcher")
        if row is None:
            await asyncio.sleep(0.05)
            continue
        kinds.append(row["kind"])
        request = {
            "request_id": f"{row['id']}.{row['claim_token']}",
            "kind": row["kind"],
            "payload": row["payload"],
            "labels": row["labels"],
        }
        body = await asyncio.to_thread(launcher.handle, request)
        await repo.complete(
            str(row["id"]),
            str(row["claim_token"]),
            status=body["status"],
            result=body["result"],
            error=body["error"],
        )
        return
    raise AssertionError("no launcher request arrived")


async def test_review_session_is_resumed_by_the_first_reply(
    tmp_path, db, source_repo, fixed_root_runner, monkeypatch
) -> None:
    from neura_review.launcher.service import Launcher, LauncherConfig

    work, base, head = source_repo
    real_fetch = rb.fetch_mirror

    def local_fetch(repo, token, dest, refs, *, url=None):
        return real_fetch(repo, token, dest, refs, url=str(work))

    monkeypatch.setattr(rb, "fetch_mirror", local_fetch)
    # The skill tree ships with a neura-review checkout (start.sh installs it editable).
    monkeypatch.setenv(
        "NEURA_REVIEW_SKILL_DIR", str(_SR_TESTS.parent / "skill" / "neura-review")
    )
    runner, bin_dir = fixed_root_runner
    launcher = Launcher(
        transport=SimpleNamespace(heartbeat=lambda rid: False),
        config=LauncherConfig(launcher_id="t", heartbeat_s=3600, work_root=tmp_path),
        runner_factory=lambda labels, cfg: runner,
    )
    queue = ReviewLauncherRepository(db)

    async def token(installation_id, repo):
        return "unused"

    bridge = rb.RemoteRunnerBridge(
        token_provider=token,
        scratch_root=tmp_path / "scratch",
        reviewer_override="claude",
        launcher_repo=queue,
        poll_s=0.05,
    )
    repo_name = f"acme/chain-{uuid.uuid4().hex[:8]}"
    store = SessionStore(ReviewSessionsRepository(db), root=tmp_path / "sessions")
    kinds: list[str] = []

    # --- the review (turn 0) ---------------------------------------------------------
    prepared = await bridge.prepare_review(
        job_id=str(uuid.uuid4()),
        repo=repo_name,
        pr_number=5,
        base_sha=base,
        head_sha=head,
        installation_id=1,
    )
    review_sid = prepared.job.session.id
    try:
        result, _ = await asyncio.gather(
            bridge.run_review(prepared, labels={"repo": "r", "pr": "5"}),
            _serve_one(queue, launcher, kinds),
        )
    finally:
        prepared.cleanup()
    assert result.status in ("completed", "degraded"), result.notes
    assert result.session and result.session["cli_session_id"] == review_sid
    # what the review handler records (handlers.review)
    await store.start(
        repo=repo_name,
        pr_number=5,
        reviewer="claude",
        cli_session_id=result.session["cli_session_id"],
        head_sha=head,
        archive=result.session["archive"],
    )

    # --- the first reply -------------------------------------------------------------
    session = await store.active(repo_name, 5)
    assert session is not None and session["cli_session_id"] == review_sid
    archive = await store.load(session)
    prepared2 = await bridge.prepare_review(
        job_id=str(uuid.uuid4()),
        repo=repo_name,
        pr_number=5,
        base_sha=base,
        head_sha=head,
        installation_id=1,
        mode="incremental",
    )
    # not a uuid: no review_jobs row backs this test job, so no launcher FK is set
    job_row = {"id": "chain-reply-job", "repo": repo_name, "pr_number": 5, "head_sha": head}
    inbox = {
        "id": str(uuid.uuid4()),
        "kind": "thread_reply",
        "actor_login": "dev",
        "actor_association": "MEMBER",
        "actor_is_pr_author": True,
        "body": "why is this a problem if b is never null?",
        "github_thread_id": "PRRT_1",
    }
    ctx = SimpleNamespace(job=job_row, inbox=inbox, run=None, extras={})
    findings = [
        {
            "fingerprint": FP,
            "severity": "P1",
            "title": "b may be None",
            "status": "open",
            "path": "app.py",
            "start_line": 2,
            "body": "b.value is read without a None check",
        }
    ]
    try:
        turn, resuming = conversation._build_turn(
            ctx, prepared2, session, archive, False, findings, FP, None, max_turns=20
        )
        assert resuming and turn.job.session.resume and turn.job.session.id == review_sid
        reply, _ = await asyncio.gather(bridge.run_turn(turn), _serve_one(queue, launcher, kinds))
    finally:
        prepared2.cleanup()

    assert kinds == ["review", "reply"]
    assert reply.status == "completed", reply.log
    assert reply.resumed and reply.cli_session_id == review_sid
    calls = [
        json.loads(line)
        for line in (bin_dir / "calls.jsonl").read_text().splitlines()
        if line.strip()
    ]
    argv = calls[-1].get("argv") or []
    assert "--resume" in argv and argv[argv.index("--resume") + 1] == review_sid
