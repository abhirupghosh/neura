"""The ``reply`` handler (LIVE-CONTRACT 3.4, 4, 5; WP-C)."""

from __future__ import annotations

import subprocess
import sys
import types
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("neura_review.agent.turn")

from neura_review.agent.tools import Action  # noqa: E402
from neura_review.agent.turn import TurnResult  # noqa: E402
from neura_review.runner.job import ReviewJob  # noqa: E402
from neura_review.runner.session import SessionArchive  # noqa: E402

from neura.reviews import conversation  # noqa: E402

FP = "0123456789abcdef"
SID = "6f1c2d3e-4b5a-4c6d-8e7f-0123456789ab"


# -------------------------------------------------- stand-ins for WP-A / WP-B modules


@dataclass(frozen=True)
class JobResult:
    status: str
    reason: str | None = None
    usage: Any = None
    actions_applied: int = 0
    result: Any = None
    actions: Any = None


@dataclass(frozen=True)
class ThreadRef:
    repo: str
    pr_number: int
    github_thread_id: str | None
    in_reply_to_comment_id: int | None


@dataclass(frozen=True)
class ActorContext:
    login: Any
    association: Any
    is_bot: bool
    is_pr_author: bool
    owns_authoring_agent: bool = False
    inbox_id: Any = None
    command_verb: Any = None
    command_fingerprint: Any = None
    asked_for_fix: bool = False


@dataclass
class ApplyContext:
    repo: str
    pr_number: int
    head_sha: str
    job_id: str
    source: str
    actor: Any
    findings: Any
    current_thread: Any = None
    current_fingerprint: Any = None
    diff_lines: Any = field(default_factory=dict)
    set_status: Any = None
    record_event: Any = None
    enqueue_review: Any = None


@pytest.fixture(autouse=True)
def handlers_module(monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        import neura.reviews.handlers  # noqa: F401
    except ImportError:
        mod = types.ModuleType("neura.reviews.handlers")
        mod.JobResult = JobResult  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "neura.reviews.handlers", mod)


class Applier:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ApplyContext]] = []

    async def __call__(self, payload: Any, actx: ApplyContext, poster: Any) -> Any:
        self.calls.append((payload, actx))
        n = 0 if payload.get("actions") is None else len(payload["actions"])
        return types.SimpleNamespace(applied=n, rejected=n == 0)


def git(repo: Path, *args: str) -> str:
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@x",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@x",
        "HOME": str(repo),
        "PATH": "/usr/bin:/bin",
    }
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, env=env, check=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str, str, str]:
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    (r / "app.py").write_text("a = 1\n")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "base")
    base = git(r, "rev-parse", "HEAD")
    (r / "app.py").write_text("a = 1\nb = 2\n")
    git(r, "commit", "-qam", "head")
    old = git(r, "rev-parse", "HEAD")
    (r / "app.py").write_text("a = 1\nb = 3\n")
    git(r, "commit", "-qam", "push")
    head = git(r, "rev-parse", "HEAD")
    return r, base, old, head


class Runner:
    def __init__(self, repo: tuple[Path, str, str, str], result: TurnResult) -> None:
        self.r, self.base, self.old, self.head = repo
        self.result = result
        self.turns: list[Any] = []
        self.cleaned = False

    async def prepare_review(self, **kw: Any) -> Any:
        self.prepared_kw = kw
        job = ReviewJob(
            repo="acme/w",
            pr_number=7,
            base_sha=kw["base_sha"],
            head_sha=kw["head_sha"],
            pack_dir=Path("/p"),
            reviewer="claude",
            model="m",
            effort="medium",
            mirror=self.r,
        )
        outer = self

        class P:
            def __init__(self) -> None:
                self.job, self.reviewer = job, "claude"

            def cleanup(self) -> None:
                outer.cleaned = True

        return P()

    async def run_turn(self, turn: Any, *, labels: Any = None) -> TurnResult:
        self.turns.append(turn)
        return self.result


