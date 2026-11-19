"""Webhook -> review_inbox routing (LIVE-CONTRACT 3.4)."""

from __future__ import annotations

from typing import Any

import pytest

from neura.db.models.review import ReviewRepoSettings
from neura.reviews.events_router import EventsRouter, command_to_json, is_ours
from tests.reviews.fakes import FakeJobsRepo, FakeSessionsRepo

REPO = "abhirupghosh/neura-review-e2e"
ALLOW = frozenset({REPO})
HEAD = "c" * 40
FP = "0123456789abcdef"


class _Cmd:
    def __init__(self, verb: str, mode: str | None = None, fingerprint: str | None = None):
        self.verb, self.mode, self.fingerprint = verb, mode, fingerprint
        self.reason, self.line, self.raw = None, 1, f"@platform {verb}"


def _parser(body: str | None) -> Any:
    text = (body or "").strip()
    if text.startswith("@platform "):
        verb = text.split()[1]
        return _Cmd(verb, mode=text.split()[2] if len(text.split()) > 2 else None)
    return None


def _router(**kw: Any) -> tuple[EventsRouter, FakeJobsRepo, FakeSessionsRepo]:
    jobs, sessions = FakeJobsRepo(), FakeSessionsRepo()
    router = EventsRouter(jobs_repo=jobs, sessions_repo=sessions, parse_command=_parser, **kw)
    return router, jobs, sessions


def _repo() -> dict[str, Any]:
    return {"full_name": "abhirupghosh/neura-review-e2e"}


def _pr(number: int = 1, author: str = "alice") -> dict[str, Any]:
    return {
        "number": number,
        "user": {"login": author},
        "head": {"sha": HEAD, "repo": _repo()},
        "base": {"sha": "b" * 40},
    }


def _issue_comment(
    body: str, login: str = "bob", association: str = "MEMBER", user_type: str = "User"
) -> dict[str, Any]:
    return {
        "action": "created",
        "repository": _repo(),
        "issue": {"number": 1, "pull_request": {"url": "x"}, "user": {"login": "alice"}},
        "comment": {
            "id": 11,
            "body": body,
            "author_association": association,
            "user": {"login": login, "type": user_type},
        },
    }


def _review_comment(body: str, in_reply_to: int | None = 500, login: str = "alice"):
    return {
        "action": "created",
        "repository": _repo(),
        "pull_request": _pr(),
        "comment": {
            "id": 12,
            "body": body,
            "in_reply_to_id": in_reply_to,
            "author_association": "OWNER",
            "user": {"login": login, "type": "User"},
        },
    }


async def _route(router, event, payload, delivery="d1"):
    return await router.route(event, payload, ALLOW, delivery_id=delivery)


@pytest.mark.asyncio
async def test_not_allowlisted_or_no_delivery_is_dropped() -> None:
    router, jobs, _ = _router()
    out = await router.route("issue_comment", _issue_comment("hi"), frozenset(), delivery_id="d")
    assert out.reason == "repo_not_allowlisted" and jobs.inbox == []
    assert (
        await router.route("issue_comment", _issue_comment("hi"), ALLOW, delivery_id=None)
    ).reason == "no_delivery_id"


@pytest.mark.asyncio
async def test_own_and_other_bot_comments_are_ignored() -> None:
    router, jobs, _ = _router()
    out = await _route(router, "issue_comment", _issue_comment("x", login="neura[bot]"))
    assert out.reason == "ignored_bot" and jobs.inbox[0]["consumed_by"] == "ignored"
    marker = 'ok <!-- neura-review:reply {"v":1} -->'
    out = await _route(router, "issue_comment", _issue_comment(marker), "d2")
    assert out.reason == "ignored_bot"
    out = await _route(
        router,
        "issue_comment",
        _issue_comment("@platform explain", login="greptile-apps[bot]", user_type="Bot"),
        "d3",
    )
    assert out.reason == "ignored_bot" and out.jobs == []
    assert [j for j in jobs.jobs] == []


