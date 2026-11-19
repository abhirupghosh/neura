"""The review MCP against a live Postgres at Alembic head (migration ``098_review_mcp``).

Opt-in like ``tests/test_review_repo_integration.py``: set ``REVIEW_TEST_DATABASE_URL``; unset
(the CI default) and the module skips. Each test uses its own repository and user and deletes them.
"""

from __future__ import annotations

import json
import os
import secrets
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote, urlparse

import pytest
import pytest_asyncio

from neura.db.connection import DatabasePool
from neura.db.models.user_api_token import fingerprint_api_token, hash_api_token
from neura.db.repositories.review_jobs_repo import ReviewJobsRepository
from neura.db.repositories.review_repo import ReviewRepository
from neura.reviews.ingest import prepare_ingest
from neura.reviews.status_bridge import PgFindingStatusStore
from neura.reviews.validation import validate_review
from neura.reviews_mcp.auth import SCOPE_READ, ReviewsCaller, default_token_lookup
from neura.reviews_mcp.service import ReviewsService
from neura.reviews_mcp.store import ReviewMcpStore
from neura.server.api_reviews_panel import ReviewJobsReader
from neura.server.mcp_auth import SCOPE_KEY_CTX
from tests.reviews.helpers import golden_review, review_doc

_DSN = os.environ.get("REVIEW_TEST_DATABASE_URL") or None

pytestmark = [
    pytest.mark.skipif(_DSN is None, reason="set REVIEW_TEST_DATABASE_URL (Postgres at head)"),
    pytest.mark.asyncio,
]

HEAD = "a" * 40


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
        maxsize=6,
    )
    await pool.connect()
    try:
        yield pool
    finally:
        await pool.disconnect()


@pytest_asyncio.fixture
async def world(db: DatabasePool) -> AsyncIterator[SimpleNamespace]:
    repo_name = f"abhirupghosh/mcp-{uuid.uuid4().hex[:10]}"
    repo = repo_name.lower()
    user_id = str(uuid.uuid4())
    login = f"dev-{uuid.uuid4().hex[:6]}"
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO users (id, email, name, password_hash, role, is_active) "
            "VALUES ($1, $2, 'MCP Tester', 'x', 'viewer', true)",
            user_id,
            f"{user_id}@example.com",
        )
        await conn.execute(
            "INSERT INTO user_identity_links (user_id, provider, external_id, verified_at) "
            "VALUES ($1, 'github', $2, now())",
            user_id,
            login,
        )
    review_repo = ReviewRepository(db)
    doc = review_doc(repo=repo_name, head_sha=HEAD)
    validate_review(doc)
    run, findings = prepare_ingest(doc, trigger="manual")
    await review_repo.ingest_run(run, findings)
    async with db.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO github_prs (project_id, repo_full_name, pr_number, title, "
            "author_login, state, head_sha, head_branch, base_branch, updated_at_remote) "
            "VALUES (NULL, $1, 195, 'Make the parser total', 'someone-else', 'open', $2, "
            "'fix/parser', 'main', now())",
            repo_name,
            HEAD,
        )
        await conn.execute(
            "INSERT INTO review_inbox (delivery_id, kind, repo, pr_number, head_sha, actor_login, "
            "actor_association, actor_is_bot, actor_is_pr_author, body, payload) "
            "VALUES ($1, 'comment', $2, 195, $3, $4, 'MEMBER', false, false, 'hi', '{}'::jsonb)",
            f"d-{uuid.uuid4().hex}",
            repo,
            HEAD,
            login,
        )
    service = ReviewsService(
        review_repo=review_repo,
        jobs_reader=ReviewJobsReader(db),
        jobs_repo=ReviewJobsRepository(db),
        status_store=PgFindingStatusStore(db),
        store=ReviewMcpStore(db),
    )
    caller = ReviewsCaller(user_id=user_id, email="t@example.com", token_id="tok-pg")
    try:
        yield SimpleNamespace(
            db=db,
            repo=repo,
            repo_name=repo_name,
            user_id=user_id,
            login=login,
            service=service,
            caller=caller,
        )
    finally:
        async with db.pool.acquire() as conn:
            for table in ("review_mcp_feedback", "review_mcp_audit_log"):
                await conn.execute(f"DELETE FROM {table} WHERE user_id = $1", user_id)
            await conn.execute("DELETE FROM review_jobs WHERE repo = $1", repo)
            await conn.execute("DELETE FROM review_inbox WHERE repo = $1", repo)
            await conn.execute("DELETE FROM review_findings WHERE repo = $1", repo)
            await conn.execute("DELETE FROM review_runs WHERE repo = $1", repo)
            await conn.execute("DELETE FROM github_prs WHERE repo_full_name = $1", repo_name)
            await conn.execute("DELETE FROM user_identity_links WHERE user_id = $1", user_id)
            await conn.execute("DELETE FROM user_api_tokens WHERE user_id = $1", user_id)
            await conn.execute("DELETE FROM users WHERE id = $1", user_id)


