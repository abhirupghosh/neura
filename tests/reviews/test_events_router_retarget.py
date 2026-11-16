"""``pull_request.edited`` base changes, and closed-PR refs (stacked PRs, decisions 3 and 4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from neura.reviews import rebase
from neura.reviews.events_router import RETARGET_DEBOUNCE_S, EventsRouter
from tests.reviews.fakes import FakeJobsRepo, FakeSessionsRepo

REPO = "abhirupghosh/platform"
ALLOW = frozenset({REPO})
HEAD, OLD_BASE, NEW_BASE = "c" * 40, "b" * 40, "d" * 40
NOW = datetime(2026, 11, 16, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("REVIEW_RETARGET", raising=False)


def _router() -> tuple[EventsRouter, FakeJobsRepo]:
    jobs = FakeJobsRepo()
    return EventsRouter(jobs_repo=jobs, sessions_repo=FakeSessionsRepo(), now=lambda: NOW), jobs


def _edited(
    *, head: str = HEAD, draft: bool = False, state: str = "open", changes: Any = None
) -> dict[str, Any]:
    return {
        "action": "edited",
        "repository": {"full_name": "abhirupghosh/platform"},
        "sender": {"login": "github-actions"},
        "changes": changes
        if changes is not None
        else {"base": {"ref": {"from": "feat/parent"}, "sha": {"from": OLD_BASE}}},
        "pull_request": {
            "number": 7,
            "state": state,
            "draft": draft,
            "user": {"login": "dev"},
            "head": {
                "sha": head,
                "ref": "feat/child",
                "repo": {"full_name": "abhirupghosh/platform"},
            },
            "base": {"sha": NEW_BASE, "ref": "staging"},
        },
    }


def _reviewed(jobs: FakeJobsRepo) -> None:
    jobs.runs["r1"] = {
        "id": "r1",
        "repo": REPO,
        "pr_number": 7,
        "head_sha": HEAD,
        "base_sha": OLD_BASE,
        "base_ref": "feat/parent",
        "status": "completed",
    }
    jobs.reviewed_heads.add(HEAD)


async def test_base_change_updates_runs_and_queues_a_debounced_retarget_review() -> None:
    router, jobs = _router()
    _reviewed(jobs)
    out = await router.route("pull_request", _edited(), ALLOW, delivery_id="d1")
    assert out.reason == "retargeted"
    # The branch name is the intake's (set_pr_base_ref, with GitHub-time ordering).
    assert jobs.runs["r1"]["base_sha"] == NEW_BASE
    [job] = out.jobs
    assert rebase.is_retarget_job(job) and job["run_id"] is None
    assert job["head_sha"] == HEAD
    assert job["not_before"] == NOW + timedelta(seconds=RETARGET_DEBOUNCE_S)
    # A redelivery updates nothing and queues nothing new.
    again = await router.route("pull_request", _edited(), ALLOW, delivery_id="d1")
    assert again.jobs == [] and len(jobs.jobs) == 1


async def test_an_unreviewed_or_draft_pr_only_moves_its_base() -> None:
    router, jobs = _router()
    jobs.runs["q"] = {"id": "q", "head_sha": HEAD, "base_sha": OLD_BASE, "status": "queued"}
    out = await router.route("pull_request", _edited(), ALLOW, delivery_id="d1")
    assert out.reason == "retargeted" and out.jobs == []
    assert jobs.runs["q"]["base_sha"] == NEW_BASE
    _reviewed(jobs)
    out = await router.route("pull_request", _edited(draft=True), ALLOW, delivery_id="d2")
    assert out.jobs == []


async def test_a_stale_head_is_left_to_the_newer_push() -> None:
    router, jobs = _router()
    _reviewed(jobs)
    jobs.runs["r2"] = {"id": "r2", "head_sha": "e" * 40, "base_sha": NEW_BASE}
    out = await router.route("pull_request", _edited(), ALLOW, delivery_id="d1")
    assert out.reason == "stale_head"
    assert not any(c[0] == "retarget_runs" for c in jobs.calls)


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (_edited(changes={"title": {"from": "x"}}), "action_ignored"),
        (_edited(state="closed"), "not_open"),
    ],
)
async def test_other_edits_and_closed_prs_are_ignored(payload, reason) -> None:
    router, jobs = _router()
    _reviewed(jobs)
    out = await router.route("pull_request", payload, ALLOW, delivery_id="d1")
    assert out.reason == reason and jobs.jobs == []


async def test_the_kill_switch_ignores_base_changes(monkeypatch) -> None:
    monkeypatch.setenv("REVIEW_RETARGET", "off")
    router, jobs = _router()
    _reviewed(jobs)
    out = await router.route("pull_request", _edited(), ALLOW, delivery_id="d1")
    assert out.reason == "retarget_disabled"
    assert jobs.runs["r1"]["base_sha"] == OLD_BASE


async def test_closed_events_record_the_head_and_base_branches() -> None:
    router, jobs = _router()
    payload = {
        "action": "closed",
        "repository": {"full_name": "abhirupghosh/platform"},
        "sender": {"login": "dev"},
        "pull_request": {
            "number": 6,
            "merged": True,
            "user": {"login": "dev"},
            "head": {
                "sha": HEAD,
                "ref": "feat/parent",
                "repo": {"full_name": "abhirupghosh/platform"},
            },
            "base": {"sha": OLD_BASE, "ref": "staging"},
        },
    }
    await router.route("pull_request", payload, ALLOW, delivery_id="d1")
    [row] = jobs.inbox
    assert row["payload"] == {
        "merged": True,
        "head_ref": "feat/parent",
        "base_ref": "staging",
        "head_repo": REPO,
    }
    found = await jobs.closed_pr_for_branch(REPO, "feat/parent")
    assert found is not None and found["pr_number"] == 6


async def test_a_base_change_during_a_running_first_review_queues_a_retarget_job() -> None:
    router, jobs = _router()
    jobs.runs["q"] = {"id": "q", "head_sha": HEAD, "base_sha": OLD_BASE, "status": "running"}
    jobs.jobs.append(
        {
            "id": "live",
            "repo": REPO,
            "pr_number": 7,
            "head_sha": HEAD,
            "status": "running",
            "kind": "review",
            "dedupe_key": "review:x",
        }
    )
    out = await router.route("pull_request", _edited(), ALLOW, delivery_id="d1")
    [job] = out.jobs
    assert rebase.is_retarget_job(job)


async def test_a_live_reply_or_recheck_alone_queues_no_retarget_job() -> None:
    """Only a running review reads the old base; a reply or recheck does not need a rerun."""
    router, jobs = _router()
    jobs.runs["q"] = {"id": "q", "head_sha": HEAD, "base_sha": OLD_BASE, "status": "queued"}
    for kind in ("reply", "recheck"):
        jobs.jobs.append(
            {
                "id": kind,
                "repo": REPO,
                "pr_number": 7,
                "head_sha": HEAD,
                "status": "running",
                "kind": kind,
                "dedupe_key": kind,
            }
        )
    out = await router.route("pull_request", _edited(), ALLOW, delivery_id="d1")
    assert out.jobs == []


async def test_a_fork_or_a_bad_base_sha_is_not_retargeted() -> None:
    router, jobs = _router()
    _reviewed(jobs)
    fork = _edited()
    fork["pull_request"]["head"]["repo"] = {"full_name": "someone/platform"}
    out = await router.route("pull_request", fork, ALLOW, delivery_id="d1")
    assert out.reason == "fork_or_bad_payload"
    bad = _edited()
    bad["pull_request"]["base"]["sha"] = "not-a-sha"
    out = await router.route("pull_request", bad, ALLOW, delivery_id="d2")
    assert out.reason == "bad_payload"
    assert not any(c[0] == "retarget_runs" for c in jobs.calls)