@pytest.mark.asyncio
async def test_mention_creates_a_reply_job_and_redelivery_does_not() -> None:
    router, jobs, _ = _router()
    jobs.runs["r"] = {"head_sha": HEAD}
    out = await _route(router, "issue_comment", _issue_comment("hey @neura why?"))
    assert out.reason == "mention" and len(out.jobs) == 1
    job = out.jobs[0]
    assert job["kind"] == "reply" and job["dedupe_key"] == f"reply:{out.inbox[0]['id']}"
    assert jobs.inbox[0]["consumed_by"] == "reply"
    again = await _route(router, "issue_comment", _issue_comment("hey @neura why?"))
    assert again.reason == "duplicate" and len(jobs.jobs) == 1


@pytest.mark.asyncio
async def test_plain_comment_is_stored_without_a_job() -> None:
    router, jobs, _ = _router()
    out = await _route(router, "issue_comment", _issue_comment("lgtm"))
    assert out.reason == "comment" and jobs.jobs == []


@pytest.mark.asyncio
async def test_thread_reply_maps_to_the_finding_by_stored_comment_id() -> None:
    router, jobs, _ = _router()
    jobs.findings.append(
        {"id": "f1", "fingerprint": FP, "github_comment_id": 500, "github_thread_id": "PRRT_1"}
    )
    out = await _route(
        router, "pull_request_review_comment", _review_comment("why is this a problem?")
    )
    assert out.reason == "thread_reply"
    row = jobs.inbox[0]
    assert (row["finding_id"], row["github_thread_id"], row["actor_is_pr_author"]) == (
        "f1",
        "PRRT_1",
        True,
    )
    assert out.jobs[0]["head_sha"] == HEAD


@pytest.mark.asyncio
async def test_thread_reply_falls_back_to_the_root_marker() -> None:
    async def fetch_comment(repo, cid):
        return {
            "body": (
                'x <!-- neura-review:finding {"category":"logic","class":"null-deref",'
                f'"fingerprint":"{FP}","head":"{HEAD}","id":"f9","severity":"P1","v":1}} -->'
            )
        }

    router, jobs, _ = _router(fetch_comment=fetch_comment)
    jobs.findings.append({"id": "f9", "fingerprint": FP, "github_comment_id": None})
    out = await _route(router, "pull_request_review_comment", _review_comment("why?"))
    assert out.reason == "thread_reply" and jobs.inbox[0]["finding_id"] == "f9"


@pytest.mark.asyncio
async def test_reply_in_an_unknown_thread_is_just_a_comment() -> None:
    router, jobs, _ = _router()
    out = await _route(router, "pull_request_review_comment", _review_comment("ok"))
    assert out.reason == "comment" and jobs.jobs == []


@pytest.mark.asyncio
async def test_rest_command_cancels_pending_reviews_for_trusted_actors() -> None:
    router, jobs, _ = _router()
    from neura.db.models.review import NewReviewJob

    await jobs.enqueue(
        NewReviewJob(kind="review", repo=REPO, pr_number=1, head_sha=HEAD, dedupe_key="k")
    )
    out = await _route(router, "issue_comment", _issue_comment("@platform rest"))
    assert out.reason == "command" and out.cancelled == 1
    assert [j["kind"] for j in out.jobs] == ["reply"]
    router2, jobs2, _ = _router()
    await jobs2.enqueue(
        NewReviewJob(kind="review", repo=REPO, pr_number=1, head_sha=HEAD, dedupe_key="k")
    )
    out = await _route(
        router2, "issue_comment", _issue_comment("@platform rest", association="NONE")
    )
    assert out.cancelled == 0


@pytest.mark.asyncio
async def test_review_command_queues_an_undebounced_review_once_per_head() -> None:
    async def fetch_pr(repo, n):
        return _pr()

    router, jobs, _ = _router(fetch_pr=fetch_pr)
    out = await _route(router, "issue_comment", _issue_comment("@platform review full"))
    kinds = sorted(j["kind"] for j in out.jobs)
    assert kinds == ["reply", "review"]
    review = next(j for j in out.jobs if j["kind"] == "review")
    assert review["dedupe_key"].endswith(":command") and review["not_before"] is None
    assert jobs.inbox[0]["payload"]["review_command"] == "queued"
    again = await _route(router, "issue_comment", _issue_comment("@platform review"), "d2")
    assert [j["kind"] for j in again.jobs] == ["reply"]
    assert jobs.inbox[1]["payload"]["review_command"] == "already_queued"