async def _events(w: SimpleNamespace, fingerprint: str) -> list[dict[str, Any]]:
    async with w.db.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT e.event, e.actor, e.payload FROM review_finding_events e "
            "JOIN review_findings f ON f.id = e.finding_id WHERE f.repo = $1 "
            "AND f.fingerprint = $2 ORDER BY e.seq",
            w.repo,
            fingerprint,
        )
    return [dict(r) for r in rows]


async def test_reads_use_the_inbox_and_panel(world) -> None:
    w = world
    listed = await w.service.list_reviews(w.caller, repo=w.repo_name)
    [row] = listed["reviews"]
    assert row["pr_number"] == 195 and row["title"] == "Make the parser total"
    assert row["verdict"]["state"] in ("blocked", "ready")
    review = await w.service.get_review(w.caller, repo=w.repo_name, pr_number=195)
    assert review["verdict"]["state"] == row["verdict"]["state"]
    assert review["verdict"]["reason"] == row["verdict"]["reason"]
    fps = [f["fingerprint"] for f in review["findings"]]
    finding = await w.service.get_finding(
        w.caller, repo=w.repo_name, pr_number=195, fingerprint=fps[0]
    )
    assert finding["finding"]["fingerprint"] == fps[0]
    found = await w.service.search_findings(w.caller, repo=w.repo_name, path_glob="**")
    assert {f["fingerprint"] for f in found["findings"]} == set(fps)
    assert all(f["pr_title"] == "Make the parser total" for f in found["findings"])
    none = await w.service.search_findings(w.caller, repo=w.repo_name, query="zzzz-no-match")
    assert none["findings"] == []


async def test_actions_write_events_jobs_and_statuses(world) -> None:
    w = world
    review = await w.service.get_review(w.caller, repo=w.repo_name, pr_number=195)
    blocking = next((f for f in review["findings"] if f["blocking"]), None)
    advisory = next((f for f in review["findings"] if not f["blocking"]), None)
    target = blocking or advisory
    assert target is not None

    out = await w.service.set_finding_status(
        w.caller,
        repo=w.repo_name,
        pr_number=195,
        fingerprint=target["fingerprint"],
        status="fixed",
        reason="Guarded the empty payload case",
    )
    assert out["accepted"] and out["recheck"]["queued"] and out["status"] == "open"
    events = await _events(w, target["fingerprint"])
    assert events[-1]["event"] == "fix_claimed" and events[-1]["actor"] == w.login.lower()
    async with w.db.pool.acquire() as conn:
        job = await conn.fetchrow(
            "SELECT kind, head_sha, dedupe_key FROM review_jobs WHERE repo = $1", w.repo
        )
        status = await conn.fetchval(
            "SELECT status FROM review_findings WHERE repo = $1 AND fingerprint = $2",
            w.repo,
            target["fingerprint"],
        )
    assert (job["kind"], job["head_sha"]) == ("recheck", HEAD)
    assert status == "open"

    out = await w.service.set_finding_status(
        w.caller,
        repo=w.repo_name,
        pr_number=195,
        fingerprint=target["fingerprint"],
        status="wontfix",
        reason="Callers never pass an empty payload",
    )
    expected = "disputed" if target["blocking"] else "dismissed"
    assert out["accepted"] and out["status"] == expected
    events = await _events(w, target["fingerprint"])
    assert events[-1]["event"] == expected

    rated = await w.service.rate_finding(
        w.caller,
        repo=w.repo_name,
        pr_number=195,
        fingerprint=target["fingerprint"],
        rating="wrong",
        reason="The payload is validated upstream",
    )
    assert rated["recorded"] and rated["signal"]["kind"] == "not_helpful"
    assert (await _events(w, target["fingerprint"]))[-1]["event"] == "reaction"

    tool = await w.service.submit_feedback(
        w.caller, tool_name="get_review", problem="Wanted the diff hunk", severity="low"
    )
    assert tool["recorded"]
    rows, total = await w.service.store.list_feedback()
    mine = [r for r in rows if r["user_id"] == w.user_id]
    assert {r["kind"] for r in mine} == {"tool", "finding_rating"} and total >= 2


