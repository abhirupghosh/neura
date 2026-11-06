"""Dispute persistence and delivery idempotence against the proof's Postgres."""

from __future__ import annotations

import os
import uuid

import pytest

from neura.db.repositories.review_repo import ReviewRepository
from neura.reviews.ingest import prepare_ingest
from neura.reviews.status_bridge import PgFindingStatusStore, consume_inbox_event
from tests import test_review_repo_integration as repo_fixtures
from tests.reviews.helpers import review_doc

db = repo_fixtures.db
repo_name = repo_fixtures.repo_name

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("REVIEW_TEST_DATABASE_URL"), reason="needs proof Postgres"
    ),
    pytest.mark.asyncio,
]


async def test_dispute_delivery_replay_keeps_one_event_and_sticky_state(db, repo_name):
    repo = ReviewRepository(db)
    doc = review_doc(repo=repo_name)
    run, findings = prepare_ingest(doc)
    await repo.ingest_run(run, findings)
    original = (await repo.list_findings(repo=repo_name, pr_number=195))[0]
    inbox = {
        "id": str(uuid.uuid4()),
        "kind": "thread_reply",
        "finding_id": str(original["id"]),
        "actor_login": "author",
        "actor_association": "MEMBER",
        "actor_is_bot": False,
        "actor_is_pr_author": True,
        "body": "This is intentional, it is guarded upstream.",
    }
    store = PgFindingStatusStore(db)
    assert await consume_inbox_event(inbox, original, store) is not None
    await store._db.pool.execute(
        "UPDATE review_findings SET status = 'defended' WHERE id = $1::uuid", original["id"]
    )
    assert await consume_inbox_event(inbox, original, store) is None
    current = await store._db.pool.fetchrow(
        "SELECT status, disputed_by_human FROM review_findings WHERE id = $1::uuid", original["id"]
    )
    assert current["status"] == "defended" and current["disputed_by_human"]
    count = await store._db.pool.fetchval(
        "SELECT count(*) FROM review_finding_events WHERE finding_id = $1::uuid "
        "AND payload->>'inbox_id' = $2",
        original["id"],
        inbox["id"],
    )
    assert count == 1


async def test_dispute_uses_locked_current_status_instead_of_stale_worker_snapshot(db, repo_name):
    repo = ReviewRepository(db)
    run, findings = prepare_ingest(review_doc(repo=repo_name))
    await repo.ingest_run(run, findings)
    original = (await repo.list_findings(repo=repo_name, pr_number=195))[0]
    store = PgFindingStatusStore(db)
    await db.pool.execute(
        "UPDATE review_findings SET status = 'defended' WHERE id = $1::uuid", original["id"]
    )
    event = {
        "id": str(uuid.uuid4()),
        "kind": "thread_reply",
        "actor_login": "author",
        "actor_association": "MEMBER",
        "actor_is_bot": False,
        "actor_is_pr_author": True,
        "body": "This is intentional, it is guarded upstream.",
    }
    change = await consume_inbox_event(event, original, store)
    assert change is not None and change.from_status == "defended"
    current = await store.get_finding(str(original["id"]))
    assert current["status"] == "disputed" and current["disputed_by_human"]