class _RerunReviewRepo:
    """Records how the command path asks for a queued run; answers like the real repository."""

    def __init__(self, pending: dict[str, Any] | None = None, reason: str = "already_queued"):
        self.calls: list[tuple[Any, bool]] = []
        self.pending, self.reason = pending, reason

    async def enqueue_queued_run(self, queued, *, rerun=False, tenant_id=""):
        from types import SimpleNamespace

        self.calls.append((queued, rerun))
        if self.pending is not None:
            return SimpleNamespace(run=self.pending, created=False, reason=self.reason)
        return SimpleNamespace(
            run={"id": f"run-{len(self.calls)}", "mode": queued.mode}, created=True, reason=None
        )


async def _fetch_pr(repo, n):
    return {**_pr(), "updated_at": "2026-11-18T18:24:00Z"}


@pytest.mark.asyncio
async def test_review_command_reruns_a_head_whose_review_finished_or_failed() -> None:
    reviews = _RerunReviewRepo()
    router, jobs, _ = _router(fetch_pr=_fetch_pr, review_repo=reviews)
    first = await _route(router, "issue_comment", _issue_comment("@platform review full"))
    review = next(j for j in first.jobs if j["kind"] == "review")
    review["status"] = "failed"  # e.g. the run ended auth_failed
    again = await _route(router, "issue_comment", _issue_comment("@platform review"), "d2")
    retry = next(j for j in again.jobs if j["kind"] == "review")
    assert retry["id"] != review["id"] and retry["run_id"] == "run-2"
    assert [rerun for _, rerun in reviews.calls] == [True, True]
    queued = reviews.calls[0][0]
    assert queued.trigger == "comment_command"
    assert queued.github_pr_updated_at is not None  # orders the command against newer heads
    assert queued.github_pr_updated_at.isoformat() == "2026-11-18T18:24:00+00:00"
    note = jobs.inbox[1]["payload"]
    assert (note["review_command"], note["review_mode"]) == ("queued", "full")


@pytest.mark.parametrize(
    ("body", "run_mode", "status", "run_status", "outcome", "after"),
    [
        # A full ask upgrades a row the worker has not started (it reads the mode as it starts
        # the run, even when it already claimed the job); once the row is running, the command
        # says the incremental review is running instead of claiming full.
        ("@platform review full", "incremental", "pending", "queued", "upgraded_full", "full"),
        ("@platform review full", "incremental", "running", "queued", "upgraded_full", "full"),
        (
            "@platform review full",
            "incremental",
            "running",
            "running",
            "incremental_in_progress",
            None,
        ),
        ("@platform review full", "full", "running", "running", "already_queued", "full"),
        ("@platform review", "incremental", "pending", "queued", "already_queued", "incremental"),
    ],
)
@pytest.mark.asyncio
async def test_review_command_never_shares_a_run_another_live_job_works_on(
    body, run_mode, status, run_status, outcome, after
) -> None:
    from neura.db.models.review import NewReviewJob

    pending = {"id": "run-webhook", "mode": run_mode, "status": run_status}
    reviews = _RerunReviewRepo(pending=pending)
    router, jobs, _ = _router(fetch_pr=_fetch_pr, review_repo=reviews)
    jobs.runs["run-webhook"] = pending
    webhook = await jobs.enqueue(
        NewReviewJob(
            kind="review",
            repo=REPO,
            pr_number=1,
            head_sha=HEAD,
            run_id="run-webhook",
            dedupe_key=f"review:{REPO}#1@{HEAD}",
        )
    )
    webhook.job["status"] = status
    out = await _route(router, "issue_comment", _issue_comment(body))
    assert [j["kind"] for j in out.jobs] == ["reply"]
    assert jobs.inbox[0]["payload"]["review_command"] == outcome
    assert jobs.runs["run-webhook"]["mode"] == (after or run_mode)


