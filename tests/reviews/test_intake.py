"""Shadow intake: which webhooks become queued review runs, and the dispatch seam."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest

from neura.db.models.review import QueuedReviewRun
from neura.reviews.dispatch import (
    DispatchOutcome,
    NoopReviewDispatcher,
    ReviewDispatcher,
    ReviewDispatchRequest,
    build_review_dispatcher,
)
from neura.reviews.intake import decide_intake, parse_allowlist, process_review_intake

HEAD = "a" * 40
BASE = "b" * 40
ALLOW = frozenset({"abhirupghosh/platform"})


def pr_event(action: str = "opened", **pr: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "action": action,
        "number": 195,
        "repository": {"full_name": "abhirupghosh/platform"},
        "installation": {"id": 4242},
        "pull_request": {
            "number": 195,
            "state": "open",
            "updated_at": "2026-10-30T12:05:00Z",
            "draft": False,
            "head": {"sha": HEAD, "repo": {"full_name": "abhirupghosh/platform"}},
            "base": {"sha": BASE, "repo": {"full_name": "abhirupghosh/platform"}},
        },
    }
    payload["pull_request"].update(pr)
    return payload


# ------------------------------------------------------------------ allowlist


def test_allowlist_is_lowercased_and_drops_malformed_entries() -> None:
    raw = " abhirupghosh/Platform , abhirupghosh/neura-frontend,,bad, a/b/c, x y/z "
    assert parse_allowlist(raw) == frozenset(
        {"abhirupghosh/platform", "abhirupghosh/neura-frontend"}
    )
    assert parse_allowlist("") == frozenset()
    assert parse_allowlist(None) == frozenset()


# ------------------------------------------------------------------- decision


@pytest.mark.parametrize(
    ("action", "trigger", "mode"),
    [
        ("opened", "opened", "full"),
        ("ready_for_review", "ready_for_review", "full"),
        ("synchronize", "synchronize", "incremental"),
    ],
)
def test_review_actions_are_queued(action: str, trigger: str, mode: str) -> None:
    decision = decide_intake("pull_request", pr_event(action), ALLOW, delivery_id="d-1")
    assert decision.reason == "queued"
    assert decision.queued == QueuedReviewRun(
        repo="abhirupghosh/platform",
        pr_number=195,
        head_sha=HEAD,
        base_sha=BASE,
        trigger=trigger,
        mode=mode,
        github_delivery_id="d-1",
        github_installation_id=4242,
        github_pr_updated_at=datetime(2026, 10, 30, 12, 5, tzinfo=UTC),
    )


@pytest.mark.parametrize("value", [None, "", "yesterday", 12])
def test_unusable_updated_at_is_dropped_not_fatal(value: Any) -> None:
    decision = decide_intake("pull_request", pr_event(updated_at=value), ALLOW)
    assert decision.queued is not None and decision.queued.github_pr_updated_at is None


def _mutated(path: tuple[str, ...], value: Any) -> dict[str, Any]:
    payload = copy.deepcopy(pr_event())
    target = payload
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return payload


@pytest.mark.parametrize(
    ("event_type", "payload", "allow", "reason"),
    [
        ("issue_comment", pr_event(), ALLOW, "not_pull_request"),
        ("pull_request", pr_event(), frozenset(), "intake_disabled"),
        ("pull_request", pr_event("closed"), ALLOW, "action_ignored"),
        ("pull_request", pr_event("reopened"), ALLOW, "action_ignored"),
        ("pull_request", pr_event("edited"), ALLOW, "action_ignored"),
        ("pull_request", pr_event(draft=True), ALLOW, "draft"),
        ("pull_request", pr_event("synchronize", draft=True), ALLOW, "draft"),
        ("pull_request", pr_event(state="closed"), ALLOW, "not_open"),
        (
            "pull_request",
            _mutated(("repository", "full_name"), "abhirupghosh/other"),
            ALLOW,
            "repo_not_allowlisted",
        ),
        (
            "pull_request",
            _mutated(("pull_request", "head", "repo"), {"full_name": "someone/platform"}),
            ALLOW,
            "fork",
        ),
        ("pull_request", _mutated(("pull_request", "head", "repo"), None), ALLOW, "fork"),
        ("pull_request", _mutated(("pull_request", "head", "sha"), "abc"), ALLOW, "bad_payload"),
        (
            "pull_request",
            _mutated(("pull_request", "base", "sha"), "A" * 40),
            ALLOW,
            "bad_payload",
        ),
        ("pull_request", _mutated(("pull_request", "number"), "195"), ALLOW, "bad_payload"),
        ("pull_request", _mutated(("pull_request", "number"), True), ALLOW, "bad_payload"),
        ("pull_request", _mutated(("pull_request", "number"), 2**31), ALLOW, "bad_payload"),
        ("pull_request", _mutated(("pull_request",), None), ALLOW, "bad_payload"),
        ("pull_request", _mutated(("repository",), "x"), ALLOW, "bad_payload"),
    ],
)
def test_other_deliveries_are_skipped(
    event_type: str, payload: dict[str, Any], allow: frozenset[str], reason: str
) -> None:
    decision = decide_intake(event_type, payload, allow)
    assert decision.queued is None
    assert decision.reason == reason


def test_missing_installation_is_allowed() -> None:
    payload = pr_event()
    del payload["installation"]
    decision = decide_intake("pull_request", payload, ALLOW)
    assert decision.queued is not None and decision.queued.github_installation_id is None


# ------------------------------------------------------------------ processing


@dataclass
class _Result:
    run: dict[str, Any] | None
    created: bool
    reason: str | None = None
    superseded: int = 0


@dataclass
class FakeReviewRepo:
    created: bool = True
    fail_enqueue: bool = False
    enqueued: list[tuple[QueuedReviewRun, str]] = field(default_factory=list)
    outcomes: list[tuple[str, str, str]] = field(default_factory=list)

    async def enqueue_queued_run(self, queued: QueuedReviewRun, *, tenant_id: str) -> _Result:
        if self.fail_enqueue:
            raise RuntimeError("db down")
        self.enqueued.append((queued, tenant_id))
        if not self.created:
            return _Result(run={"id": "run-1"}, created=False, reason="already_queued")
        return _Result(run={"id": "run-1"}, created=True)

    async def record_dispatch_outcome(self, run_id: str, reason: str, *, tenant_id: str) -> bool:
        self.outcomes.append((run_id, reason, tenant_id))
        return True


@dataclass
class RecordingDispatcher:
    raises: bool = False
    requests: list[ReviewDispatchRequest] = field(default_factory=list)

    async def dispatch(self, request: ReviewDispatchRequest) -> DispatchOutcome:
        self.requests.append(request)
        if self.raises:
            raise RuntimeError("runner unreachable")
        return DispatchOutcome(dispatched=True, reason="dispatched")


async def test_a_new_head_is_queued_dispatched_once_and_the_outcome_recorded() -> None:
    store, dispatcher = FakeReviewRepo(), RecordingDispatcher()
    reason = await process_review_intake(
        store, dispatcher, "pull_request", pr_event(), ALLOW, delivery_id="d-1", tenant_id="t"
    )
    assert reason == "dispatched"
    assert [tenant for _, tenant in store.enqueued] == ["t"]
    [request] = dispatcher.requests
    assert request == ReviewDispatchRequest(
        run_id="run-1",
        tenant_id="t",
        repo="abhirupghosh/platform",
        pr_number=195,
        head_sha=HEAD,
        base_sha=BASE,
        trigger="opened",
        mode="full",
        installation_id=4242,
        delivery_id="d-1",
    )
    assert store.outcomes == [("run-1", "dispatched", "t")]


async def test_a_deduplicated_head_is_not_dispatched_again() -> None:
    store, dispatcher = FakeReviewRepo(created=False), RecordingDispatcher()
    reason = await process_review_intake(store, dispatcher, "pull_request", pr_event(), ALLOW)
    assert reason == "already_queued"
    assert dispatcher.requests == [] and store.outcomes == []


async def test_a_skipped_delivery_touches_nothing() -> None:
    store, dispatcher = FakeReviewRepo(), RecordingDispatcher()
    reason = await process_review_intake(
        store, dispatcher, "pull_request", pr_event(draft=True), ALLOW
    )
    assert reason == "draft"
    assert store.enqueued == [] and dispatcher.requests == []


async def test_storage_and_dispatch_failures_never_raise() -> None:
    dispatcher = RecordingDispatcher()
    failing = FakeReviewRepo(fail_enqueue=True)
    assert (
        await process_review_intake(failing, dispatcher, "pull_request", pr_event(), ALLOW)
        == "enqueue_failed"
    )
    assert dispatcher.requests == []

    store = FakeReviewRepo()
    reason = await process_review_intake(
        store, RecordingDispatcher(raises=True), "pull_request", pr_event(), ALLOW
    )
    assert reason == "dispatch_error"
    assert store.outcomes == [("run-1", "dispatch_error", "platform")]


async def test_the_noop_dispatcher_sends_nothing_and_says_so() -> None:
    store = FakeReviewRepo()
    reason = await process_review_intake(
        store, NoopReviewDispatcher(), "pull_request", pr_event(), ALLOW
    )
    assert reason == "dispatch_disabled"
    assert store.outcomes == [("run-1", "dispatch_disabled", "platform")]


def test_dispatcher_factory_only_knows_noop() -> None:
    dispatcher = build_review_dispatcher("noop")
    assert isinstance(dispatcher, NoopReviewDispatcher)
    assert isinstance(dispatcher, ReviewDispatcher)
    with pytest.raises(ValueError, match="unknown review dispatcher"):
        build_review_dispatcher("daytona")  # type: ignore[arg-type]
