"""Live-Postgres tests for the review queue, inbox and sessions (migration 089).

Opt-in like ``tests/test_review_repo_integration.py``: set
``REVIEW_TEST_DATABASE_URL`` to a Postgres DSN at Alembic head.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote, urlparse

import pytest
import pytest_asyncio

from neura.db.connection import DatabasePool
from neura.db.models.review import (
    NewInboxEvent,
    NewReviewJob,
    NewReviewSession,
    QueuedReviewRun,
    ReviewRepoSettings,
)
from neura.db.repositories.review_jobs_repo import ReviewJobsRepository
from neura.db.repositories.review_repo import ReviewRepository
from neura.db.repositories.review_sessions_repo import ReviewSessionsRepository
from neura.reviews.dispatch import QueueReviewDispatcher, ReviewDispatchRequest

_DSN = os.environ.get("REVIEW_TEST_DATABASE_URL") or None

pytestmark = [
    pytest.mark.skipif(_DSN is None, reason="needs REVIEW_TEST_DATABASE_URL at Alembic head"),
    pytest.mark.asyncio,
]

H1, H2, BASE = "1" * 40, "2" * 40, "b" * 40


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
        maxsize=10,
    )
    await pool.connect()
    try:
        yield pool
    finally:
        await pool.disconnect()


@pytest_asyncio.fixture
async def repo_name(db: DatabasePool) -> AsyncIterator[str]:
    name = f"abhirupghosh/jobs-{uuid.uuid4().hex[:12]}"
    yield name
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        for table in ("review_jobs", "review_inbox", "review_sessions", "review_repo_settings"):
            await conn.execute(f"DELETE FROM {table} WHERE repo = $1", name)  # noqa: S608
        await conn.execute("DELETE FROM review_findings WHERE repo = $1", name)
        await conn.execute("DELETE FROM review_runs WHERE repo = $1", name)


def _job(repo: str, pr: int = 1, head: str = H1, key: str | None = None, **kw) -> NewReviewJob:
    return NewReviewJob(
        kind=kw.pop("kind", "review"),
        repo=repo,
        pr_number=pr,
        head_sha=head,
        dedupe_key=key or f"review:{repo}#{pr}@{head}",
        **kw,
    )


async def test_settings_default_and_upsert(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    assert (await jobs.get_settings(repo_name)).posting_enabled is True
    await jobs.upsert_settings(ReviewRepoSettings(repo=repo_name, posting_enabled=False))
    assert (await jobs.get_settings(repo_name)).posting_enabled is False


async def test_live_key_and_inbox_annotation(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    key = f"review:{repo_name}#1@{H1}:command"
    assert await jobs.has_live_key(key) is False
    first = await jobs.enqueue(_job(repo_name, key=key))
    assert await jobs.has_live_key(key) is True
    claimed = await jobs.claim("w1")
    assert claimed["id"] == first.job["id"] and await jobs.has_live_key(key) is True
    await jobs.finish(claimed["id"], "w1", "failed")
    assert await jobs.has_live_key(key) is False

    row, _ = await jobs.insert_inbox(
        NewInboxEvent(
            delivery_id=f"d-{uuid.uuid4().hex[:6]}",
            kind="command",
            repo=repo_name,
            pr_number=1,
            actor_login="a",
            actor_is_bot=False,
            actor_is_pr_author=True,
            payload={"x": 1},
            head_sha=H1,
        )
    )
    await jobs.annotate_inbox(row["id"], {"review_command": "budget_pr_day"})
    stored = await jobs.get_inbox(row["id"])
    assert stored["payload"] == {"x": 1, "review_command": "budget_pr_day"}


def _comment_event(repo_name: str, comment_id: int, **kw: Any) -> NewInboxEvent:
    base = dict(
        delivery_id=f"d-{uuid.uuid4().hex[:6]}",
        kind="comment",
        repo=repo_name,
        pr_number=1,
        actor_login="a",
        actor_is_bot=False,
        actor_is_pr_author=True,
        github_comment_id=comment_id,
        payload={"comment": {"id": comment_id, "updated_at": "2026-11-19T00:00:00Z"}},
    )
    return NewInboxEvent(**{**base, **kw})


async def test_overlapping_create_and_edit_never_strand_a_change(db, repo_name) -> None:
    from neura.db.repositories.review_jobs_repo import _lock_comment
    from neura.db.tenant_context import DEFAULT_TENANT_ID

    jobs = ReviewJobsRepository(db)
    edited_at = datetime(2026, 11, 19, 1, tzinfo=UTC)
    insert = (
        "INSERT INTO review_inbox (tenant_id, delivery_id, kind, repo, pr_number, "
        "github_comment_id, actor_login, actor_is_bot, actor_is_pr_author, body, payload, "
        "consumed_by) VALUES ($1, $2, 'comment', $3, 1, $4, 'a', false, true, $5, $6::jsonb, "
        "'ignored')"
    )
    assert db.pool is not None

    # The created event is still in its transaction when the edit arrives: the
    # edit waits for it, then applies to the stored row instead of going pending.
    async with db.pool.acquire() as conn:
        tr = conn.transaction()
        await tr.start()
        await _lock_comment(conn, DEFAULT_TENANT_ID, repo_name, 6161)
        await conn.execute(
            insert,
            DEFAULT_TENANT_ID,
            f"d-{uuid.uuid4().hex[:6]}",
            repo_name.lower(),
            6161,
            "original",
            '{"comment": {"updated_at": "2026-11-19T00:00:00Z"}}',
        )
        edit = asyncio.create_task(
            jobs.update_inbox_comment(
                repo_name,
                6161,
                "edited",
                updated_at=edited_at,
                pending=_comment_event(repo_name, 6161),
            )
        )
        await asyncio.sleep(0.5)
        assert not edit.done()
        await tr.commit()
    assert await edit == "changed"
    rows = [
        r for r in await jobs.recent_inbox(repo_name, 1, limit=20) if r["github_comment_id"] == 6161
    ]
    assert [r["body"] for r in rows] == ["edited"]

    # The edit is still storing its pending change when the created event
    # arrives: the insert waits for it, then applies it.
    async with db.pool.acquire() as conn:
        tr = conn.transaction()
        await tr.start()
        await _lock_comment(conn, DEFAULT_TENANT_ID, repo_name, 7171)
        change = {"body": "edited first", "updated_at": edited_at.isoformat()}
        await conn.execute(
            insert,
            DEFAULT_TENANT_ID,
            f"d-{uuid.uuid4().hex[:6]}",
            repo_name.lower(),
            7171,
            None,
            json.dumps({"pending_comment_change": change}),
        )
        create = asyncio.create_task(
            jobs.insert_inbox(_comment_event(repo_name, 7171, body="original"))
        )
        await asyncio.sleep(0.5)
        assert not create.done()
        await tr.commit()
    created, _ = await create
    assert created["body"] == "edited first"


async def test_comment_edits_and_deletions_update_stored_rows(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)

    def at(hour: int) -> datetime:
        return datetime(2026, 11, 19, hour, tzinfo=UTC)

    def event(comment_id: int, **kw: Any) -> NewInboxEvent:
        base = dict(
            delivery_id=f"d-{uuid.uuid4().hex[:6]}",
            kind="comment",
            repo=repo_name,
            pr_number=1,
            actor_login="a",
            actor_is_bot=False,
            actor_is_pr_author=True,
            github_comment_id=comment_id,
            payload={"comment": {"id": comment_id, "updated_at": "2026-11-19T00:00:00Z"}},
        )
        return NewInboxEvent(**{**base, **kw})

    row, _ = await jobs.insert_inbox(event(4242, body="v1"))
    up = jobs.update_inbox_comment
    assert await up(repo_name.upper(), 4242, "v3", updated_at=at(3)) == "changed"
    # A stale redelivery of an older edit does not revert the text.
    assert await up(repo_name, 4242, "v2", updated_at=at(2)) == "stale"
    stored = await jobs.get_inbox(row["id"])
    assert stored["body"] == "v3" and stored["payload"]["comment_edited"] is True
    # A deletion is final: a delayed edit that is not newer cannot bring it back.
    assert await up(repo_name, 4242, None, updated_at=at(3)) == "changed"
    assert await up(repo_name, 4242, "v2", updated_at=at(2)) == "stale"
    assert await up(repo_name, 4242, "v3", updated_at=at(3)) == "stale"
    stored = await jobs.get_inbox(row["id"])
    assert stored["body"] is None and stored["payload"]["comment_deleted"] is True
    # Only a strictly newer edit restores it.
    assert await up(repo_name, 4242, "v4", updated_at=at(4)) == "changed"
    assert (await jobs.get_inbox(row["id"]))["body"] == "v4"

    # A change that arrives before its created event waits for it.
    assert await up(repo_name, 5151, "early", updated_at=at(5), pending=event(5151)) == "pending"
    created, _ = await jobs.insert_inbox(event(5151, body="original"))
    assert created["body"] == "early"
    rows = await jobs.recent_inbox(repo_name, 1, limit=20)
    assert not [r for r in rows if r.get("github_comment_id") == 5151 and r["id"] != created["id"]]
    assert await up(repo_name, 9999, "x") == "pending"


async def test_run_job_lookup_and_static_replies_left_out_of_the_sandbox_count(
    db, repo_name
) -> None:
    jobs, reviews = ReviewJobsRepository(db), ReviewRepository(db)
    queued = await reviews.enqueue_queued_run(
        QueuedReviewRun(
            repo=repo_name,
            pr_number=1,
            head_sha=H1,
            base_sha=BASE,
            trigger="synchronize",
            mode="incremental",
        )
    )
    run_id = queued.run["id"]
    assert await jobs.has_live_run_job(run_id) is False
    first = await jobs.enqueue(_job(repo_name, run_id=run_id))
    assert await jobs.has_live_run_job(run_id) is True
    claimed = await jobs.claim("w1")
    await jobs.finish(claimed["id"], "w1", "failed")
    assert first.job["id"] == claimed["id"] and await jobs.has_live_run_job(run_id) is False

    since = datetime.now(UTC) - timedelta(hours=1)
    for verb, delivery in (("review", "static"), ("explain", "agent")):
        row, _ = await jobs.insert_inbox(
            NewInboxEvent(
                delivery_id=f"{delivery}-{uuid.uuid4().hex[:6]}",
                kind="command",
                repo=repo_name,
                pr_number=1,
                actor_login="a",
                actor_is_bot=False,
                actor_is_pr_author=False,
                payload={},
                head_sha=H1,
                command={"type": "command", "verb": verb},
            )
        )
        reply = await jobs.enqueue(
            _job(repo_name, kind="reply", key=f"reply:{row['id']}", inbox_id=row["id"])
        )
        got = await jobs.claim("w1")
        assert got["id"] == reply.job["id"]
        await jobs.finish(got["id"], "w1", "succeeded")
    everything = await jobs.count_jobs_since(since, repo=repo_name)
    sandboxes = await jobs.count_jobs_since(
        since, repo=repo_name, exclude_command_verbs={"review", "help"}
    )
    assert (everything, sandboxes) == (3, 2)  # the failed review, both replies; minus static


async def test_dedupe_among_live_jobs_only(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    first = await jobs.enqueue(_job(repo_name))
    again = await jobs.enqueue(_job(repo_name))
    assert first.created and not again.created and again.job["id"] == first.job["id"]
    claimed = await jobs.claim("w1")
    assert claimed["id"] == first.job["id"] and claimed["attempts"] == 1
    await jobs.finish(claimed["id"], "w1", "succeeded")
    assert (await jobs.enqueue(_job(repo_name))).created  # terminal frees the key


async def test_one_live_job_per_pr_under_concurrency(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    for i in range(4):
        await jobs.enqueue(_job(repo_name, key=f"k{i}-{repo_name}"))
    await jobs.enqueue(_job(repo_name, pr=2))
    results = await asyncio.gather(*(jobs.claim(f"w{i}") for i in range(6)))
    claimed = [r for r in results if r]
    assert sorted(r["pr_number"] for r in claimed) == [1, 2]


async def test_not_before_and_supersede(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    later = datetime.now(UTC) + timedelta(minutes=10)
    await jobs.enqueue(_job(repo_name, head=H1, not_before=later))
    assert await jobs.claim("w") is None
    gone = await jobs.supersede_pending(repo_name, 1, "review", keep_head=H2)
    assert [g["status"] for g in gone] == ["superseded"]


async def test_lease_expiry_requeues_then_fails(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    await jobs.enqueue(_job(repo_name, max_attempts=2))
    job = await jobs.claim("w1", lease_seconds=1)
    assert await jobs.mark_running(job["id"], "w1")
    await asyncio.sleep(1.2)
    assert await jobs.heartbeat(job["id"], "w1", lease_seconds=1)  # still ours: not yet requeued
    await asyncio.sleep(1.2)
    await jobs.requeue_expired()
    assert not await jobs.heartbeat(job["id"], "w1")
    job2 = await jobs.claim("w2", lease_seconds=1)
    assert job2["id"] == job["id"] and job2["attempts"] == 2
    assert await jobs.finish(job["id"], "w1", "succeeded") is None  # stale worker refused
    await asyncio.sleep(1.2)
    await jobs.requeue_expired()
    row = await jobs.get_job(job["id"])
    assert (row["status"], row["status_reason"]) == ("failed", "lease_expired")


async def test_cancel_and_counts(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    await jobs.enqueue(_job(repo_name))
    await jobs.enqueue(_job(repo_name, kind="reply", key=f"reply:{uuid.uuid4()}"))
    since = datetime.now(UTC) - timedelta(minutes=1)
    assert await jobs.count_jobs_since(since, repo=repo_name, started_only=False) == 2
    cancelled = await jobs.cancel_pr_jobs(repo_name, 1, "rest", kinds=["review"])
    assert [c["kind"] for c in cancelled] == ["review"]


async def test_inbox_redelivery_and_queue_dispatcher(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    reviews = ReviewRepository(db)
    event = NewInboxEvent(
        delivery_id="d-1",
        kind="push",
        repo=repo_name,
        pr_number=1,
        actor_login="a",
        actor_is_bot=False,
        actor_is_pr_author=True,
        payload={"x": 1},
        head_sha=H1,
    )
    row, created = await jobs.insert_inbox(event)
    row2, created2 = await jobs.insert_inbox(event)
    assert created and not created2 and row2["id"] == row["id"] and row["payload"] == {"x": 1}

    queued = await reviews.enqueue_queued_run(
        QueuedReviewRun(
            repo=repo_name,
            pr_number=1,
            head_sha=H1,
            base_sha=BASE,
            trigger="synchronize",
            mode="incremental",
        )
    )
    run_id = queued.run["id"]
    dispatcher = QueueReviewDispatcher(jobs)
    req = ReviewDispatchRequest(
        run_id=run_id,
        tenant_id="platform",
        repo=repo_name,
        pr_number=1,
        head_sha=H1,
        base_sha=BASE,
        trigger="synchronize",
        mode="incremental",
    )
    out = await dispatcher.dispatch(req)
    assert out.dispatched
    [job] = await jobs.list_jobs(repo_name, 1)
    assert job["not_before"] > datetime.now(UTC) + timedelta(minutes=9)
    assert (await dispatcher.dispatch(req)).reason == "job_deduplicated"
    await jobs.upsert_settings(
        ReviewRepoSettings(repo=repo_name, max_changed_lines=1, max_changed_files=1)
    )
    big = ReviewDispatchRequest(
        **{**req.__dict__, "head_sha": H2, "changed_lines": 99999, "changed_files": 1000}
    )
    q2 = await reviews.enqueue_queued_run(
        QueuedReviewRun(
            repo=repo_name,
            pr_number=1,
            head_sha=H2,
            base_sha=BASE,
            trigger="synchronize",
            mode="incremental",
        )
    )
    big = ReviewDispatchRequest(**{**big.__dict__, "run_id": q2.run["id"]})
    assert (await dispatcher.dispatch(big)).reason == "queued_for_worker"
    run = await jobs.get_run(q2.run["id"])
    assert (run["status"], run["status_reason"]) == ("queued", None)
    queued_jobs = await jobs.list_jobs(repo_name, 1)
    statuses = {j["head_sha"]: j["status"] for j in queued_jobs}
    assert statuses == {H1: "superseded", H2: "pending"}
    new_job = next(j for j in queued_jobs if j["head_sha"] == H2)
    assert new_job["not_before"] > datetime.now(UTC) + timedelta(minutes=9)
    assert await jobs.latest_head(repo_name, 1) == H2


async def test_sessions_one_active_and_advance(db, repo_name) -> None:
    sessions = ReviewSessionsRepository(db)
    s = NewReviewSession(
        repo=repo_name,
        pr_number=1,
        reviewer="claude",
        cli_session_id=str(uuid.uuid4()),
        head_sha=H1,
        archive_path="/x/0.tar.zst",
        archive_sha256="0" * 64,
    )
    first = await sessions.start(s)
    second = await sessions.start(s)
    assert (await sessions.active(repo_name, 1))["id"] == second["id"] != first["id"]
    assert await sessions.advance(
        second["id"],
        turn=1,
        head_sha=H2,
        archive_path="/x/1",
        archive_sha256="1" * 64,
        context_tokens=10,
    )
    assert not await sessions.advance(
        second["id"],
        turn=1,
        head_sha=H2,
        archive_path="/x/1",
        archive_sha256="1" * 64,
        context_tokens=10,
    )
    assert await sessions.roll_over_pr(repo_name, 1) == 1
    assert await sessions.active(repo_name, 1) is None


async def test_stacked_pr_queries(db, repo_name) -> None:
    """Stacked PRs (decisions 1, 3, 4): retarget, closed-PR lookups, live jobs (migration 094)."""
    jobs = ReviewJobsRepository(db)
    reviews = ReviewRepository(db)
    queued = await reviews.enqueue_queued_run(
        QueuedReviewRun(
            repo=repo_name,
            pr_number=2,
            head_sha=H1,
            base_sha=BASE,
            trigger="opened",
            mode="full",
        )
    )
    new_base = "d" * 40
    assert await jobs.retarget_runs(repo_name, 2, H1, new_base) == 1
    assert await jobs.retarget_runs(repo_name, 2, H1, new_base) == 0
    assert await jobs.retarget_runs(repo_name, 2, H2, BASE) == 0
    run = await jobs.get_run(queued.run["id"])
    assert run["base_sha"] == new_base
    assert db.pool is not None

    assert await jobs.latest_pr_closed(repo_name, 1) is None
    for delivery, merged in (("c-1", False), ("c-2", True)):
        await jobs.insert_inbox(
            NewInboxEvent(
                delivery_id=f"{delivery}-{uuid.uuid4().hex[:6]}",
                kind="pr_closed",
                repo=repo_name,
                pr_number=1,
                actor_login="a",
                actor_is_bot=False,
                actor_is_pr_author=True,
                head_sha=H2,
                payload={
                    "merged": merged,
                    "head_ref": "feat/parent",
                    "base_ref": "staging",
                    "head_repo": repo_name,
                },
            )
        )
        await asyncio.sleep(0.01)
    closed = await jobs.latest_pr_closed(repo_name, 1)
    assert closed is not None and closed["payload"]["merged"] is True
    parent = await jobs.closed_pr_for_branch(repo_name, "feat/parent")
    assert parent is not None and (parent["pr_number"], parent["head_sha"]) == (1, H2)
    assert await jobs.closed_pr_for_branch(repo_name, "feat/other") is None
    # A fork's PR (another head repo) and one closed before the cutoff never match.
    assert await jobs.closed_pr_for_branch(repo_name, "feat/parent", head_repo="x/fork") is None
    later = datetime.now(UTC) + timedelta(minutes=5)
    assert await jobs.closed_pr_for_branch(repo_name, "feat/parent", closed_after=later) is None

    assert not await jobs.has_live_job(repo_name, 2)
    await jobs.enqueue(_job(repo_name, pr=2))
    assert not await jobs.has_live_job(repo_name, 2)
    async with db.pool.acquire() as conn:
        await conn.execute(
            "UPDATE review_jobs SET status = 'running', claimed_by = 'w-1' WHERE repo = $1",
            repo_name,
        )
    assert await jobs.has_live_job(repo_name, 2)
    assert await jobs.has_live_job(repo_name, 2, kinds=("review",))
    assert not await jobs.has_live_job(repo_name, 2, kinds=("reply",))


async def test_parent_busy_and_the_parent_post_lock(db, repo_name) -> None:
    jobs = ReviewJobsRepository(db)
    reviews = ReviewRepository(db)
    assert not await jobs.parent_busy(repo_name, 4)
    await reviews.enqueue_queued_run(
        QueuedReviewRun(
            repo=repo_name,
            pr_number=4,
            head_sha=H1,
            base_sha=BASE,
            trigger="opened",
            mode="full",
        )
    )
    assert await jobs.parent_busy(repo_name, 4)  # a run waiting for its review
    assert not await jobs.parent_busy(repo_name, 5)
    await jobs.enqueue(_job(repo_name, pr=5, kind="reply", key="reply-5"))
    assert await jobs.parent_busy(repo_name, 5)  # a pending job
    assert not await jobs.parent_busy(repo_name, 5, kinds=("review",))  # not a review
    await jobs.enqueue(_job(repo_name, pr=5))
    assert await jobs.parent_busy(repo_name, 5, kinds=("review",))
    assert await jobs.parent_busy(repo_name, 4, kinds=("review",))  # the queued run counts

    order: list[str] = []

    async def post(name: str) -> None:
        async with jobs.parent_post_lock(repo_name, 4):
            order.append(f"{name}:in")
            await asyncio.sleep(0.05)
            order.append(f"{name}:out")

    await asyncio.gather(post("a"), post("b"))
    assert order in (["a:in", "a:out", "b:in", "b:out"], ["b:in", "b:out", "a:in", "a:out"])


async def test_carry_run_post_and_the_post_error_on_get_run(db, repo_name) -> None:
    from neura.reviews.ingest import prepare_ingest
    from tests.reviews.helpers import review_doc

    jobs = ReviewJobsRepository(db)
    reviews = ReviewRepository(db)
    ids = []
    for head in (H1, H2):
        run, findings = prepare_ingest(review_doc(head_sha=head, repo=repo_name, number=8))
        ids.append(str((await reviews.ingest_run(run, findings)).run["id"]))
    published, restack = ids
    assert not await jobs.carry_run_post(restack, published)  # the source was never posted
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        await conn.execute("UPDATE review_runs SET posted_at = now() WHERE id = $1", published)
    assert await jobs.carry_run_post(restack, published)
    assert not await jobs.carry_run_post(restack, published)  # already posted
    source, copy = await jobs.get_run(published), await jobs.get_run(restack)
    assert source and copy and copy["posted_at"] == source["posted_at"]
    await jobs.set_run_post_error(restack, {"reason": "cross_layer_repair_pending", "child": 9})
    run = await jobs.get_run(restack)
    assert run is not None and run["post_error"] == {
        "reason": "cross_layer_repair_pending",
        "child": 9,
    }


async def test_move_finding_anchor_shifts_lines_and_logs_moved(db, repo_name) -> None:
    from neura.reviews.ingest import prepare_ingest
    from tests.reviews.helpers import review_doc

    reviews = ReviewRepository(db)
    owner, name = repo_name.split("/")
    run, findings = prepare_ingest(review_doc(head_sha=H1, repo=f"{owner}/{name}", number=3))
    await reviews.ingest_run(run, findings)
    [row, *_] = await reviews.list_findings(repo=repo_name, pr_number=3)
    start, end = row["start_line"] + 2, row["end_line"] + 2
    assert await reviews.move_finding_anchor(
        row["id"], start_line=start, end_line=end, head_sha=H2, source="rebase"
    )
    assert not await reviews.move_finding_anchor(
        row["id"], start_line=start, end_line=end, head_sha=H2, source="rebase"
    )
    moved = next(
        f for f in await reviews.list_findings(repo=repo_name, pr_number=3) if f["id"] == row["id"]
    )
    assert (moved["start_line"], moved["end_line"], moved["last_seen_head_sha"]) == (start, end, H2)
    events = await reviews.list_finding_events([row["id"]])
    assert events[-1]["event"] == "moved" and events[-1]["payload"]["source"] == "rebase"


async def test_mark_findings_seen_advances_only_the_head(db, repo_name) -> None:
    from neura.reviews.ingest import prepare_ingest
    from tests.reviews.helpers import review_doc

    reviews = ReviewRepository(db)
    run, findings = prepare_ingest(review_doc(head_sha=H1, repo=repo_name, number=4))
    await reviews.ingest_run(run, findings)
    [row, *_] = await reviews.list_findings(repo=repo_name, pr_number=4)
    assert await reviews.mark_findings_seen([row["id"]], head_sha=H2) == 1
    assert await reviews.mark_findings_seen([row["id"]], head_sha=H2) == 0
    assert await reviews.mark_findings_seen([], head_sha=H2) == 0
    seen = next(
        f for f in await reviews.list_findings(repo=repo_name, pr_number=4) if f["id"] == row["id"]
    )
    assert seen["last_seen_head_sha"] == H2
    assert (seen["start_line"], seen["end_line"]) == (row["start_line"], row["end_line"])


async def test_retire_unposted_findings_closes_only_open_unposted_rows(db, repo_name) -> None:
    from neura.reviews.ingest import prepare_ingest
    from tests.reviews.helpers import review_doc

    reviews = ReviewRepository(db)
    run, findings = prepare_ingest(review_doc(head_sha=H1, repo=repo_name, number=8))
    await reviews.ingest_run(run, findings)
    rows = await reviews.list_findings(repo=repo_name, pr_number=8)
    posted, unposted = rows[0], rows[1]
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        await conn.execute(
            "UPDATE review_findings SET github_comment_id = 99 WHERE id = $1::uuid", posted["id"]
        )
    previous = {posted["fingerprint"]: None, unposted["fingerprint"]: None}
    retired = await reviews.retire_unposted_findings(
        repo_name, 8, previous, reason="cross_layer_unposted"
    )
    assert retired == 1
    by_id = {r["id"]: r for r in await reviews.list_findings(repo=repo_name, pr_number=8)}
    assert by_id[unposted["id"]]["status"] == "superseded"
    assert by_id[posted["id"]]["status"] == "open"
    async with db.pool.acquire() as conn:  # reopened by a retry that failed again
        await conn.execute(
            "UPDATE review_findings SET status = 'open' WHERE id = $1::uuid", unposted["id"]
        )
    retired = await reviews.retire_unposted_findings(
        repo_name, 8, {unposted["fingerprint"]: "withdrawn"}, reason="cross_layer_unposted"
    )
    assert retired == 1
    by_id = {r["id"]: r for r in await reviews.list_findings(repo=repo_name, pr_number=8)}
    assert by_id[unposted["id"]]["status"] == "withdrawn"


async def test_narrate_jobs_run_in_their_own_lane(db, repo_name) -> None:
    """A7.1: a live review does not hold back a narrate job, and a live narrate job holds back
    nothing; review, reply and recheck jobs still never run two at once for a PR."""
    jobs = ReviewJobsRepository(db)
    review = await jobs.enqueue(_job(repo_name))
    assert (await jobs.claim("w1"))["id"] == review.job["id"]
    narr = await jobs.enqueue(_job(repo_name, kind="narrate", key=f"narrate:{repo_name}#1@{H1}:r1"))
    second_review = await jobs.enqueue(_job(repo_name, head=H2))
    claimed = await jobs.claim("w2")
    assert claimed is not None and claimed["id"] == narr.job["id"]
    assert await jobs.claim("w3") is None  # the second review still waits for the first
    await jobs.finish(review.job["id"], "w1", "succeeded")
    # The narrate job is still claimed; it must not hold back the review.
    claimed = await jobs.claim("w3")
    assert claimed is not None and claimed["id"] == second_review.job["id"]
