"""Ordinary replies keep model policy, CLI provider, and persisted session consistent."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("neura_review.agent.turn")

from neura_review.agent.tools import Action  # noqa: E402
from neura_review.agent.turn import TurnResult  # noqa: E402
from neura_review.runner.job import ReviewJob  # noqa: E402
from neura_review.runner.session import SessionArchive  # noqa: E402

from neura.reviews import conversation  # noqa: E402
from neura.reviews.live_model_policy import choose_live_review  # noqa: E402
from neura.reviews.runner_bridge import PreparedReview  # noqa: E402
from tests.reviews import test_conversation as conversation_helpers  # noqa: E402
from tests.reviews.test_conversation import (  # noqa: E402
    FP,
    SID,
    ctx_for,
    inbox,
    session_row,
)

repo = conversation_helpers.repo


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("old_reviewer", "opus_authored", "expected_reviewer", "expected_model", "resuming"),
    [
        ("claude", True, "codex", "gpt-6.1-sol", False),
        ("codex", False, "claude", "claude-opus-5-5", False),
        ("claude", False, "claude", "claude-opus-5-5", True),
        ("codex", True, "codex", "gpt-6.1-sol", True),
    ],
)
async def test_reply_without_run_rolls_provider_or_resumes_matching_policy_session(
    repo, tmp_path, old_reviewer, opus_authored, expected_reviewer, expected_model, resuming
) -> None:
    mirror, base, old_head, head = repo
    message = "Change\n\nAgent: claude/opus-5.5" if opus_authored else "Human change"
    choice = choose_live_review([("a" * 40, message)])
    ctx, runner, applier, sessions = ctx_for(
        repo,
        inbox_row=inbox(),
        session_row=session_row(old_head, reviewer=old_reviewer),
    )
    # Ordinary inbox replies have no originating run on the queued reply context.
    ctx.run = None
    ctx.extras["base_sha"] = base
    ctx.extras["recent_events"] = [
        {"kind": "thread_reply", "actor": "dev", "body": "Author explains the upstream guard"}
    ]
    ctx.findings[0].update(status="disputed", body="Persisted finding explanation")
    prepared_root = tmp_path / "reply-inputs"
    prepared_root.mkdir()

    async def prepare(**kwargs):
        job = ReviewJob(
            repo=kwargs["repo"],
            pr_number=kwargs["pr_number"],
            base_sha=kwargs["base_sha"],
            head_sha=kwargs["head_sha"],
            pack_dir=prepared_root,
            reviewer=choice.reviewer,
            model=choice.model,
            effort=choice.effort,
            mirror=mirror,
        )
        return PreparedReview(
            job=job, workdir=prepared_root, reviewer=choice.reviewer, choice=choice
        )

    async def run_turn(turn, *, labels=None):
        runner.turns.append(turn)
        archive = SessionArchive(
            b"reply archive",
            "cd" * 32,
            turn.job.reviewer,
            turn.job.session.id,
            turn.job.turn,
            head,
        )
        return TurnResult(
            status="completed",
            reason=None,
            notes="Reply carries the chosen model and session",
            actions=[Action("reply", {"thread": "current", "body_md": "Answer"})],
            archive=archive,
            cli_session_id=archive.cli_session_id,
            resumed=turn.job.session.resume,
        )

    runner.prepare_review = prepare
    runner.run_turn = run_turn
    result = await conversation.handle(ctx)

    assert result.status == "succeeded" and result.actions_applied == 1
    assert len(runner.turns) == 1 and applier.calls
    turn = runner.turns[0]
    assert (turn.job.reviewer, turn.job.model, turn.job.effort) == (
        expected_reviewer,
        expected_model,
        "medium",
    )
    assert turn.event.finding_fingerprint == FP and turn.event.in_thread
    assert turn.head_delta is not None and turn.head_delta.old_sha == old_head
    assert turn.job.head_sha == head
    assert all(
        text in turn.rollover_brief
        for text in (
            "b may be None",
            "disputed",
            "Persisted finding explanation",
            "Author explains the upstream guard",
        )
    )
    assert not prepared_root.exists()
    if resuming:
        assert turn.job.session.resume and turn.job.resume_session_id == SID
        assert turn.job.turn == 1
        assert turn.archive is not None and turn.archive.cli_session_id == SID
        assert turn.archive.data == b"tar"
        assert turn.expected_sha256 == "ab" * 32
        assert not sessions.started and len(sessions.appended) == 1
        assert sessions.appended[0]["archive"] == b"reply archive"
        assert sessions.appended[0]["head_sha"] == head
    else:
        assert not turn.job.session.resume and turn.job.session.id != SID
        assert turn.job.turn == 0
        assert turn.archive is None and turn.expected_sha256 is None
        assert not sessions.appended and len(sessions.started) == 1
        stored = sessions.started[0]
        assert stored["reviewer"] == expected_reviewer
        assert stored["cli_session_id"] == turn.job.session.id
        assert stored["archive"] == b"reply archive"
        assert stored["head_sha"] == head and stored["origin_run_id"] is None


def test_legacy_preparation_without_policy_preserves_existing_session(repo, tmp_path) -> None:
    mirror, base, old_head, head = repo
    session = session_row(old_head, reviewer="codex")
    ctx, _, _, _ = ctx_for(repo, inbox_row=inbox(), session_row=session)
    ctx.run["model"] = "gpt-6.1-sol"
    prepared = SimpleNamespace(
        job=ReviewJob(
            repo="acme/w",
            pr_number=7,
            base_sha=base,
            head_sha=head,
            pack_dir=tmp_path,
            reviewer="claude",
            model="claude-opus-5-5",
            effort="medium",
            mirror=mirror,
        )
    )

    turn, resuming = conversation._build_turn(
        ctx, prepared, session, b"tar", False, ctx.findings, FP, None, max_turns=20
    )

    assert resuming and turn.job.session.resume
    assert (turn.job.reviewer, turn.job.model) == ("codex", "gpt-6.1-sol")
    assert turn.job.resume_session_id == SID and turn.job.turn == 1
    assert turn.archive is not None and turn.archive.cli_session_id == SID
