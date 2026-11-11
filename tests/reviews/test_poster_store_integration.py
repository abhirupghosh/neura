"""``SqlPosterStore`` against a real Postgres at Alembic head (087 + 089 columns).

Set ``REVIEW_TEST_DATABASE_URL`` to run; skipped otherwise.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from urllib.parse import unquote, urlparse

import pytest
import pytest_asyncio

from neura.db.connection import DatabasePool
from neura.db.models.review import ReviewRepoSettings
from neura.db.repositories.review_jobs_repo import ReviewJobsRepository
from neura.db.repositories.review_repo import ReviewRepository
from neura.reviews.ingest import prepare_ingest
from neura.reviews.poster import SqlPosterStore
from neura.reviews.validation import validate_review
from tests.reviews.helpers import review_doc


async def test_incremental_drift_reuses_disputed_row_and_thread(db, repo_name) -> None:
    import copy

    from neura.reviews.poster import ReviewPoster
    from tests.reviews.helpers import finding
    from tests.reviews.poster_fakes import FakeGitHub

    repo = ReviewRepository(db)
    first_doc = review_doc(repo=repo_name, findings=[finding(0)])
    run, fs = prepare_ingest(first_doc)
    first = (await repo.ingest_run(run, fs)).run
    store = SqlPosterStore(repo)
    gh = FakeGitHub()
    poster = ReviewPoster(store, gh, env={})
    posted = await poster.publish_review(str(first["id"]))
    assert posted.inline_posted == 1
    original = (await store.list_findings(repo_name, first["pr_number"]))[0]
    await store._exec(
        "UPDATE review_findings SET status = 'disputed', disputed_by_human = TRUE "
        "WHERE id = %s::uuid",
        str(original["id"]),
    )

    changed = copy.deepcopy(first_doc["findings"][0])
    changed["anchor"]["existing_code"] += "\n# surrounding unchanged context"
    changed["anchor"]["end_line"] += 1
    changed["mechanism_key"] += "-still"
    next_doc = review_doc(
        repo=repo_name, run_id="incremental-2", head_sha="c" * 40, findings=[changed]
    )
    next_doc["mode"] = "incremental"
    validate_review(next_doc)
    run, fs = prepare_ingest(next_doc)
    second = await repo.ingest_run(run, fs)
    assert second.finding_counts == {"created": 0, "reseen": 0, "moved": 1, "reopened": 0}
    rows = await store.list_findings(repo_name, first["pr_number"])
    assert len(rows) == 1
    assert rows[0]["id"] == original["id"]
    assert rows[0]["status"] == "disputed" and rows[0]["disputed_by_human"]
    assert rows[0]["github_thread_id"] == original["github_thread_id"]
    assert rows[0]["last_seen_head_sha"] == "c" * 40
    # Raw validated input and its hash stay immutable; only the poster's view resolves identity.
    assert await repo.get_review_doc(str(second.run["id"])) == next_doc
    presentation = await store.get_run(str(second.run["id"]))
    assert presentation["review_doc"]["findings"][0]["fingerprint"] == original["fingerprint"]
    repost = await poster.publish_review(str(second.run["id"]))
    assert repost.inline_posted == 0 and repost.inline_skipped == 1
    assert len(gh.review_comments) == 1
    replay = await repo.ingest_run(run, fs)
    assert not replay.created


async def test_full_re_review_restating_a_posted_finding_does_not_repost(db, repo_name) -> None:
    """Live Nov 2026: same title at a new head, new mechanism key and anchor, full mode."""
    import copy

    from neura.reviews.poster import ReviewPoster
    from tests.reviews.helpers import finding
    from tests.reviews.poster_fakes import FakeGitHub

    repo = ReviewRepository(db)
    first_doc = review_doc(repo=repo_name, findings=[finding(0)])
    run, fs = prepare_ingest(first_doc)
    first = (await repo.ingest_run(run, fs)).run
    store = SqlPosterStore(repo)
    gh = FakeGitHub()
    poster = ReviewPoster(store, gh, env={})
    assert (await poster.publish_review(str(first["id"]))).inline_posted == 1
    original = (await store.list_findings(repo_name, first["pr_number"]))[0]

    restated = copy.deepcopy(first_doc["findings"][0])
    restated["mechanism_key"] = "worker-cache-setting-missing"
    restated["anchor"].update(
        start_line=70, end_line=71, existing_code="    cache = Redis.from_url(redis_url)\n"
    )
    next_doc = review_doc(repo=repo_name, run_id="full-2", head_sha="c" * 40, findings=[restated])
    assert next_doc["mode"] == "full"
    assert next_doc["findings"][0]["fingerprint"] != original["fingerprint"]
    validate_review(next_doc)
    run, fs = prepare_ingest(next_doc)
    second = await repo.ingest_run(run, fs)
    assert second.finding_counts == {"created": 0, "reseen": 0, "moved": 1, "reopened": 0}
    rows = await store.list_findings(repo_name, first["pr_number"])
    assert [r["id"] for r in rows] == [original["id"]]
    assert rows[0]["fingerprint"] == original["fingerprint"]
    assert rows[0]["last_seen_head_sha"] == "c" * 40
    presentation = await store.get_run(str(second.run["id"]))
    assert presentation["review_doc"]["findings"][0]["fingerprint"] == original["fingerprint"]
    repost = await poster.publish_review(str(second.run["id"]))
    assert repost.inline_posted == 0 and repost.inline_skipped == 1
    assert len(gh.review_comments) == 1


_DSN = os.environ.get("REVIEW_TEST_DATABASE_URL") or None

pytestmark = [
    pytest.mark.skipif(_DSN is None, reason="needs REVIEW_TEST_DATABASE_URL at Alembic head"),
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
        maxsize=4,
    )
    await pool.connect()
    try:
        yield pool
    finally:
        await pool.disconnect()


@pytest_asyncio.fixture
async def repo_name(db: DatabasePool) -> AsyncIterator[str]:
    name = f"abhirupghosh/poster-{uuid.uuid4().hex[:12]}"
    yield name
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        await conn.execute("DELETE FROM review_repo_settings WHERE repo = $1", name)
        await conn.execute("DELETE FROM review_findings WHERE repo = $1", name)
        await conn.execute("DELETE FROM review_runs WHERE repo = $1", name)


async def test_store_round_trips_posting_state(db, repo_name) -> None:
    repo = ReviewRepository(db)
    doc = review_doc(repo=repo_name)
    validate_review(doc)
    run_row, findings = prepare_ingest(doc, trigger="manual", ingested_by="t")
    run = (await repo.ingest_run(run_row, findings)).run
    store = SqlPosterStore(repo)

    got = await store.get_run(str(run["id"]))
    assert got is not None and got["repo"] == repo_name
    rows = await store.list_findings(repo_name, run["pr_number"])
    assert len(rows) == 2
    fid = str(rows[0]["id"])

    await store.mark_finding_posted(
        fid, comment_id=101, node_id="PRRC_1", thread_id=None, run_id=str(run["id"])
    )
    await store.set_finding_thread(fid, "PRRT_1")
    await store.mark_finding_posted(
        fid, comment_id=101, node_id="PRRC_1", thread_id=None, run_id=str(run["id"])
    )
    await store.mark_finding_resolved(fid, sha="c" * 40)
    row = await store.get_finding(fid)
    assert row is not None
    assert (row["github_comment_id"], row["github_review_comment_node_id"]) == (101, "PRRC_1")
    assert row["github_thread_id"] == "PRRT_1"  # a later post without a thread id keeps it
    assert row["posted_at"] is not None and row["resolved_by_bot_sha"] == "c" * 40

    await store.update_run_post(
        str(run["id"]),
        sticky_comment_id=7,
        check_run_id=8,
        github_review_id=9,
        post_error={"reason": "posting_disabled"},
    )
    got = await store.get_run(str(run["id"]))
    assert (got["sticky_comment_id"], got["check_run_id"], got["github_review_id"]) == (7, 8, 9)
    assert got["post_error"] == {"reason": "posting_disabled"}
    with pytest.raises(ValueError):
        await store.update_run_post(str(run["id"]), status="completed")


async def test_settings_default_on_and_follow_the_table(db, repo_name) -> None:
    store = SqlPosterStore(ReviewRepository(db))
    assert await store.posting_enabled(repo_name) is True
    assert await store.check_enabled(repo_name) is True
    await ReviewJobsRepository(db).upsert_settings(
        ReviewRepoSettings(repo=repo_name, posting_enabled=False)
    )
    assert await store.posting_enabled(repo_name) is False
    assert await store.check_enabled(repo_name) is True