async def test_rereview_queues_a_command_review(world) -> None:
    w = world
    async with w.db.pool.acquire() as conn:
        await conn.execute(
            "UPDATE github_prs SET head_sha = $2 WHERE repo_full_name = $1", w.repo_name, "b" * 40
        )
    out = await w.service.request_rereview(
        w.caller, repo=w.repo_name, pr_number=195, reason="Pushed a follow-up commit"
    )
    assert out["queued"] is True and out["head_sha"] == "b" * 40
    async with w.db.pool.acquire() as conn:
        job = await conn.fetchrow(
            "SELECT kind, dedupe_key, run_id FROM review_jobs WHERE repo = $1", w.repo
        )
    assert job["kind"] == "review" and job["dedupe_key"].endswith(":command")
    assert job["run_id"] is not None


async def _status(w: SimpleNamespace, fingerprint: str) -> dict[str, Any]:
    async with w.db.pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT status, status_source, status_reason, blocking FROM review_findings "
            "WHERE repo = $1 AND fingerprint = $2",
            w.repo,
            fingerprint,
        )
    return dict(row)


async def _ingest_advisory_as_blocking(w: SimpleNamespace) -> None:
    """A later run at a new head that rates the golden advisory finding (index 1) blocking."""
    findings = golden_review()["findings"]
    findings[1].update(severity="P1", blocking=True)
    doc = review_doc(
        run_id="run-20261026-2", repo=w.repo_name, head_sha="c" * 40, findings=findings
    )
    validate_review(doc)
    run, rows = prepare_ingest(doc, trigger="manual")
    await ReviewRepository(w.db).ingest_run(run, rows)


async def test_agent_dismissal_lapses_when_the_finding_turns_blocking(world) -> None:
    w = world
    review = await w.service.get_review(w.caller, repo=w.repo_name, pr_number=195)
    advisory = next(f for f in review["findings"] if not f["blocking"])
    out = await w.service.set_finding_status(
        w.caller,
        repo=w.repo_name,
        pr_number=195,
        fingerprint=advisory["fingerprint"],
        status="wontfix",
        reason="Style nit, not worth the churn",
    )
    assert out["status"] == "dismissed"

    await _ingest_advisory_as_blocking(w)

    row = await _status(w, advisory["fingerprint"])
    assert (row["status"], row["status_source"], row["blocking"]) == (
        "disputed",
        "review_run",
        True,
    )
    assert "dismissal lapsed" in row["status_reason"]
    last = (await _events(w, advisory["fingerprint"]))[-1]
    payload = last["payload"] if isinstance(last["payload"], dict) else json.loads(last["payload"])
    assert last["event"] == "reopened"
    assert payload["previous_status"] == "dismissed"
    assert payload["status"] == "disputed" and payload["lapsed"] == "agent_dismissal"
    async with w.db.pool.acquire() as conn:
        await conn.execute(
            "UPDATE github_prs SET head_sha = $2 WHERE repo_full_name = $1", w.repo_name, "c" * 40
        )
    verdict = (await w.service.get_review(w.caller, repo=w.repo_name, pr_number=195))["verdict"]
    assert verdict["state"] == "blocked"


async def test_agent_dismissal_stays_when_the_rerun_is_still_advisory(world) -> None:
    w = world
    review = await w.service.get_review(w.caller, repo=w.repo_name, pr_number=195)
    advisory = next(f for f in review["findings"] if not f["blocking"])
    out = await w.service.set_finding_status(
        w.caller,
        repo=w.repo_name,
        pr_number=195,
        fingerprint=advisory["fingerprint"],
        status="wontfix",
        reason="Style nit, not worth the churn",
    )
    assert out["status"] == "dismissed"

    doc = review_doc(run_id="run-20261026-2", repo=w.repo_name, head_sha="c" * 40)
    validate_review(doc)
    run, rows = prepare_ingest(doc, trigger="manual")
    await ReviewRepository(w.db).ingest_run(run, rows)

    row = await _status(w, advisory["fingerprint"])
    assert (row["status"], row["blocking"]) == ("dismissed", False)
    assert (await _events(w, advisory["fingerprint"]))[-1]["event"] == "reseen"