@pytest.mark.parametrize(
    ("status", "outcome", "after"),
    [("pending", "upgraded_full", "full"), ("running", "incremental_in_progress", "incremental")],
)
@pytest.mark.asyncio
async def test_full_command_upgrades_a_live_earlier_command(status, outcome, after) -> None:
    # An earlier "@platform review" (or an MCP re-review) holds the command key with an
    # incremental run: a later full ask upgrades it, or says the incremental one runs.
    from neura.db.models.review import NewReviewJob

    reviews = _RerunReviewRepo()
    router, jobs, _ = _router(fetch_pr=_fetch_pr, review_repo=reviews)
    run = {"id": "run-cmd", "mode": "incremental", "status": "queued"}
    if status == "running":
        run["status"] = "running"
    jobs.runs["run-cmd"] = run
    earlier = await jobs.enqueue(
        NewReviewJob(
            kind="review",
            repo=REPO,
            pr_number=1,
            head_sha=HEAD,
            run_id="run-cmd",
            dedupe_key=f"review:{REPO}#1@{HEAD}:command",
        )
    )
    earlier.job["status"] = status
    out = await _route(router, "issue_comment", _issue_comment("@platform review full"))
    assert [j["kind"] for j in out.jobs] == ["reply"]
    assert jobs.inbox[0]["payload"]["review_command"] == outcome
    assert jobs.runs["run-cmd"]["mode"] == after
    assert reviews.calls == []  # joined, no new queued row


@pytest.mark.asyncio
async def test_command_stamps_github_time_only_for_a_payload_head() -> None:
    async def no_head(repo, n):
        return {**_pr(), "head": {"repo": _repo()}, "updated_at": "2026-11-18T18:24:00Z"}

    reviews = _RerunReviewRepo()
    router, jobs, _ = _router(fetch_pr=no_head, review_repo=reviews)
    jobs.runs["run-old"] = {"id": "run-old", "head_sha": HEAD, "status": "completed"}
    await _route(router, "issue_comment", _issue_comment("@platform review full"))
    [(queued, _)] = reviews.calls
    # The head came from Neura's rows, not this payload: its updated_at does not order it.
    assert queued.head_sha == HEAD and queued.github_pr_updated_at is None


@pytest.mark.parametrize(
    ("body", "mode"),
    [("@platform review full", "full"), ("@platform review", "incremental")],
)
@pytest.mark.asyncio
async def test_review_command_takes_over_an_orphaned_queued_row(body, mode) -> None:
    pending = {"id": "run-orphan", "mode": "incremental", "status": "queued"}
    reviews = _RerunReviewRepo(pending=pending)
    router, jobs, _ = _router(fetch_pr=_fetch_pr, review_repo=reviews)
    jobs.runs["run-orphan"] = pending
    out = await _route(router, "issue_comment", _issue_comment(body))
    review = next(j for j in out.jobs if j["kind"] == "review")
    assert review["run_id"] == "run-orphan"
    # An explicit mode is applied to the row; with none the row keeps its own.
    assert jobs.runs["run-orphan"]["mode"] == mode
    note = jobs.inbox[0]["payload"]
    assert (note["review_command"], note["review_mode"]) == ("queued", mode)


@pytest.mark.parametrize("pr", [None, {**_pr(), "base": {"sha": "not-a-sha"}}])
@pytest.mark.asyncio
async def test_review_command_without_a_readable_pr_is_refused(pr) -> None:
    async def fetch_pr(repo, n):
        return pr

    reviews = _RerunReviewRepo()
    router, jobs, _ = _router(fetch_pr=fetch_pr, review_repo=reviews)
    jobs.runs["seen"] = {"head_sha": HEAD, "pr_number": 1}  # a head is known from the store
    out = await _route(router, "issue_comment", _issue_comment("@platform review full"))
    assert [j["kind"] for j in out.jobs] == ["reply"] and reviews.calls == []
    assert jobs.inbox[0]["payload"]["review_command"] == "pr_unreadable"