class Sessions:
    def __init__(self, row: dict | None, data: bytes | None) -> None:
        self.row, self.data = row, data
        self.appended: list[dict] = []
        self.started: list[dict] = []

    async def active(self, repo: str, pr: int) -> dict | None:
        return self.row

    async def load(self, row: dict) -> bytes | None:
        return self.data

    def needs_rollover(self, row: dict) -> bool:
        return (row.get("context_tokens") or 0) > 160_000

    async def append_turn(self, row: dict, **kw: Any) -> bool:
        self.appended.append(kw)
        return True

    async def start(self, **kw: Any) -> dict:
        self.started.append(kw)
        return {}


class Jobs:
    def __init__(self, n: int = 0, ensembles: int | None = None) -> None:
        self.n = n
        if ensembles is not None:  # a jobs repo with the staging rollout's history query
            self.ensemble_history = self._history
            self._ensembles = ensembles

    async def count_jobs_since(self, *a: Any, **kw: Any) -> int:
        return self.n

    async def _history(self, *a: Any, **kw: Any) -> dict[str, int]:
        return {"ensembles": self._ensembles, "reviewed": 1}


def inbox(**kw: Any) -> dict:
    base = {
        "id": "11111111-1111-1111-1111-111111111111",
        "kind": "thread_reply",
        "actor_login": "dev",
        "actor_association": "MEMBER",
        "actor_is_bot": False,
        "actor_is_pr_author": True,
        "body": "why is this a problem if X is never null?",
        "command": None,
        "finding_id": "f-1",
        "github_thread_id": "PRRT_1",
        "github_comment_id": 99,
        "in_reply_to_id": 98,
        "consumed_by": None,
    }
    base.update(kw)
    return base


def ctx_for(
    repo, *, inbox_row, session_row=None, data=b"tar", result=None, jobs=None, settings=None
):
    r, base, old, head = repo
    result = result or TurnResult(
        status="completed",
        reason=None,
        actions=[Action("reply", {"thread": "current", "body_md": "answer"})],
        notes="n",
    )
    runner = Runner(repo, result)
    applier = Applier()
    sessions = Sessions(session_row, data)
    ctx = types.SimpleNamespace(
        job={
            "id": "22222222-2222-2222-2222-222222222222",
            "repo": "acme/w",
            "pr_number": 7,
            "head_sha": head,
        },
        run={"id": "33333333-3333-3333-3333-333333333333", "base_sha": base, "model": "m"},
        findings=[
            {
                "id": "f-1",
                "fingerprint": FP,
                "severity": "P1",
                "title": "b may be None",
                "status": "open",
                "path": "app.py",
                "start_line": 2,
            }
        ],
        inbox=inbox_row,
        settings=settings or types.SimpleNamespace(conversation_enabled=True),
        installation_id=1,
        runner=runner,
        poster=object(),
        sessions=sessions,
        now=datetime.now(UTC),
        jobs_repo=jobs or Jobs(),
        review_repo=None,
        tenant_id="t",
        extras={
            "apply_actions": applier,
            "apply_module": types.SimpleNamespace(
                ActorContext=ActorContext, ApplyContext=ApplyContext
            ),
            "poster_module": types.SimpleNamespace(ThreadRef=ThreadRef),
        },
    )
    return ctx, runner, applier, sessions


def session_row(old: str, **kw: Any) -> dict:
    row = {
        "id": "s1",
        "reviewer": "claude",
        "cli_session_id": SID,
        "turn": 0,
        "head_sha": old,
        "archive_sha256": "ab" * 32,
        "context_tokens": 1000,
        "status": "active",
    }
    row.update(kw)
    return row