async def test_human_dismissal_survives_a_blocking_rerun(world) -> None:
    from neura_review.feedback.events import Actor, ActorKind, Channel, DismissRequested

    from neura.reviews.status_bridge import bridge

    w = world
    review = await w.service.get_review(w.caller, repo=w.repo_name, pr_number=195)
    advisory = next(f for f in review["findings"] if not f["blocking"])
    human = Actor(login="maintainer", kind=ActorKind.HUMAN, has_write_access=True)
    event = DismissRequested(
        actor=human, reason="Known and accepted for now", channel=Channel.COMPANION_UI
    )
    change = await PgFindingStatusStore(w.db).apply_locked(
        advisory["id"], lambda row: bridge(row, event)
    )
    assert change is not None and change.to_status == "dismissed"

    await _ingest_advisory_as_blocking(w)

    row = await _status(w, advisory["fingerprint"])
    assert (row["status"], row["blocking"]) == ("dismissed", True)
    assert (await _events(w, advisory["fingerprint"]))[-1]["event"] == "reseen"


async def test_dispute_marks_the_finding_disputed(world) -> None:
    w = world
    review = await w.service.get_review(w.caller, repo=w.repo_name, pr_number=195)
    target = review["findings"][0]
    out = await w.service.set_finding_status(
        w.caller,
        repo=w.repo_name,
        pr_number=195,
        fingerprint=target["fingerprint"],
        status="dispute",
        reason="The caller validates the payload first",
    )
    assert out["accepted"] is True and out["status"] == "disputed"
    row = await _status(w, target["fingerprint"])
    assert (row["status"], row["status_source"]) == ("disputed", "companion_ui")
    last = (await _events(w, target["fingerprint"]))[-1]
    assert last["event"] == "disputed" and last["actor"] == w.login.lower()


async def test_audit_rows_and_counting(world) -> None:
    w = world
    store: ReviewMcpStore = w.service.store
    for queued in (True, False, True):
        await store.record_audit(
            user_id=w.user_id,
            token_id="tok",
            tool="request_rereview",
            repo=w.repo,
            pr_number=195,
            arguments={"reason": "x" * 10},
            result={"queued": queued, "at": datetime.now(UTC)},
            outcome="accepted" if queued else "refused",
        )
    since = datetime.now(UTC) - timedelta(minutes=5)
    n = await store.count_audit(
        tool="request_rereview", repo=w.repo, pr_number=195, since=since, result_flag="queued"
    )
    assert n == 2


async def test_token_lookup_reads_kind_and_scopes(world) -> None:
    w = world
    raw = f"neura_{secrets.token_urlsafe(24)}"
    async with w.db.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO user_api_tokens (id, user_id, name, token_hash, fingerprint, issued_at, "
            "created_at, kind, scopes) VALUES ($1, $2, 'mcp', $3, $4, now(), now(), 'user', $5)",
            str(uuid.uuid4()),
            w.user_id,
            hash_api_token(raw),
            fingerprint_api_token(raw),
            ["reviews:read"],
        )
    scope = {SCOPE_KEY_CTX: SimpleNamespace(db_pool=w.db)}
    caller = await default_token_lookup(scope, raw)
    assert caller is not None and caller.user_id == w.user_id
    assert caller.scopes == frozenset({SCOPE_READ})
    assert await default_token_lookup(scope, raw + "x") is None


async def test_overlapping_identical_ratings_record_one(world) -> None:
    import asyncio

    w = world
    review = await w.service.get_review(w.caller, repo=w.repo_name, pr_number=195)
    fp = review["findings"][0]["fingerprint"]
    results = await asyncio.gather(
        *(
            w.service.rate_finding(
                w.caller,
                repo=w.repo_name,
                pr_number=195,
                fingerprint=fp,
                rating="useful",
                reason="Checked the code",
            )
            for _ in range(4)
        )
    )
    assert sorted(r["recorded"] for r in results) == [False, False, False, True]
    async with w.db.pool.acquire() as conn:
        n = await conn.fetchval(
            "SELECT COUNT(*) FROM review_mcp_feedback WHERE user_id = $1 "
            "AND kind = 'finding_rating'",
            w.user_id,
        )
    assert n == 1
    assert [e["event"] for e in await _events(w, fp)].count("reaction") == 1


