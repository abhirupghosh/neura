"""``REVIEW_DISPATCHER=queue``: the webhook queues jobs and routes comments (S1, S3 wiring)."""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field
from typing import Any

import pytest

import tests.test_review_intake_webhook as base
from tests.reviews.fakes import FakeJobsRepo
from tests.reviews.test_intake import pr_event

_NEEDS_REVIEW_ENGINE = pytest.mark.skipif(
    importlib.util.find_spec("neura_review") is None,
    reason="the review allowlist is empty without the optional neura_review engine",
)


@dataclass
class LiveCtx:
    review_repo: Any
    review_jobs_repo: FakeJobsRepo = field(default_factory=FakeJobsRepo)
    db_pool: Any = None


@pytest.fixture(autouse=True)
def _live(monkeypatch: pytest.MonkeyPatch) -> Any:
    from neura.config import get_settings

    monkeypatch.setenv("REVIEW_SHADOW_REPOS", "")
    monkeypatch.setenv("REVIEW_LIVE_REPOS", "abhirupghosh/platform")
    monkeypatch.setenv("REVIEW_DISPATCHER", "queue")
    monkeypatch.setenv("WEBHOOK_FANOUT_ENABLED", "false")

    async def no_lookup(repo):
        return 130437722

    monkeypatch.setattr("neura.reviews.intake._fetch_installation_id", no_lookup)
    monkeypatch.setattr("neura.reviews.intake._DEFAULT_RESOLVER", None)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _client() -> tuple[Any, base.FakeReviewRepo, FakeJobsRepo]:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from neura.server.app import router as webhook_router
    from neura.server.middleware import HMACMiddleware

    store = base.FakeReviewRepo()
    ctx = LiveCtx(review_repo=store)
    app = FastAPI()
    app.include_router(webhook_router)
    app.add_middleware(HMACMiddleware, secret=base.SECRET)
    app.state.ctx = ctx
    return TestClient(app), store, ctx.review_jobs_repo


@_NEEDS_REVIEW_ENGINE
def test_opened_queues_an_immediate_review_job_with_resolved_installation() -> None:
    client, store, jobs = _client()
    payload = pr_event("opened")
    payload.pop("installation", None)
    assert base._post(client, payload).status_code == 200
    [queued] = store.enqueued
    assert queued.github_installation_id == 130437722
    [job] = jobs.jobs
    assert (job["kind"], job["run_id"]) == ("review", "run-1")
    assert store.outcomes == [("run-1", "queued_for_worker")]


def test_unsigned_delivery_creates_nothing() -> None:
    client, store, jobs = _client()
    assert base._post(client, pr_event("opened"), sign=False).status_code == 401
    assert store.enqueued == [] and jobs.jobs == [] and jobs.inbox == []


@_NEEDS_REVIEW_ENGINE
def test_draft_is_recorded_as_a_cancelled_run() -> None:
    client, store, jobs = _client()
    jobs.runs["run-1"] = {"status": "queued"}
    assert base._post(client, pr_event("opened", draft=True)).status_code == 200
    assert jobs.jobs == []
    assert jobs.runs["run-1"]["status"] == "cancelled"
    assert jobs.runs["run-1"]["status_reason"] == "draft"


@_NEEDS_REVIEW_ENGINE
def test_issue_comment_reaches_the_inbox() -> None:
    client, _, jobs = _client()
    jobs.runs["r"] = {"head_sha": "a" * 40}
    payload = {
        "action": "created",
        "repository": {"full_name": "abhirupghosh/platform"},
        "issue": {"number": 195, "pull_request": {"url": "x"}, "user": {"login": "alice"}},
        "comment": {
            "id": 9,
            "body": "@neura why?",
            "author_association": "MEMBER",
            "user": {"login": "bob", "type": "User"},
        },
    }
    assert base._post(client, payload, event="issue_comment").status_code == 200
    assert [r["kind"] for r in jobs.inbox] == ["mention"]
    assert [j["kind"] for j in jobs.jobs] == ["reply"]