async def test_thread_reply_resumes_the_session_with_head_delta(repo) -> None:
    r, base, old, head = repo
    archive = SessionArchive(b"next", "cd" * 32, "claude", SID, 1, head)
    result = TurnResult(
        status="completed",
        reason=None,
        notes="n",
        archive=archive,
        cli_session_id=SID,
        resumed=True,
        actions=[Action("reply", {"thread": "current", "body_md": "a"})],
    )
    ctx, runner, applier, sessions = ctx_for(
        repo, inbox_row=inbox(), session_row=session_row(old), result=result
    )
    res = await conversation.handle(ctx)
    assert res.status == "succeeded" and res.actions_applied == 1
    turn = runner.turns[0]
    assert turn.job.resume_session_id == SID and turn.job.turn == 1
    assert turn.archive.cli_session_id == SID and turn.expected_sha256 == "ab" * 32
    assert turn.head_delta is not None and turn.head_delta.old_sha == old
    assert turn.event.finding_fingerprint == FP and turn.event.in_thread
    assert turn.rollover_brief and turn.labels["neura-review"] == "1"
    assert turn.job.budgets.time_s == 300
    assert sessions.appended[0]["archive"] == b"next" and not sessions.started
    payload, actx = applier.calls[0]
    assert payload["actions"][0]["tool"] == "reply"
    assert actx.source == "reply_agent" and actx.current_fingerprint == FP
    assert actx.current_thread == ThreadRef("acme/w", 7, "PRRT_1", 99)
    assert actx.actor.login == "dev" and actx.actor.inbox_id == inbox()["id"]
    assert 2 in actx.diff_lines["app.py"]
    assert runner.cleaned


async def test_broken_or_missing_archive_rolls_over(repo) -> None:
    r, base, old, head = repo
    archive = SessionArchive(
        b"fresh", "ef" * 32, "claude", "7f1c2d3e-4b5a-4c6d-8e7f-0123456789ab", 0, head
    )
    result = TurnResult(
        status="completed",
        reason=None,
        archive=archive,
        rolled_over=True,
        cli_session_id=archive.cli_session_id,
        actions=[Action("noop", {"reason": "thanks"})],
    )
    ctx, runner, _, sessions = ctx_for(
        repo, inbox_row=inbox(), session_row=session_row(old), data=None, result=result
    )
    await conversation.handle(ctx)
    turn = runner.turns[0]
    assert turn.archive is None and not turn.job.resume_session_id and turn.job.turn == 0
    assert sessions.started[0]["cli_session_id"] == archive.cli_session_id
    assert not sessions.appended


async def test_over_context_rolls_over(repo) -> None:
    _, _, old, _ = repo
    ctx, runner, _, _ = ctx_for(
        repo, inbox_row=inbox(), session_row=session_row(old, context_tokens=200_000)
    )
    await conversation.handle(ctx)
    assert runner.turns[0].archive is None


async def test_rejected_turn_goes_to_the_applier_for_the_apology(repo) -> None:
    _, _, old, _ = repo
    ctx, _, applier, _ = ctx_for(
        repo,
        inbox_row=inbox(),
        session_row=session_row(old),
        result=TurnResult(status="rejected", reason="invalid_actions"),
    )
    res = await conversation.handle(ctx)
    assert applier.calls[0][0]["actions"] is None
    assert res.status == "succeeded" and res.reason == "invalid_actions"


async def test_failed_turn_posts_nothing(repo) -> None:
    _, _, old, _ = repo
    ctx, _, applier, _ = ctx_for(
        repo,
        inbox_row=inbox(),
        session_row=session_row(old),
        result=TurnResult(status="failed", reason="budget"),
    )
    res = await conversation.handle(ctx)
    assert (res.status, res.reason) == ("failed", "budget") and not applier.calls