async def test_fix_claim_rechecks_the_head_intake_saw_after_the_cache(world) -> None:
    from neura.db.models.review import QueuedReviewRun

    w = world
    pushed = "b" * 40
    now = datetime.now(UTC)
    async with w.db.pool.acquire() as conn:
        await conn.execute(
            "UPDATE github_prs SET updated_at_remote = $2 WHERE repo_full_name = $1",
            w.repo_name,
            now - timedelta(minutes=10),
        )
    review_repo = w.service.review_repo
    # Intake saw the push to B (GitHub's updated_at, newer than the cache's).
    await review_repo.enqueue_queued_run(
        QueuedReviewRun(
            repo=w.repo,
            pr_number=195,
            head_sha=pushed,
            base_sha="c" * 40,
            trigger="synchronize",
            mode="incremental",
            github_pr_updated_at=now - timedelta(minutes=1),
        )
    )
    # Then an older review of A, running when B was pushed, finishes: a fresh run row for A
    # that is not an observation of the PR's head.
    late = review_doc(repo=w.repo_name, head_sha=HEAD, run_id="run-late", agent="claude")
    validate_review(late)
    run, findings = prepare_ingest(late, trigger="manual")
    await review_repo.ingest_run(run, findings)
    jobs = ReviewJobsRepository(w.db)
    assert await jobs.latest_head(w.repo, 195) == HEAD  # newest row overall
    seen = await jobs.latest_observed_head(w.repo, 195)
    assert seen is not None and seen[0] == pushed
    review = await w.service.get_review(w.caller, repo=w.repo_name, pr_number=195)
    out = await w.service.set_finding_status(
        w.caller,
        repo=w.repo_name,
        pr_number=195,
        fingerprint=review["findings"][0]["fingerprint"],
        status="fixed",
        reason="Guarded the empty payload case",
    )
    assert out["recheck"]["queued"] and out["recheck"]["head_sha"] == pushed


async def test_set_run_mode_only_queued_serializes_with_start_run(world) -> None:
    from neura.db.models.review import QueuedReviewRun

    w = world
    pushed = "d" * 40
    queued = await w.service.review_repo.enqueue_queued_run(
        QueuedReviewRun(
            repo=w.repo,
            pr_number=195,
            head_sha=pushed,
            base_sha="c" * 40,
            trigger="synchronize",
            mode="incremental",
        )
    )
    run_id = queued.run["id"]
    jobs = ReviewJobsRepository(w.db)
    assert await jobs.set_run_mode(run_id, "full", only_queued=True) is True
    assert await jobs.start_run(run_id) == "full"  # the worker runs the upgraded mode
    assert await jobs.start_run(run_id) is None  # already running
    assert await jobs.set_run_mode(run_id, "incremental", only_queued=True) is False


async def test_full_rereview_retry_after_the_incremental_review_posts(world) -> None:
    from neura.db.models.review import NewReviewJob, QueuedReviewRun

    w = world
    pushed = "e" * 40
    review_repo = w.service.review_repo
    now = datetime.now(UTC)
    queued = await review_repo.enqueue_queued_run(
        QueuedReviewRun(
            repo=w.repo,
            pr_number=195,
            head_sha=pushed,
            base_sha="c" * 40,
            trigger="synchronize",
            mode="incremental",
            github_pr_updated_at=now,
        )
    )
    jobs = ReviewJobsRepository(w.db)
    await jobs.enqueue(
        NewReviewJob(
            kind="review",
            repo=w.repo,
            pr_number=195,
            head_sha=pushed,
            run_id=queued.run["id"],
            dedupe_key=f"review:{w.repo}#195@{pushed}",
        )
    )
    assert await jobs.start_run(queued.run["id"]) == "incremental"
    args = {"repo": w.repo_name, "pr_number": 195, "reason": "Pushed a large refactor"}
    refused = await w.service.request_rereview(w.caller, mode="full", **args)
    assert (refused["queued"], refused["reason"]) == (False, "incremental_in_progress")
    # The incremental review posts: its ingest closes the queued row.
    async with w.db.pool.acquire() as conn:
        await conn.execute(
            "UPDATE review_jobs SET status = 'succeeded' WHERE repo = $1 AND head_sha = $2",
            w.repo,
            pushed,
        )
    done = review_doc(repo=w.repo_name, head_sha=pushed, run_id="run-inc")
    validate_review(done)
    run, findings = prepare_ingest(done, trigger="synchronize")
    await review_repo.ingest_run(run, findings)
    again = await w.service.request_rereview(w.caller, mode="full", **args)
    assert (again["queued"], again["created"], again["mode"]) == (True, True, "full")
    async with w.db.pool.acquire() as conn:
        mode = await conn.fetchval(
            "SELECT r.mode FROM review_jobs j JOIN review_runs r ON r.id = j.run_id "
            "WHERE j.id = $1",
            again["job_id"],
        )
    assert mode == "full"