@pytest.mark.asyncio
async def test_review_command_on_a_lagging_head_is_refused_as_stale() -> None:
    newer = {"id": "run-newer", "mode": "full", "status": "queued"}
    reviews = _RerunReviewRepo(pending=newer, reason="stale_head")
    router, jobs, _ = _router(fetch_pr=_fetch_pr, review_repo=reviews)
    out = await _route(router, "issue_comment", _issue_comment("@platform review"))
    assert [j["kind"] for j in out.jobs] == ["reply"]
    assert jobs.inbox[0]["payload"]["review_command"] == "stale_head"


@pytest.mark.asyncio
async def test_review_command_over_budget_queues_nothing_and_says_so(monkeypatch) -> None:
    from neura.db.models.review import NewReviewJob

    monkeypatch.setenv("REVIEW_PER_PR_DAY_REVIEWS", "2")
    reviews = _RerunReviewRepo()
    router, jobs, _ = _router(fetch_pr=_fetch_pr, review_repo=reviews)
    for i in range(2):
        done = await jobs.enqueue(
            NewReviewJob(kind="review", repo=REPO, pr_number=1, head_sha=HEAD, dedupe_key=f"k{i}")
        )
        done.job["status"] = "failed"
    out = await _route(router, "issue_comment", _issue_comment("@platform review full"))
    assert [j["kind"] for j in out.jobs] == ["reply"] and reviews.calls == []
    assert jobs.inbox[0]["payload"]["review_command"] == "budget_pr_day"


@pytest.mark.asyncio
async def test_static_command_replies_do_not_use_up_the_sandbox_cap(monkeypatch) -> None:
    monkeypatch.setenv("REVIEW_PER_REPO_HOUR_SANDBOXES", "2")
    monkeypatch.setenv("REVIEW_PER_PR_DAY_REVIEWS", "50")
    router, jobs, _ = _router(fetch_pr=_fetch_pr, review_repo=_RerunReviewRepo())
    # Two refused commands from outsiders: each leaves a static reply job that ran.
    for d in ("o1", "o2"):
        await _route(
            router, "issue_comment", _issue_comment("@platform review", association="NONE"), d
        )
    for j in jobs.jobs:
        j["status"] = "succeeded"
    out = await _route(router, "issue_comment", _issue_comment("@platform review"), "d3")
    assert sorted(j["kind"] for j in out.jobs) == ["reply", "review"]
    assert jobs.inbox[-1]["payload"]["review_command"] == "queued"


@pytest.mark.asyncio
async def test_review_command_reply_names_the_head_the_command_acted_on(monkeypatch) -> None:
    from neura.db.models.review import NewReviewJob

    monkeypatch.setenv("REVIEW_PER_PR_DAY_REVIEWS", "1")
    router, jobs, _ = _router(fetch_pr=_fetch_pr)
    old = await jobs.enqueue(
        NewReviewJob(kind="review", repo=REPO, pr_number=1, head_sha="d" * 40, dedupe_key="k")
    )
    old.job["status"] = "failed"  # latest_head in the store now says "ddd...", GitHub says HEAD
    payload = _issue_comment("@platform review")
    payload["issue"]["pull_request"] = {"url": "x"}
    out = await _route(router, "issue_comment", payload)
    reply = next(j for j in out.jobs if j["kind"] == "reply")
    assert jobs.inbox[0]["payload"]["review_command"] == "budget_pr_day"
    assert reply["head_sha"] == HEAD


@pytest.mark.asyncio
async def test_review_command_from_an_outsider_is_noted_not_queued() -> None:
    async def fetch_pr(repo, n):
        return _pr()

    router, jobs, _ = _router(fetch_pr=fetch_pr)
    out = await _route(
        router, "issue_comment", _issue_comment("@platform review", association="NONE")
    )
    assert [j["kind"] for j in out.jobs] == ["reply"]
    assert jobs.inbox[0]["payload"]["review_command"] == "not_allowed"