@pytest.mark.parametrize(
    "row,reason",
    [
        (inbox(actor_is_bot=True), "bot_actor"),
        (inbox(actor_login="neura[bot]", actor_is_bot=False), "bot_actor"),
        (inbox(body="x <!-- neura-review:reply {} -->"), "bot_actor"),
        (inbox(consumed_by="ignored"), "bot_actor"),
        (inbox(kind="push"), "unsupported_kind"),
    ],
)
async def test_never_answers_bots_or_ourselves(repo, row, reason) -> None:
    ctx, runner, applier, _ = ctx_for(repo, inbox_row=row)
    res = await conversation.handle(ctx)
    assert (res.status, res.reason) == ("skipped", reason) and not runner.turns
    assert not applier.calls


async def test_conversation_disabled(repo) -> None:
    ctx, runner, _, _ = ctx_for(
        repo, inbox_row=inbox(), settings=types.SimpleNamespace(conversation_enabled=False)
    )
    res = await conversation.handle(ctx)
    assert res.reason == "conversation_disabled" and not runner.turns


@pytest.mark.parametrize("verb", ["help", "review", "rest", "waive"])
async def test_static_commands_need_no_sandbox(repo, verb) -> None:
    row = inbox(
        kind="command",
        command={"type": "command", "verb": verb, "mode": None},
        github_thread_id=None,
        in_reply_to_id=None,
        finding_id=None,
    )
    ctx, runner, applier, _ = ctx_for(repo, inbox_row=row)
    res = await conversation.handle(ctx)
    assert res.status == "succeeded" and not runner.turns
    body = applier.calls[0][0]["actions"][0]["args"]["body_md"]
    assert body.startswith("**neura-review**")
    assert applier.calls[0][1].current_thread is None


async def test_explain_command_runs_the_agent_with_the_command(repo) -> None:
    _, _, old, _ = repo
    row = inbox(
        kind="command",
        command={"type": "command", "verb": "explain", "fingerprint": FP},
        body=f"@platform explain {FP}",
        github_thread_id=None,
        in_reply_to_id=None,
        finding_id=None,
    )
    ctx, runner, applier, _ = ctx_for(repo, inbox_row=row, session_row=session_row(old))
    await conversation.handle(ctx)
    turn = runner.turns[0]
    assert turn.event.kind == "command" and turn.event.command["verb"] == "explain"
    assert turn.event.finding_fingerprint == FP and not turn.event.in_thread
    actor = applier.calls[0][1].actor
    assert actor.command_verb == "explain" and actor.command_fingerprint == FP


async def test_explicit_explain_resolves_a_posted_target_thread(repo) -> None:
    _, _, old, _ = repo
    row = inbox(
        kind="command",
        command={"type": "command", "verb": "explain", "fingerprint": FP},
        body=f"@platform explain {FP}",
        github_thread_id=None,
        in_reply_to_id=None,
        finding_id=None,
    )
    ctx, runner, applier, _ = ctx_for(repo, inbox_row=row, session_row=session_row(old))
    ctx.findings[0].update(github_thread_id="PRRT_TARGET", github_comment_id=501)
    await conversation.handle(ctx)
    assert runner.turns[0].event.in_thread
    assert applier.calls[0][1].current_thread.github_thread_id == "PRRT_TARGET"
    assert applier.calls[0][1].current_thread.in_reply_to_comment_id == 501


async def test_explain_command_target_takes_priority_over_incoming_thread(repo) -> None:
    _, _, old, _ = repo
    row = inbox(
        kind="command",
        command={"type": "command", "verb": "explain", "fingerprint": FP},
        body=f"@platform explain {FP}",
        github_thread_id="PRRT_OTHER",
        in_reply_to_id=999,
    )
    ctx, _, applier, _ = ctx_for(repo, inbox_row=row, session_row=session_row(old))
    ctx.findings[0].update(github_thread_id="PRRT_TARGET", github_comment_id=501)
    await conversation.handle(ctx)
    assert applier.calls[0][1].current_thread.github_thread_id == "PRRT_TARGET"


