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
from typing import Any
from urllib.parse import unquote, urlparse

import asyncpg
import pytest
import pytest_asyncio

from neura.db.connection import DatabasePool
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
