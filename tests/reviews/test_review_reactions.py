"""PR-body review reactions follow successful, current-head review execution."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from structlog.testing import capture_logs

from neura.reviews import reaction_status
from neura.reviews.github_review_client import ReviewGitHubClient
from neura.reviews.poster import InstallationRoutingPoster, ReviewPoster
from tests.reviews import test_github_review_client as client_tests
from tests.reviews import test_poster as poster_tests
from tests.reviews import test_worker as worker_tests

HEAD = worker_tests.HEAD
REPO = worker_tests.REPO


class _Transport(client_tests.FakeTransport):
    async def _request(self, method, url, **kwargs):
        self.requests.append((method, url, kwargs))
        status, body = self.responses.pop(0)
        return httpx.Response(status, json=body) if status != 204 else httpx.Response(204)


class _GitHub(poster_tests.FakeGitHub):
    def __init__(self):
        super().__init__()
        self.reactions = []
        self.reaction_writes = []
        self.head = HEAD

    async def list_pr_reactions(self, repo, pr):
        self.calls.append("list_pr_reactions")
        return list(self.reactions)

    async def get_pr_head(self, repo, pr):
        self.calls.append("get_pr_head")
        return self.head

    async def add_pr_reaction(self, repo, pr, content):
        self.calls.append("add_pr_reaction")
        self.reaction_writes.append(("add", content))
        row = {"id": next(self._ids), "content": content, "user": self._bot()}
        self.reactions.append(row)
        return row

    async def delete_pr_reaction(self, repo, pr, reaction_id):
        self.calls.append("delete_pr_reaction")
        self.reaction_writes.append(("delete", reaction_id))
        self.reactions = [row for row in self.reactions if row["id"] != reaction_id]


def _make_poster(*, env=None):
    store, gh = poster_tests.FakeStore(), _GitHub()
    return store, gh, ReviewPoster(store, gh, env={} if env is None else env)


def _reaction(reaction_id, content, login="neura[bot]", kind="Bot"):
    return {"id": reaction_id, "content": content, "user": {"login": login, "type": kind}}


async def test_client_lists_pr_body_reactions_across_pages():
    transport = client_tests.FakeTransport()
    transport.responses = [[{"id": i} for i in range(100)], [{"id": 100}]]

    reactions = await ReviewGitHubClient(transport).list_pr_reactions("o/r", 7)

    assert len(reactions) == 101
    assert all(
        request[:2] == ("GET", "/repos/o/r/issues/7/reactions") for request in transport.requests
    )
    assert [request[2]["params"]["page"] for request in transport.requests] == [1, 2]


@pytest.mark.parametrize("status", [200, 201])
@pytest.mark.parametrize("content", ["eyes", "+1"])
async def test_client_adds_pr_body_reaction_and_accepts_existing_200(status, content):
    transport = _Transport()
    row = {"id": 91, "content": content}
    transport.responses = [(status, row)]

    assert await ReviewGitHubClient(transport).add_pr_reaction("o/r", 7, content) == row
    assert transport.requests == [
        ("POST", "/repos/o/r/issues/7/reactions", {"json": {"content": content}})
    ]


async def test_client_deletes_pr_body_reaction_with_empty_204():
    transport = _Transport()
    transport.responses = [(204, None)]

    assert await ReviewGitHubClient(transport).delete_pr_reaction("o/r", 7, 91) is None
    assert transport.requests == [("DELETE", "/repos/o/r/issues/7/reactions/91", {})]


@pytest.mark.parametrize(
    ("body", "expected"),
    [({"head": {"sha": HEAD}}, HEAD), ({"head": {}}, None), ({}, None)],
)
async def test_client_reads_authoritative_pull_request_head(body, expected):
    transport = client_tests.FakeTransport()
    transport.responses = [body]

    assert await ReviewGitHubClient(transport).get_pr_head("o/r", 7) == expected
    assert transport.requests == [("GET", "/repos/o/r/pulls/7", {})]


@pytest.mark.parametrize("state", ["in_progress", "completed", "failed"])
async def test_poster_changes_only_our_review_status_reactions(state):
    _, gh, poster = _make_poster()
    protected = [
        _reaction(1, "eyes", "alice", "User"),
        _reaction(2, "+1", "alice", "User"),
        _reaction(3, "eyes", "another[bot]"),
        _reaction(4, "+1", "neura", "User"),
        _reaction(5, "heart"),
    ]
    gh.reactions = [*protected, _reaction(10, "eyes"), _reaction(11, "+1")]

    await poster.set_review_reaction(REPO, 7, state, head_sha=HEAD)

    assert all(row in gh.reactions for row in protected)
    assert not {1, 2, 3, 4, 5} & {
        value for action, value in gh.reaction_writes if action == "delete"
    }
    ours = [row["content"] for row in gh.reactions if row["id"] not in {1, 2, 3, 4, 5}]
    assert ours == {"in_progress": ["eyes"], "completed": ["+1"], "failed": []}[state]


async def test_repeated_reviews_cycle_eyes_and_thumbs_without_duplicate_posts():
    _, gh, poster = _make_poster()
    for state in ["in_progress", "in_progress", "completed", "completed"] * 2:
        await poster.set_review_reaction(REPO, 7, state, head_sha=HEAD)

    assert [value for action, value in gh.reaction_writes if action == "add"] == [
        "eyes",
        "+1",
        "eyes",
        "+1",
    ]
    assert [row["content"] for row in gh.reactions] == ["+1"]
    await poster.set_review_reaction(REPO, 7, "failed", head_sha=HEAD)
    assert gh.reactions == []


@pytest.mark.parametrize("flag", ["global", "repo"])
@pytest.mark.parametrize("state", ["in_progress", "completed", "failed"])
async def test_poster_flags_prevent_every_github_call(flag, state):
    store, gh, poster = _make_poster(env={"REVIEW_POSTING": "off"} if flag == "global" else {})
    store.posting = flag != "repo"
    gh.reactions = [_reaction(1, "eyes"), _reaction(2, "+1")]

    assert not await poster.set_review_reaction(REPO, 7, state, head_sha=HEAD)
    assert gh.calls == []


@pytest.mark.parametrize("actual_head", ["f" * 40, None])
async def test_stale_or_unknown_github_head_never_receives_completion_thumb(actual_head):
    _, gh, poster = _make_poster()
    gh.head = actual_head
    human = _reaction(1, "+1", "alice", "User")
    gh.reactions = [human, _reaction(2, "eyes"), _reaction(3, "+1")]

    await poster.set_review_reaction(REPO, 7, "completed", head_sha=HEAD)

    assert gh.reactions == [human]
    assert not [value for action, value in gh.reaction_writes if action == "add"]


async def test_missing_expected_head_never_receives_completion_thumb():
    _, gh, poster = _make_poster()
    gh.reactions = [_reaction(2, "eyes"), _reaction(3, "+1")]

    await poster.set_review_reaction(REPO, 7, "completed")

    assert gh.reactions == []
    assert not [value for action, value in gh.reaction_writes if action == "add"]


async def test_installation_routing_forwards_reaction_and_expected_head_per_repo():
    store = poster_tests.FakeStore()
    lookup = AsyncMock(side_effect=[11, 22, 11])
    targets = {
        installation: SimpleNamespace(set_review_reaction=AsyncMock(return_value=True))
        for installation in [11, 22]
    }
    made = []

    def make(store, installation):
        made.append(installation)
        return targets[installation]

    poster = InstallationRoutingPoster(store, lookup, make=make)
    for repo in ["o/one", "o/two", "o/one"]:
        assert await poster.set_review_reaction(repo, 7, "in_progress", head_sha=HEAD)

    assert made == [11, 22]
    targets[11].set_review_reaction.assert_awaited_with("o/one", 7, "in_progress", head_sha=HEAD)
    targets[22].set_review_reaction.assert_awaited_once_with(
        "o/two", 7, "in_progress", head_sha=HEAD
    )


async def _worker_with_reactions():
    worker, jobs, poster, reviews, runner, sessions = await worker_tests._setup()
    poster.set_review_reaction = AsyncMock(return_value=True)
    return worker, jobs, poster, reviews, runner, sessions


async def test_review_reaction_starts_before_preparation_and_completes_after_publish(monkeypatch):
    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    worker, _, poster, reviews, runner, _ = await _worker_with_reactions()
    timeline = []

    async def react(repo, pr, state, **kwargs):
        assert kwargs["head_sha"] == HEAD
        timeline.append(state)
        return True

    poster.set_review_reaction.side_effect = react
    for target, name in [
        (runner, "prepare_review"),
        (runner, "run_review"),
        (reviews, "ingest_run"),
        (poster, "publish_review"),
    ]:
        original = getattr(target, name)

        async def step(*args, _original=original, _name=name, **kwargs):
            timeline.append(_name)
            return await _original(*args, **kwargs)

        monkeypatch.setattr(target, name, step)

    assert (await worker.poll_once()).status == "succeeded"
    assert timeline == [
        "in_progress",
        "prepare_review",
        "run_review",
        "ingest_run",
        "publish_review",
        "completed",
    ]


@pytest.mark.parametrize("stage", ["prepare_review", "run_review", "ingest_run", "publish_review"])
async def test_worker_execution_failures_clear_progress_without_false_completion(
    stage, monkeypatch
):
    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    worker, _, poster, reviews, runner, _ = await _worker_with_reactions()
    target = reviews if stage == "ingest_run" else poster if stage == "publish_review" else runner
    monkeypatch.setattr(target, stage, AsyncMock(side_effect=RuntimeError("stage failed")))

    assert (await worker.poll_once()).status == "failed"
    assert [call.args[2] for call in poster.set_review_reaction.await_args_list] == [
        "in_progress",
        "failed",
    ]


@pytest.mark.parametrize("runner_status", ["degraded", "failed", "cancelled"])
async def test_noncompleted_runner_output_never_gets_completion_reaction(
    runner_status, monkeypatch
):
    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    worker, _, poster, _, runner, _ = await _worker_with_reactions()
    original = runner.run_review

    async def run(*args, **kwargs):
        output = await original(*args, **kwargs)
        output.status = runner_status
        return output

    runner.run_review = run
    await worker.poll_once()

    assert [call.args[2] for call in poster.set_review_reaction.await_args_list] == [
        "in_progress",
        "failed",
    ]


@pytest.mark.parametrize("guard", ["oversized", "reviewed", "budget", "installation", "base"])
async def test_ineligible_reviews_never_start_progress_reaction(guard, monkeypatch):
    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    worker, jobs, poster, _, runner, _ = await _worker_with_reactions()
    if guard == "oversized":
        jobs.runs["run-1"].update(status="cancelled", status_reason="oversized")
    elif guard == "reviewed":
        jobs.reviewed_heads.add(HEAD)
    elif guard == "budget":
        jobs.count_jobs_since = AsyncMock(return_value=10_000)
    elif guard == "installation":
        jobs.runs["run-1"]["github_installation_id"] = None
        jobs.latest_installation = AsyncMock(return_value=None)
    else:
        jobs.runs["run-1"]["base_sha"] = None

    await worker.poll_once()

    poster.set_review_reaction.assert_not_awaited()
    assert runner.prepared == []


async def test_lease_loss_leaves_reactions_to_the_current_worker(monkeypatch):
    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    worker, jobs, poster, _, runner, _ = await _worker_with_reactions()
    heartbeat_seen = asyncio.Event()
    worker.heartbeat_s = 0.001

    async def heartbeat(*args, **kwargs):
        heartbeat_seen.set()
        return False

    original = runner.run_review

    async def run(*args, **kwargs):
        await asyncio.wait_for(heartbeat_seen.wait(), timeout=1)
        return await original(*args, **kwargs)

    jobs.heartbeat = heartbeat
    runner.run_review = run
    assert (await worker.poll_once()).status == "succeeded"
    assert [call.args[2] for call in poster.set_review_reaction.await_args_list] == ["in_progress"]


@pytest.mark.parametrize("state", ["in_progress", "completed", "failed"])
@pytest.mark.parametrize("gate", ["global", "repo", "kind", "installation", "lease"])
async def test_helper_gates_prevent_poster_calls(state, gate, monkeypatch):
    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    worker, jobs, poster, *_ = await _worker_with_reactions()
    ctx = await worker._context(jobs.jobs[0])
    if gate == "global":
        monkeypatch.setenv("REVIEW_POSTING", "off")
    elif gate == "repo":
        ctx = replace(ctx, settings=replace(ctx.settings, posting_enabled=False))
    elif gate == "kind":
        ctx = replace(ctx, job={**ctx.job, "kind": "reply"})
    elif gate == "installation":
        ctx = replace(ctx, installation_id=None)
    else:
        lost = asyncio.Event()
        lost.set()
        ctx = replace(ctx, extras={"lease_lost": lost})

    await reaction_status.set_review_reaction(ctx, state)

    poster.set_review_reaction.assert_not_awaited()


@pytest.mark.parametrize("error", [RuntimeError("private-error-detail"), TimeoutError("detail")])
async def test_cosmetic_poster_errors_do_not_fail_or_leak_details(error, monkeypatch):
    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    worker, _, poster, *_ = await _worker_with_reactions()
    poster.set_review_reaction.side_effect = error

    with capture_logs() as logs:
        result = await worker.poll_once()

    assert result.status == "succeeded"
    assert poster.set_review_reaction.await_count == 2
    serialized = json.dumps(logs, default=str)
    assert type(error).__name__ in serialized
    assert "private-error-detail" not in serialized


async def test_stalled_reaction_call_is_bounded_and_does_not_block_review_work(monkeypatch):
    monkeypatch.delenv("REVIEW_POSTING", raising=False)
    worker, jobs, poster, *_ = await _worker_with_reactions()
    ctx = await worker._context(jobs.jobs[0])
    real_timeout = asyncio.timeout
    deadlines = []

    def immediate_timeout(seconds):
        deadlines.append(seconds)
        return real_timeout(0)

    async def stalled(*args, **kwargs):
        await asyncio.Event().wait()

    poster.set_review_reaction.side_effect = stalled
    monkeypatch.setattr(reaction_status.asyncio, "timeout", immediate_timeout)
    with capture_logs() as logs:
        await reaction_status.set_review_reaction(ctx, "in_progress")

    assert deadlines == [10]
    poster.set_review_reaction.assert_awaited_once()
    assert any(log.get("error_type") == "TimeoutError" for log in logs)


async def test_cancellation_during_initial_reaction_cleans_progress_and_propagates(monkeypatch):
    states = []
    body_ran = False

    async def set_reaction(ctx, state):
        states.append(state)
        if state == "in_progress":
            raise asyncio.CancelledError

    monkeypatch.setattr(reaction_status, "set_review_reaction", set_reaction)
    with pytest.raises(asyncio.CancelledError):
        async with reaction_status.review_reactions(SimpleNamespace()):
            body_ran = True

    assert not body_ran
    assert states == ["in_progress", "failed"]
