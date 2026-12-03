"""``POST /webhook/github`` feeds the review shadow intake for signed deliveries only."""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.reviews.test_intake import pr_event

SECRET = "intake-test-secret"


_NEEDS_REVIEW_ENGINE = pytest.mark.skipif(
    importlib.util.find_spec("neura_review") is None,
    reason="the review allowlist is empty without the optional neura_review engine",
)


@dataclass
class _Result:
    run: dict[str, Any]
    created: bool = True
    reason: str | None = None
    superseded: int = 0


@dataclass
class FakeReviewRepo:
    enqueued: list[Any] = field(default_factory=list)
    outcomes: list[tuple[str, str]] = field(default_factory=list)

    async def enqueue_queued_run(self, queued: Any, *, tenant_id: str) -> _Result:
        self.enqueued.append(queued)
        return _Result(run={"id": "run-1"})

    async def record_dispatch_outcome(self, run_id: str, reason: str, *, tenant_id: str) -> bool:
        self.outcomes.append((run_id, reason))
        return True


@dataclass
class FakeCtx:
    review_repo: FakeReviewRepo


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> Any:
    from neura.config import get_settings

    monkeypatch.setenv("REVIEW_SHADOW_REPOS", "abhirupghosh/platform")
    monkeypatch.setenv("WEBHOOK_FANOUT_ENABLED", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _client() -> tuple[TestClient, FakeReviewRepo]:
    from neura.server.app import router as webhook_router
    from neura.server.middleware import HMACMiddleware

    store = FakeReviewRepo()
    app = FastAPI()
    app.include_router(webhook_router)
    app.add_middleware(HMACMiddleware, secret=SECRET)
    app.state.ctx = FakeCtx(review_repo=store)
    return TestClient(app), store


def _post(
    client: TestClient, payload: dict[str, Any], *, sign: bool = True, event: str = "pull_request"
):
    body = json.dumps(payload).encode()
    headers = {
        "content-type": "application/json",
        "x-github-event": event,
        "x-github-delivery": "delivery-1",
    }
    if sign:
        digest = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        headers["x-hub-signature-256"] = f"sha256={digest}"
    return client.post("/webhook/github", content=body, headers=headers)


@_NEEDS_REVIEW_ENGINE
def test_signed_pull_request_for_an_allowlisted_repo_is_queued() -> None:
    client, store = _client()
    assert _post(client, pr_event("synchronize")).status_code == 200
    [queued] = store.enqueued
    assert (queued.repo, queued.trigger, queued.github_delivery_id) == (
        "abhirupghosh/platform",
        "synchronize",
        "delivery-1",
    )
    assert store.outcomes == [("run-1", "dispatch_disabled")]


def test_unsigned_delivery_is_rejected_before_the_intake() -> None:
    client, store = _client()
    assert _post(client, pr_event(), sign=False).status_code == 401
    assert store.enqueued == []


def test_other_events_do_not_reach_the_intake() -> None:
    client, store = _client()
    assert _post(client, pr_event(), event="issue_comment").status_code == 200
    assert store.enqueued == []


def test_empty_allowlist_turns_the_intake_off(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.config import get_settings

    monkeypatch.setenv("REVIEW_SHADOW_REPOS", "")
    get_settings.cache_clear()
    client, store = _client()
    assert _post(client, pr_event()).status_code == 200
    assert store.enqueued == []