@pytest.mark.asyncio
async def test_conversation_disabled_stores_but_queues_nothing() -> None:
    router, jobs, _ = _router()
    jobs.runs["r"] = {"head_sha": HEAD}
    jobs.settings[REPO] = ReviewRepoSettings(repo=REPO, conversation_enabled=False)
    out = await _route(router, "issue_comment", _issue_comment("@neura-review hi"))
    assert out.reason == "conversation_disabled" and jobs.jobs == []


@pytest.mark.asyncio
async def test_push_with_open_findings_queues_a_debounced_recheck() -> None:
    router, jobs, _ = _router()
    payload = {
        "action": "synchronize",
        "repository": _repo(),
        "pull_request": _pr(),
        "sender": {"login": "alice"},
        "before": "a" * 40,
        "after": HEAD,
    }
    out = await _route(router, "pull_request", payload)
    assert out.jobs == [] and jobs.inbox[0]["consumed_by"] == "review"
    jobs.findings.append({"id": "f1", "status": "open"})
    out = await _route(router, "pull_request", payload, "d2")
    [job] = out.jobs
    assert job["kind"] == "recheck" and job["dedupe_key"] == f"recheck:{REPO}#1@{HEAD}"
    assert job["not_before"] is not None


@pytest.mark.asyncio
async def test_pr_closed_cancels_jobs_and_rolls_the_session() -> None:
    router, jobs, sessions = _router()
    from neura.db.models.review import NewReviewJob

    await jobs.enqueue(
        NewReviewJob(kind="reply", repo=REPO, pr_number=1, head_sha=HEAD, dedupe_key="r")
    )
    payload = {
        "action": "closed",
        "repository": _repo(),
        "pull_request": _pr(),
        "sender": {"login": "alice"},
    }
    out = await _route(router, "pull_request", payload)
    assert out.cancelled == 1 and sessions.rolled == [(REPO, 1)]


@pytest.mark.asyncio
async def test_thread_resolution_is_a_status_event_only() -> None:
    router, jobs, _ = _router()
    jobs.findings.append({"id": "f1", "github_thread_id": "PRRT_9", "github_comment_id": 5})
    payload = {
        "action": "resolved",
        "repository": _repo(),
        "pull_request": _pr(),
        "thread": {"node_id": "PRRT_9", "comments": [{"id": 5}]},
        "sender": {"login": "alice"},
    }
    out = await _route(router, "pull_request_review_thread", payload)
    assert out.reason == "thread_resolved" and out.jobs == []
    assert jobs.inbox[0]["finding_id"] == "f1" and jobs.inbox[0]["consumed_by"] is None


@pytest.mark.asyncio
async def test_review_submitted_mentioning_us_queues_a_reply() -> None:
    router, jobs, _ = _router()
    payload = {
        "action": "submitted",
        "repository": _repo(),
        "pull_request": _pr(),
        "review": {
            "id": 3,
            "body": "@platform thoughts?",
            "state": "commented",
            "author_association": "MEMBER",
            "user": {"login": "carol"},
        },
    }
    out = await _route(router, "pull_request_review", payload)
    assert out.reason == "review_submitted" and len(out.jobs) == 1
    payload["review"]["body"] = "looks fine"
    assert (await _route(router, "pull_request_review", payload, "d2")).reason == ("review_ignored")


@pytest.mark.asyncio
async def test_router_never_raises() -> None:
    class Boom(FakeJobsRepo):
        async def insert_inbox(self, *a, **k):
            raise RuntimeError("db down")

    router = EventsRouter(jobs_repo=Boom(), parse_command=_parser)
    out = await router.route(
        "issue_comment", _issue_comment("@platform hi"), ALLOW, delivery_id="d"
    )
    assert out.reason == "route_error"


def test_helpers() -> None:
    assert is_ours("neura[bot]", "")
    assert command_to_json(_Cmd("explain", fingerprint=FP))["fingerprint"] == FP
    assert command_to_json(None) is None