async def test_human_dispute_persists_before_disabled_conversation_or_model(
    repo, monkeypatch
) -> None:
    ctx, runner, _, _ = ctx_for(
        repo,
        inbox_row=inbox(body="This is intentional, it is guarded upstream."),
        settings=types.SimpleNamespace(conversation_enabled=False),
    )
    ctx.inbox["finding_id"] = ctx.findings[0]["id"]
    store = object()
    ctx.extras["status_store"] = store
    consume = AsyncMock(
        return_value=types.SimpleNamespace(to_status="disputed", disputed_by_human=True)
    )
    monkeypatch.setitem(
        sys.modules,
        "neura.reviews.status_bridge",
        types.SimpleNamespace(consume_inbox_event=consume),
    )
    result = await conversation.handle(ctx)
    assert result.reason == "conversation_disabled" and not runner.turns
    consume.assert_awaited_once_with(ctx.inbox, ctx.findings[0], store, tenant_id=ctx.tenant_id)
    assert ctx.findings[0]["status"] == "disputed" and ctx.findings[0]["disputed_by_human"]


async def test_dispute_replay_refreshes_the_persisted_status_before_reply(
    repo, monkeypatch
) -> None:
    ctx, runner, _, _ = ctx_for(
        repo,
        inbox_row=inbox(body="This is intentional, it is guarded upstream."),
        settings=types.SimpleNamespace(conversation_enabled=False),
    )
    ctx.inbox["finding_id"] = ctx.findings[0]["id"]
    store = types.SimpleNamespace(
        get_finding=AsyncMock(
            return_value={
                "id": ctx.findings[0]["id"],
                "status": "defended",
                "disputed_by_human": True,
            }
        )
    )
    ctx.extras["status_store"] = store
    consume = AsyncMock(return_value=None)
    monkeypatch.setitem(
        sys.modules,
        "neura.reviews.status_bridge",
        types.SimpleNamespace(consume_inbox_event=consume),
    )
    await conversation.handle(ctx)
    assert not runner.turns
    consume.assert_awaited_once_with(ctx.inbox, ctx.findings[0], store, tenant_id=ctx.tenant_id)
    store.get_finding.assert_awaited_once_with(str(ctx.findings[0]["id"]), tenant_id=ctx.tenant_id)
    assert ctx.findings[0]["status"] == "defended" and ctx.findings[0]["disputed_by_human"]


async def test_fix_request_is_flagged_for_the_actor_rule(repo) -> None:
    _, _, old, _ = repo
    ctx, _, applier, _ = ctx_for(
        repo, inbox_row=inbox(body="can you propose the fix?"), session_row=session_row(old)
    )
    await conversation.handle(ctx)
    assert applier.calls[0][1].actor.asked_for_fix is True


async def test_reply_cap(repo) -> None:
    ctx, runner, applier, _ = ctx_for(repo, inbox_row=inbox(), jobs=Jobs(40))
    res = await conversation.handle(ctx)
    assert (res.status, res.reason) == ("failed", "budget") and not runner.turns
    assert applier.calls[0][0]["actions"][0]["args"]["thread"] == "pr"
    ctx, _, applier, _ = ctx_for(repo, inbox_row=inbox(), jobs=Jobs(41))
    await conversation.handle(ctx)
    assert not applier.calls, "the cap notice is posted once"


async def test_reply_cap_covers_static_commands(repo) -> None:
    row = inbox(
        kind="command",
        command={"type": "command", "verb": "help", "mode": None},
        github_thread_id=None,
        in_reply_to_id=None,
        finding_id=None,
    )
    ctx, runner, applier, _ = ctx_for(repo, inbox_row=row, jobs=Jobs(41))
    res = await conversation.handle(ctx)
    assert (res.status, res.reason) == ("failed", "budget") and not runner.turns
    assert not applier.calls, "no help text past the cap"


