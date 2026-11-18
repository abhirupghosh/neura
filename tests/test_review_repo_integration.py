"""Live-Postgres tests for :class:`ReviewRepository` (migration ``087_review_findings``).

Opt-in, like ``tests/test_github_pr_comment_mining_repo.py``: set
``REVIEW_TEST_DATABASE_URL`` to a Postgres DSN whose schema is at Alembic head.
Unset (the CI default) and the whole module skips.

    docker run -d --name neura-review-pg -e POSTGRES_USER=neura -e POSTGRES_PASSWORD=neura \\
        -e POSTGRES_DB=neura_test -p 127.0.0.1:55487:5432 pgvector/pgvector:pg16
    DATABASE_URL=postgresql+asyncpg://neura:<password>@127.0.0.1:55487/neura_test \\
        uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head
    REVIEW_TEST_DATABASE_URL=postgresql://neura:<password>@127.0.0.1:55487/neura_test \\
        uv run pytest tests/test_review_repo_integration.py

Every test works on its own randomly named repo and deletes it afterwards.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote, urlparse

import asyncpg
import pytest
import pytest_asyncio

from neura.db.connection import DatabasePool
from neura.db.models.review import QueuedReviewRun
from neura.db.repositories.review_repo import ReviewRepository, ReviewRunConflictError
from neura.reviews.fingerprint import fingerprint as compute_fingerprint
from neura.reviews.ingest import prepare_ingest
from neura.reviews.validation import validate_review
from tests.reviews.helpers import finding, review_doc

_DSN = os.environ.get("REVIEW_TEST_DATABASE_URL") or None

pytestmark = [
    pytest.mark.skipif(
        _DSN is None,
        reason="Review repository tests need a Postgres DSN at Alembic head "
        "(set REVIEW_TEST_DATABASE_URL).",
    ),
    pytest.mark.asyncio,
]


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
async def repo_name(db: DatabasePool) -> AsyncIterator[str]:
    name = f"abhirupghosh/review-{uuid.uuid4().hex[:12]}"
    yield name
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        await conn.execute("DELETE FROM review_findings WHERE repo = $1", name.lower())
        await conn.execute("DELETE FROM review_runs WHERE repo = $1", name.lower())


@pytest.fixture
def repo(db: DatabasePool) -> ReviewRepository:
    return ReviewRepository(db)


async def _ingest(repo: ReviewRepository, doc: dict[str, Any], **kwargs: Any):
    validate_review(doc)
    run, findings = prepare_ingest(doc, **kwargs)
    return await repo.ingest_run(run, findings)


async def _events(repo: ReviewRepository, repo_name: str) -> dict[str, list[dict[str, Any]]]:
    findings = await repo.list_findings(repo=repo_name, pr_number=195)
    events = await repo.list_finding_events([f["id"] for f in findings])
    by_fp: dict[str, list[dict[str, Any]]] = {}
    fp_by_id = {f["id"]: f["fingerprint"] for f in findings}
    for event in events:
        by_fp.setdefault(fp_by_id[event["finding_id"]], []).append(event)
    return by_fp


async def test_first_ingest_creates_run_findings_and_events(repo, repo_name) -> None:
    result = await _ingest(repo, review_doc(repo=repo_name), trigger="manual", ingested_by="u-1")
    assert result.created is True
    assert result.finding_counts == {"created": 2, "reseen": 0, "moved": 0, "reopened": 0}
    run = result.run
    assert run["repo"] == repo_name.lower() and run["runner"] == "codex" and run["attempt"] == 1
    assert run["coverage"][1] == {"path": "uv.lock", "status": "excluded", "reason": "lockfile"}
    assert (run["files_total"], run["files_reviewed"], run["findings_count"]) == (2, 1, 2)
    assert run["trigger"] == "manual" and run["ingested_by"] == "u-1"
    assert (await repo.get_review_doc(run["id"]))["run_id"] == "run-20261026-1"

    findings = await repo.list_findings(repo=repo_name.upper(), pr_number=195)
    assert [f["severity"] for f in findings] == ["P1", "P2"]
    assert all(f["first_run_id"] == f["last_run_id"] == run["id"] for f in findings)
    assert all(f["status"] == "open" for f in findings)
    assert findings[0]["evidence"][0]["kind"] == "code"
    events = await _events(repo, repo_name)
    assert [[(e["seq"], e["event"]) for e in evs] for evs in events.values()] == [
        [(0, "created")],
        [(0, "created")],
    ]


async def test_replay_is_a_no_op_and_a_changed_document_conflicts(repo, repo_name) -> None:
    doc = review_doc(repo=repo_name)
    first = await _ingest(repo, doc)
    replay = await _ingest(repo, review_doc(repo=repo_name))
    assert replay.created is False and replay.finding_counts == {}
    assert replay.run["id"] == first.run["id"]
    assert sum(len(v) for v in (await _events(repo, repo_name)).values()) == 2

    changed = review_doc(repo=repo_name)
    changed["summary"] = "a different review of the same head"
    with pytest.raises(ReviewRunConflictError) as excinfo:
        await _ingest(repo, changed)
    assert excinfo.value.existing_run_id == first.run["id"]

    retry = await _ingest(repo, changed, attempt=2)
    assert retry.created is True and retry.finding_counts["reseen"] == 2
    assert len(await repo.list_runs(repo=repo_name, pr_number=195)) == 2


async def test_later_runs_track_findings_by_fingerprint(repo, repo_name) -> None:
    first = await _ingest(repo, review_doc(repo=repo_name))
    moved = finding(0, start_line=60, end_line=60)  # same code, new lines
    same = finding(1)
    new = finding(0, path="apps/api/src/app/main.py")  # new path, new fingerprint
    second = await _ingest(
        repo,
        review_doc(repo=repo_name, run_id="run-2", head_sha="c" * 40, findings=[moved, same, new]),
    )
    assert second.finding_counts == {"created": 1, "reseen": 1, "moved": 1, "reopened": 0}

    findings = {
        f["fingerprint"]: f for f in await repo.list_findings(repo=repo_name, pr_number=195)
    }
    assert len(findings) == 3
    events = await _events(repo, repo_name)
    kinds = {fp: [(e["seq"], e["event"]) for e in evs] for fp, evs in events.items()}
    moved_fp = next(fp for fp, f in findings.items() if f["start_line"] == 60)
    assert kinds[moved_fp] == [(0, "created"), (1, "moved")]
    moved_event = events[moved_fp][1]
    assert moved_event["payload"]["previous_anchor"]["start_line"] == 41
    assert moved_event["run_id"] == second.run["id"]
    row = findings[moved_fp]
    assert row["first_run_id"] == first.run["id"] and row["last_run_id"] == second.run["id"]
    assert row["last_seen_head_sha"] == "c" * 40
    assert sorted(len(v) for v in kinds.values()) == [1, 2, 2]


async def test_last_ingested_run_wins_even_for_an_older_head(repo, repo_name) -> None:
    """Documented behaviour, not head ordering: a late retry of head A after head B
    moves the finding back to A, and the event log keeps both sightings."""
    await _ingest(repo, review_doc(repo=repo_name))  # head a, finding 0 at line 41
    moved = finding(0, start_line=60, end_line=60)
    await _ingest(
        repo,
        review_doc(repo=repo_name, run_id="run-2", head_sha="c" * 40, findings=[moved]),
    )
    retry = await _ingest(repo, review_doc(repo=repo_name), attempt=2)  # head a again, late

    rows = [
        f
        for f in await repo.list_findings(repo=repo_name, pr_number=195)
        if f["fingerprint"] == compute_fingerprint(moved)
    ]
    assert len(rows) == 1
    row = rows[0]
    assert row["last_run_id"] == retry.run["id"]
    assert row["last_seen_head_sha"] == "a" * 40
    assert row["start_line"] == 41
    events = (await _events(repo, repo_name))[row["fingerprint"]]
    assert [(e["event"], e["payload"]["head_sha"]) for e in events] == [
        ("created", "a" * 40),
        ("moved", "c" * 40),
        ("moved", "a" * 40),
    ]


async def test_machine_closed_findings_reopen_but_human_outcomes_stand(repo, repo_name, db) -> None:
    await _ingest(repo, review_doc(repo=repo_name))
    fixed_fp, dismissed_fp = (f["fingerprint"] for f in review_doc()["findings"])
    async with db.pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT set_config('app.current_tenant_id', 'platform', true)")
        await conn.execute(
            "UPDATE review_findings SET status = 'fixed', status_source = 'verifier_recheck' "
            "WHERE repo = $1 AND fingerprint = $2",
            repo_name.lower(),
            fixed_fp,
        )
        await conn.execute(
            "UPDATE review_findings SET status = 'dismissed', status_source = "
            "'maintainer_dismiss', status_reason = 'intended_behavior' "
            "WHERE repo = $1 AND fingerprint = $2",
            repo_name.lower(),
            dismissed_fp,
        )

    result = await _ingest(repo, review_doc(repo=repo_name, run_id="run-2", head_sha="d" * 40))
    assert result.finding_counts == {"created": 0, "reseen": 1, "moved": 0, "reopened": 1}
    rows = {f["fingerprint"]: f for f in await repo.list_findings(repo=repo_name, pr_number=195)}
    assert (rows[fixed_fp]["status"], rows[fixed_fp]["status_source"]) == ("open", "review_run")
    assert rows[dismissed_fp]["status"] == "dismissed"
    assert rows[dismissed_fp]["status_reason"] == "intended_behavior"
    reopened = (await _events(repo, repo_name))[fixed_fp][1]
    assert (reopened["event"], reopened["payload"]["previous_status"]) == ("reopened", "fixed")


async def test_events_are_append_only_and_survive_run_deletion(repo, repo_name, db) -> None:
    first = await _ingest(repo, review_doc(repo=repo_name))
    await _ingest(repo, review_doc(repo=repo_name, run_id="run-2", head_sha="e" * 40))
    async with db.pool.acquire() as conn:
        with pytest.raises(asyncpg.RestrictViolationError):
            await conn.execute(
                "UPDATE review_finding_events SET event = 'fixed' WHERE run_id = $1",
                uuid.UUID(first.run["id"]),
            )
        await conn.execute("DELETE FROM review_runs WHERE id = $1", uuid.UUID(first.run["id"]))

    findings = await repo.list_findings(repo=repo_name, pr_number=195)
    assert len(findings) == 2 and all(f["first_run_id"] is None for f in findings)
    for events in (await _events(repo, repo_name)).values():
        assert [e["seq"] for e in events] == [0, 1]
        assert events[0]["run_id"] is None
        assert events[0]["payload"]["external_run_id"] == "run-20261026-1"


async def test_concurrent_ingests_keep_event_sequences_gap_free(repo, repo_name) -> None:
    docs = [
        review_doc(repo=repo_name, run_id=f"run-{agent}", agent=agent)
        for agent in ("claude", "codex", "grok")
    ]
    results = await asyncio.gather(*(_ingest(repo, d) for d in docs))
    assert all(r.created for r in results)
    assert sorted(r.finding_counts["created"] for r in results) == [0, 0, 2]
    for events in (await _events(repo, repo_name)).values():
        assert [e["seq"] for e in events] == [0, 1, 2]
        assert [e["event"] for e in events] == ["created", "reseen", "reseen"]


async def test_concurrent_replays_create_one_run(repo, repo_name) -> None:
    results = await asyncio.gather(*(_ingest(repo, review_doc(repo=repo_name)) for _ in range(4)))
    assert sorted(r.created for r in results) == [False, False, False, True]
    assert len({r.run["id"] for r in results}) == 1
    assert len(await repo.list_runs(repo=repo_name, pr_number=195)) == 1


async def test_rows_are_invisible_to_other_tenants(repo, repo_name, db) -> None:
    """Forced RLS, checked as a non-superuser role (superusers bypass RLS)."""
    await _ingest(repo, review_doc(repo=repo_name))
    role = f"review_rls_probe_{uuid.uuid4().hex[:8]}"
    async with db.pool.acquire() as conn:
        try:
            await conn.execute(f"CREATE ROLE {role} NOLOGIN NOSUPERUSER NOBYPASSRLS")
        except asyncpg.InsufficientPrivilegeError:
            pytest.skip("test role cannot create roles")
        try:
            await conn.execute(
                f"GRANT SELECT ON review_runs, review_findings, review_finding_events TO {role}"
            )
            counts = {}
            for tenant in ("platform", "someone-else"):
                async with conn.transaction():
                    await conn.execute(f"SET LOCAL ROLE {role}")
                    await conn.execute(
                        "SELECT set_config('app.current_tenant_id', $1, true)", tenant
                    )
                    counts[tenant] = await conn.fetchval(
                        "SELECT count(*) FROM review_findings WHERE repo = $1", repo_name.lower()
                    )
            assert counts == {"platform": 2, "someone-else": 0}
        finally:
            await conn.execute(
                f"REVOKE ALL ON review_runs, review_findings, review_finding_events FROM {role}"
            )
            await conn.execute(f"DROP ROLE {role}")


# ------------------------------------------------------------- intake (088)


def _queued(repo_name: str, head: str = "a", **kwargs: Any) -> QueuedReviewRun:
    fields: dict[str, Any] = {
        "repo": repo_name,
        "pr_number": 195,
        "head_sha": head * 40,
        "base_sha": "b" * 40,
        "trigger": "synchronize",
        "mode": "incremental",
        "github_delivery_id": f"delivery-{head}",
        "github_installation_id": 42,
    }
    fields.update(kwargs)
    return QueuedReviewRun(**fields)


async def test_intake_queues_one_row_per_head(repo, repo_name) -> None:
    first = await repo.enqueue_queued_run(_queued(repo_name))
    assert first.created is True and first.superseded == 0
    row = first.run
    assert row["status"] == "queued" and row["runner"] is None and row["model"] is None
    assert row["repo"] == repo_name.lower() and row["trigger"] == "synchronize"
    assert row["github_delivery_id"] == "delivery-a" and row["github_installation_id"] == 42

    again = await repo.enqueue_queued_run(_queued(repo_name, github_delivery_id="redelivery"))
    assert again.created is False and again.reason == "already_queued"
    assert again.run["id"] == row["id"]
    assert len(await repo.list_runs(repo=repo_name, pr_number=195)) == 1


async def test_concurrent_intake_for_one_head_creates_one_row(repo, repo_name) -> None:
    results = await asyncio.gather(*(repo.enqueue_queued_run(_queued(repo_name)) for _ in range(5)))
    assert sum(r.created for r in results) == 1
    assert len(await repo.list_runs(repo=repo_name, pr_number=195)) == 1


async def test_newer_head_supersedes_the_older_queued_row(repo, repo_name) -> None:
    old = await repo.enqueue_queued_run(_queued(repo_name, head="a"))
    new = await repo.enqueue_queued_run(_queued(repo_name, head="c"))
    assert new.created is True and new.superseded == 1
    runs = {r["id"]: r for r in await repo.list_runs(repo=repo_name, pr_number=195)}
    assert runs[old.run["id"]]["status"] == "superseded"
    assert runs[old.run["id"]]["status_reason"] == "newer_head"
    assert runs[old.run["id"]]["superseded_by"] == new.run["id"]
    assert runs[new.run["id"]]["status"] == "queued"


async def test_ingest_fulfils_the_queued_row_and_inherits_its_trigger(repo, repo_name) -> None:
    queued = await repo.enqueue_queued_run(_queued(repo_name))
    ingested = await _ingest(repo, review_doc(repo=repo_name))
    assert ingested.created is True
    assert ingested.run["trigger"] == "synchronize"
    runs = {r["id"]: r for r in await repo.list_runs(repo=repo_name, pr_number=195)}
    placeholder = runs[queued.run["id"]]
    assert placeholder["status"] == "superseded" and placeholder["status_reason"] == "fulfilled"
    assert placeholder["superseded_by"] == ingested.run["id"]

    # An ingest that names its own trigger keeps it.
    await repo.enqueue_queued_run(_queued(repo_name, head="c"))
    explicit = await _ingest(
        repo, review_doc(repo=repo_name, head_sha="c" * 40, run_id="run-2"), trigger="manual"
    )
    assert explicit.run["trigger"] == "manual"


async def test_intake_after_a_review_does_not_requeue(repo, repo_name) -> None:
    ingested = await _ingest(repo, review_doc(repo=repo_name))
    late = await repo.enqueue_queued_run(_queued(repo_name))
    assert late.created is False and late.reason == "already_reviewed"
    assert late.run["id"] == ingested.run["id"]
    assert len(await repo.list_runs(repo=repo_name, pr_number=195)) == 1


async def test_rerun_queues_a_reviewed_head_again_until_it_is_pending(repo, repo_name) -> None:
    ingested = await _ingest(repo, review_doc(repo=repo_name))
    command = _queued(repo_name, trigger="comment_command", mode="full", github_delivery_id="c1")
    again = await repo.enqueue_queued_run(command, rerun=True)
    assert again.created is True and again.run["id"] != ingested.run["id"]
    assert again.run["status"] == "queued"
    twice = await repo.enqueue_queued_run(command, rerun=True)
    assert twice.created is False and twice.reason == "already_queued"
    assert twice.run["id"] == again.run["id"]
    # The automatic path still treats the head as reviewed.
    late = await repo.enqueue_queued_run(_queued(repo_name))
    assert late.created is False and late.reason == "already_reviewed"


async def test_dispatch_outcome_only_touches_a_still_queued_row(repo, repo_name) -> None:
    queued = await repo.enqueue_queued_run(_queued(repo_name))
    assert await repo.record_dispatch_outcome(queued.run["id"], "dispatch_disabled") is True
    [row] = await repo.list_runs(repo=repo_name, pr_number=195)
    assert row["status"] == "queued" and row["status_reason"] == "dispatch_disabled"

    await _ingest(repo, review_doc(repo=repo_name))
    assert await repo.record_dispatch_outcome(queued.run["id"], "late") is False
    runs = {r["id"]: r for r in await repo.list_runs(repo=repo_name, pr_number=195)}
    assert runs[queued.run["id"]]["status_reason"] == "fulfilled"


async def test_document_constraint_rejects_a_completed_run_without_a_document(
    db, repo_name
) -> None:
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO review_runs (repo, pr_number, head_sha, base_sha, mode, status) "
                "VALUES ($1, 195, $2, $3, 'full', 'completed')",
                repo_name.lower(),
                "a" * 40,
                "b" * 40,
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO review_runs (repo, pr_number, head_sha, base_sha, mode, status, "
                "runner) VALUES ($1, 195, $2, $3, 'full', 'queued', 'codex')",
                repo_name.lower(),
                "a" * 40,
                "b" * 40,
            )


def _at(minute: int) -> datetime:
    return datetime(2026, 10, 30, 12, minute, tzinfo=UTC)


async def test_a_late_older_head_does_not_supersede_the_newer_one(repo, repo_name) -> None:
    newer = await repo.enqueue_queued_run(_queued(repo_name, head="c", github_pr_updated_at=_at(5)))
    late = await repo.enqueue_queued_run(_queued(repo_name, head="a", github_pr_updated_at=_at(1)))
    assert late.created is False and late.reason == "stale_head"
    assert late.run["id"] == newer.run["id"]
    [row] = await repo.list_runs(repo=repo_name, pr_number=195)
    assert row["id"] == newer.run["id"] and row["status"] == "queued"


async def test_a_redelivered_older_head_is_refused(repo, repo_name) -> None:
    old = _queued(repo_name, head="a", github_pr_updated_at=_at(1))
    await repo.enqueue_queued_run(old)
    newer = await repo.enqueue_queued_run(_queued(repo_name, head="c", github_pr_updated_at=_at(5)))
    assert newer.superseded == 1
    again = await repo.enqueue_queued_run(old)
    assert again.created is False and again.reason == "stale_head"
    # Without timestamps the superseded row itself marks the head as stale.
    untimed = await repo.enqueue_queued_run(_queued(repo_name, head="a"))
    assert untimed.created is False and untimed.reason == "stale_head"
    runs = {r["id"]: r for r in await repo.list_runs(repo=repo_name, pr_number=195)}
    assert runs[newer.run["id"]]["status"] == "queued"


async def test_a_command_respects_a_newer_head_but_not_its_own_stale_row(repo, repo_name) -> None:
    await repo.enqueue_queued_run(_queued(repo_name, head="a", github_pr_updated_at=_at(1)))
    newer = await repo.enqueue_queued_run(_queued(repo_name, head="c", github_pr_updated_at=_at(5)))
    # A lagging PR read (old head, old timestamp): the newer head's run stays queued.
    lagging = _queued(repo_name, head="a", trigger="comment_command", github_pr_updated_at=_at(2))
    refused = await repo.enqueue_queued_run(lagging, rerun=True)
    assert refused.created is False and refused.reason == "stale_head"
    runs = {r["id"]: r for r in await repo.list_runs(repo=repo_name, pr_number=195)}
    assert runs[newer.run["id"]]["status"] == "queued"
    # Untimed (no PR read): queued, and it leaves the newer head's row alone.
    untimed = await repo.enqueue_queued_run(_queued(repo_name, head="a"), rerun=True)
    assert untimed.created is True
    runs = {r["id"]: r for r in await repo.list_runs(repo=repo_name, pr_number=195)}
    assert runs[newer.run["id"]]["status"] == "queued"


async def test_a_command_after_a_push_back_queues_and_supersedes(repo, repo_name) -> None:
    await repo.enqueue_queued_run(_queued(repo_name, head="a", github_pr_updated_at=_at(1)))
    newer = await repo.enqueue_queued_run(_queued(repo_name, head="c", github_pr_updated_at=_at(5)))
    pushed_back = _queued(
        repo_name, head="a", trigger="comment_command", github_pr_updated_at=_at(9)
    )
    command = await repo.enqueue_queued_run(pushed_back, rerun=True)
    assert command.created is True and command.run["head_sha"] == "a" * 40
    runs = {r["id"]: r for r in await repo.list_runs(repo=repo_name, pr_number=195)}
    assert runs[newer.run["id"]]["status"] == "superseded"


async def test_a_command_leaves_an_unstamped_row_of_another_head_alone(repo, repo_name) -> None:
    # The newer head's row carries no updated_at (e.g. queued by a path without one).
    newer = await repo.enqueue_queued_run(_queued(repo_name, head="c"))
    lagging = _queued(repo_name, head="a", trigger="comment_command", github_pr_updated_at=_at(2))
    command = await repo.enqueue_queued_run(lagging, rerun=True)
    assert command.created is True and command.superseded == 0
    runs = {r["id"]: r for r in await repo.list_runs(repo=repo_name, pr_number=195)}
    assert runs[newer.run["id"]]["status"] == "queued"


async def test_set_run_mode_only_changes_a_pending_row(db, repo, repo_name) -> None:
    from neura.db.repositories.review_jobs_repo import ReviewJobsRepository

    jobs = ReviewJobsRepository(db)
    pending = await repo.enqueue_queued_run(_queued(repo_name))
    assert await jobs.set_run_mode(pending.run["id"], "full") is True
    [row] = await repo.list_runs(repo=repo_name, pr_number=195)
    assert row["mode"] == "full"
    ingested = await _ingest(repo, review_doc(repo=repo_name))
    assert await jobs.set_run_mode(ingested.run["id"], "incremental") is False


async def test_a_command_returns_the_pending_row_queued_or_running(db, repo, repo_name) -> None:
    webhook = await repo.enqueue_queued_run(_queued(repo_name))
    command = _queued(repo_name, trigger="comment_command", mode="full", github_delivery_id="c")
    for status in ("queued", "running"):
        assert db.pool is not None
        async with db.pool.acquire() as conn:
            await conn.execute(
                "UPDATE review_runs SET status = $1 WHERE id = $2::uuid", status, webhook.run["id"]
            )
        again = await repo.enqueue_queued_run(command, rerun=True)
        assert again.created is False and again.reason == "already_queued"
        assert again.run["id"] == webhook.run["id"] and again.run["mode"] == "incremental"


async def test_a_head_pushed_again_later_is_queued_afresh(repo, repo_name) -> None:
    await repo.enqueue_queued_run(_queued(repo_name, head="a", github_pr_updated_at=_at(1)))
    await repo.enqueue_queued_run(_queued(repo_name, head="c", github_pr_updated_at=_at(5)))
    back = await repo.enqueue_queued_run(_queued(repo_name, head="a", github_pr_updated_at=_at(9)))
    assert back.created is True and back.superseded == 1


async def test_a_running_row_is_not_superseded(db, repo, repo_name) -> None:
    running = await repo.enqueue_queued_run(_queued(repo_name, head="a"))
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        await conn.execute(
            "UPDATE review_runs SET status = 'running' WHERE id = $1::uuid", running.run["id"]
        )
    newer = await repo.enqueue_queued_run(_queued(repo_name, head="c"))
    assert newer.created is True and newer.superseded == 0
    runs = {r["id"]: r for r in await repo.list_runs(repo=repo_name, pr_number=195)}
    assert runs[running.run["id"]]["status"] == "running"


async def test_concurrent_intake_and_ingest_leave_no_queued_row_on_a_reviewed_head(
    repo, repo_name
) -> None:
    for _ in range(5):
        await asyncio.gather(
            repo.enqueue_queued_run(_queued(repo_name)),
            _ingest(repo, review_doc(repo=repo_name)),
        )
    runs = await repo.list_runs(repo=repo_name, pr_number=195)
    assert [r for r in runs if r["status"] == "queued"] == []


async def test_a_timestamp_tie_supersedes_neither_head(repo, repo_name) -> None:
    newer = await repo.enqueue_queued_run(_queued(repo_name, head="c", github_pr_updated_at=_at(5)))
    tied = await repo.enqueue_queued_run(_queued(repo_name, head="a", github_pr_updated_at=_at(5)))
    assert tied.created is True and tied.superseded == 0
    runs = {r["id"]: r for r in await repo.list_runs(repo=repo_name, pr_number=195)}
    assert runs[newer.run["id"]]["status"] == "queued"