def test_real_command_parser_when_installed() -> None:
    pytest.importorskip("neura_review.feedback.commands")
    from neura.reviews.events_router import default_command_parser

    parse = default_command_parser()
    assert command_to_json(parse("@platform rest"))["verb"] == "rest"


@pytest.mark.asyncio
async def test_issue_comment_on_a_fork_pr_queues_nothing() -> None:
    async def fetch_pr(repo, n):
        pr = _pr()
        pr["head"]["repo"] = {"full_name": "mallory/neura-review-e2e"}
        return pr

    router, jobs, _ = _router(fetch_pr=fetch_pr)
    out = await _route(router, "issue_comment", _issue_comment("@platform review full"))
    assert out.reason == "fork" and out.jobs == [] and jobs.jobs == []


@pytest.mark.asyncio
async def test_issue_comment_with_unknown_head_repo_queues_nothing() -> None:
    router, jobs, _ = _router()
    out = await _route(router, "issue_comment", _issue_comment("@neura-review hi"))
    assert out.reason == "fork" and jobs.jobs == []


def _comment_change(
    action: str,
    body: str = "edited text",
    comment_id: int = 12,
    updated_at: str = "2026-11-19T01:00:00Z",
):
    payload = _review_comment(body)
    payload["action"] = action
    payload["comment"]["id"] = comment_id
    payload["comment"]["updated_at"] = updated_at
    return payload


def _created(body: str, updated_at: str = "2026-11-19T00:00:00Z"):
    payload = _review_comment(body)
    payload["comment"]["updated_at"] = updated_at
    return payload


@pytest.mark.asyncio
async def test_edited_review_comment_updates_the_stored_body_without_a_job() -> None:
    router, jobs, _ = _router()
    await _route(router, "pull_request_review_comment", _created("fixed"))
    out = await _route(
        router, "pull_request_review_comment", _comment_change("edited", "not fixed"), "d2"
    )
    assert out.reason == "comment_edited"
    assert [r["body"] for r in jobs.inbox] == ["not fixed"]
    assert jobs.inbox[0]["payload"]["comment_edited"] is True
    assert jobs.jobs == []


@pytest.mark.asyncio
async def test_deleted_review_comment_drops_the_stored_body() -> None:
    router, jobs, _ = _router()
    await _route(router, "pull_request_review_comment", _created("ok"))
    out = await _route(router, "pull_request_review_comment", _comment_change("deleted"), "d2")
    assert out.reason == "comment_deleted"
    assert jobs.inbox[0]["body"] is None and jobs.jobs == []


@pytest.mark.asyncio
async def test_out_of_order_changes_never_revert_text_or_revive_a_deletion() -> None:
    router, jobs, _ = _router()
    await _route(router, "pull_request_review_comment", _created("v1"))
    newer = _comment_change("edited", "v3", updated_at="2026-11-19T03:00:00Z")
    older = _comment_change("edited", "v2", updated_at="2026-11-19T02:00:00Z")
    assert (
        await _route(router, "pull_request_review_comment", newer, "d2")
    ).reason == "comment_edited"
    stale = await _route(router, "pull_request_review_comment", older, "d3")
    assert stale.reason == "comment_change_stale" and jobs.inbox[0]["body"] == "v3"
    gone = _comment_change("deleted", "v3", updated_at="2026-11-19T03:00:00Z")
    await _route(router, "pull_request_review_comment", gone, "d4")
    late = await _route(router, "pull_request_review_comment", older, "d5")
    assert late.reason == "comment_change_stale" and jobs.inbox[0]["body"] is None


@pytest.mark.asyncio
async def test_a_change_before_its_created_event_is_kept_and_applied_when_it_lands() -> None:
    router, jobs, _ = _router()
    early = _comment_change("edited", "edited first", updated_at="2026-11-19T02:00:00Z")
    out = await _route(router, "pull_request_review_comment", early, "d1")
    assert out.reason == "comment_change_pending" and jobs.inbox == []
    await _route(router, "pull_request_review_comment", _created("original"), "d2")
    assert [r["body"] for r in jobs.inbox] == ["edited first"] and jobs.jobs == []