async def test_mention_without_session_starts_one(repo) -> None:
    row = inbox(
        kind="mention",
        body="@platform is this safe?",
        github_thread_id=None,
        in_reply_to_id=None,
        finding_id=None,
    )
    ctx, runner, _, _ = ctx_for(repo, inbox_row=row, session_row=None)
    await conversation.handle(ctx)
    turn = runner.turns[0]
    assert turn.archive is None and turn.head_delta is None and turn.event.kind == "mention"


@pytest.mark.parametrize(("ensembles", "pinned"), [(1, True), (0, False)])
async def test_replies_on_an_ensemble_pr_keep_the_codex_reviewer(
    repo, ensembles, pinned, monkeypatch
) -> None:
    pytest.importorskip("neura_review.packer.review_policy")
    monkeypatch.delenv("REVIEW_STAGING_ENSEMBLE", raising=False)
    r, base, old, head = repo
    archive = SessionArchive(b"next", "cd" * 32, "claude", SID, 1, head)
    result = TurnResult(
        status="completed",
        reason=None,
        notes="n",
        archive=archive,
        cli_session_id=SID,
        resumed=True,
        actions=[Action("reply", {"thread": "current", "body_md": "a"})],
    )
    ctx, runner, _, _ = ctx_for(
        repo,
        inbox_row=inbox(),
        session_row=session_row(old),
        result=result,
        jobs=Jobs(ensembles=ensembles),
    )
    await conversation.handle(ctx)
    pin = runner.prepared_kw.get("reviewer_pin")
    if pinned:
        assert (pin.agent, pin.model, pin.effort) == ("codex", "gpt-6.1-sol", "high")
    else:
        assert pin is None


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        ({}, "Queued a review of `cccccccccccc`."),
        ({"review_command": "queued", "review_mode": "full"}, "Queued a full review of `ccc"),
        ({"review_command": "already_queued"}, "already queued or running"),
        ({"review_command": "upgraded_full"}, "will run as a full review instead"),
        ({"review_command": "incremental_in_progress"}, "did not start a full one"),
        ({"review_command": "budget_pr_day"}, "limit of 6 reviews a day"),
        ({"review_command": "budget_repo_hour"}, "limit of 20 agent sandboxes an hour"),
        ({"review_command": "stale_head"}, "a newer head of this PR is already recorded"),
        ({"review_command": "not_allowed"}, "did not queue one"),
        ({"review_command": "no_head"}, "no review was queued"),
        ({"review_command": "pr_unreadable"}, "Could not read this PR from GitHub"),
    ],
)
def test_review_reply_says_what_the_router_did(note, expected, monkeypatch) -> None:
    monkeypatch.delenv("REVIEW_PER_PR_DAY_REVIEWS", raising=False)
    monkeypatch.delenv("REVIEW_PER_REPO_HOUR_SANDBOXES", raising=False)
    body = conversation.static_reply("review", {"mode": None}, "c" * 40, note)
    assert expected in body
    if note.get("review_command") not in (None, "queued"):
        assert "Queued" not in body


def test_review_reply_names_the_mode_that_runs_not_the_one_asked() -> None:
    # An orphaned incremental row was taken over by `@platform review full`.
    note = {"review_command": "queued", "review_mode": "incremental"}
    body = conversation.static_reply("review", {"mode": "full"}, "c" * 40, note)
    assert body.endswith("Queued an incremental review of `cccccccccccc`.")


async def test_review_command_reply_reads_the_router_outcome(repo) -> None:
    row = inbox(
        kind="command",
        command={"type": "command", "verb": "review", "mode": "full"},
        github_thread_id=None,
        in_reply_to_id=None,
        finding_id=None,
        payload={"review_command": "budget_pr_day"},
    )
    ctx, runner, applier, _ = ctx_for(repo, inbox_row=row)
    res = await conversation.handle(ctx)
    assert res.status == "succeeded" and not runner.turns
    body = applier.calls[0][0]["actions"][0]["args"]["body_md"]
    assert "Did not queue a review" in body and "Queued" not in body
