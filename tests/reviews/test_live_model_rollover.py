"""Model policy rollovers preserve review context and persist the chosen session."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from neura.reviews.live_model_policy import choose_live_review
from neura.reviews.runner_bridge import PreparedReview
from tests.reviews.test_worker import HEAD, _setup


@dataclass(frozen=True)
class _Job:
    reviewer: str
    model: str
    session_brief: str | None = None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("author_marker", "old_reviewer", "old_model", "resumed"),
    [
        (None, "claude", "claude-sonnet-4-6", False),
        (None, "codex", "gpt-6.1-sol", False),
        ("Agent: claude/opus-5.5", "claude", "claude-opus-5-5", False),
        (None, "claude", "claude-opus-5-5", True),
        ("Agent: claude/opus-5.5", "codex", "gpt-6.1-sol", True),
    ],
)
async def test_handler_persists_policy_session_and_carries_context_on_rollover(
    tmp_path, monkeypatch, author_marker, old_reviewer, old_model, resumed
):
    from neura.github.client import GitHubClient

    pytest.importorskip("neura_review.agent.turn")
    message = f"Change\n\n{author_marker}" if author_marker else "Human change"
    choice = choose_live_review([("a" * 40, message)])
    old_sid = "11111111-1111-4111-8111-111111111111"
    new_sid = old_sid if resumed else "22222222-2222-4222-8222-222222222222"
    worker, jobs, _, reviews, runner, sessions = await _setup(
        session={"cli_session_id": new_sid, "archive": b"new archive"}
    )
    jobs.runs["run-1"]["mode"] = "incremental"
    active = {
        "id": "old-session",
        "cli_session_id": old_sid,
        "reviewer": old_reviewer,
        "turn": 2,
        "origin_run_id": "origin",
        "archive_sha256": "a" * 64,
    }
    sessions.active = AsyncMock(return_value=active)
    sessions.load = AsyncMock(return_value=b"old archive")
    sessions.needs_rollover = lambda row: False
    sessions.start = AsyncMock()
    sessions.append_turn = AsyncMock(return_value=True)
    reviews.get_review_doc = AsyncMock(return_value={"reviewer": {"model": old_model}})
    reviews.list_findings = AsyncMock(
        return_value=[
            {
                "fingerprint": "1" * 16,
                "severity": "P2",
                "title": "Persisted finding",
                "status": "disputed",
                "github_comment_id": 123,
            }
        ]
    )
    jobs.recent_inbox = AsyncMock(
        return_value=[
            {"kind": "thread_reply", "actor_login": "author", "body": "Recent author context"}
        ]
    )
    comments = AsyncMock(
        return_value=[
            {
                "in_reply_to_id": 123,
                "body": "Existing review thread",
                "user": {"login": "author"},
            }
        ]
    )
    monkeypatch.setattr(GitHubClient, "from_installation", lambda *args: object())
    monkeypatch.setitem(
        sys.modules,
        "neura.reviews.github_review_client",
        SimpleNamespace(
            ReviewGitHubClient=lambda _client: SimpleNamespace(list_review_comments=comments)
        ),
    )
    prepared_root = tmp_path / "prepared"
    prepared_root.mkdir()
    seen = []
    real_run = runner.run_review

    async def prepare(**kwargs):
        runner.prepared.append(kwargs)
        return PreparedReview(
            job=_Job(choice.reviewer, choice.model),
            workdir=prepared_root,
            reviewer=choice.reviewer,
            choice=choice,
            resumed=resumed,
        )

    async def run(prepared, *, labels):
        seen.append(prepared)
        output = await real_run(prepared, labels=labels)
        output.review["reviewer"].update(
            agent=choice.reviewer, model=choice.model, effort=choice.effort
        )
        return output

    runner.prepare_review = prepare
    runner.run_review = run
    result = await worker.poll_once()

    assert result.status == "succeeded", result
    assert jobs.jobs[0]["result"]["model_choice"] == choice.record()
    assert runner.prepared[0]["resume_session"] == {**active, "model": old_model}
    assert runner.prepared[0]["resume_archive"] == b"old archive"
    assert not prepared_root.exists()
    if resumed:
        sessions.start.assert_not_awaited()
        sessions.append_turn.assert_awaited_once_with(
            {**active, "model": old_model},
            head_sha=HEAD,
            archive=b"new archive",
            context_tokens=1000,
        )
        assert seen[0].job.session_brief is None
        comments.assert_not_awaited()
    else:
        sessions.append_turn.assert_not_awaited()
        sessions.start.assert_awaited_once()
        stored = sessions.start.await_args.kwargs
        assert stored["reviewer"] == choice.reviewer
        assert stored["cli_session_id"] == new_sid
        assert stored["origin_run_id"] == "ingested-1"
        assert stored["archive"] == b"new archive"
        assert all(
            text in seen[0].job.session_brief
            for text in (
                "Persisted finding",
                "disputed",
                "Existing review thread",
                "Recent author context",
            )
        )
