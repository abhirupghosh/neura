"""Host launcher API and queue (LIVE-CONTRACT A1) against Postgres at Alembic head.

Set ``REVIEW_TEST_DATABASE_URL`` to run; skipped otherwise.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace
from urllib.parse import unquote, urlparse

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from neura.db.connection import DatabasePool
from neura.db.repositories.review_launcher_repo import ReviewLauncherRepository
from neura.reviews.runner_bridge import LauncherRequestError, RemoteRunnerBridge
from neura.server import api_reviews_launcher
from neura.server.review_bot_auth import LAUNCHER_SCOPES, ReviewBotTokenRepository, mint_token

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
        maxsize=6,
    )
    await pool.connect()
    try:
        yield pool
    finally:
        await pool.disconnect()


@pytest_asyncio.fixture
async def repo_name(db: DatabasePool) -> AsyncIterator[str]:
    name = f"abhirupghosh/launch-{uuid.uuid4().hex[:12]}"
    yield name
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        await conn.execute("DELETE FROM review_launcher_requests WHERE repo = $1", name)
        await conn.execute("DELETE FROM user_api_tokens WHERE name LIKE $1", f"%{name}%")


@pytest_asyncio.fixture
async def client(db: DatabasePool, monkeypatch) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setattr(api_reviews_launcher, "POLL_STEP_S", 0.05)
    app = FastAPI()
    app.include_router(api_reviews_launcher.launcher_router)
    app.state.ctx = SimpleNamespace(db_pool=db)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as http:
        yield http


async def _token(db: DatabasePool, repo_name: str, scopes) -> dict[str, str]:
    token = mint_token("test")
    await ReviewBotTokenRepository(db).create(token, name=f"t {repo_name}", scopes=scopes)
    return {"Authorization": f"Bearer {token}"}


async def _drain(client, auth) -> None:
    """Earlier tests may leave pending rows of other repos; claim and fail them."""
    while True:
        r = await client.get("/api/reviews/launcher/next?wait=0", headers=auth)
        if r.status_code == 204:
            return
        rid = r.json()["request_id"]
        await client.post(
            f"/api/reviews/launcher/{rid}/result", json={"status": "failed"}, headers=auth
        )


async def test_auth_claim_heartbeat_result_and_stale_claims(db, repo_name, client) -> None:
    launcher = await _token(db, repo_name, LAUNCHER_SCOPES)
    ingest_only = await _token(db, repo_name, ("reviews:ingest",))
    assert (await client.get("/api/reviews/launcher/next?wait=0")).status_code == 401
    r = await client.get("/api/reviews/launcher/next?wait=0", headers=ingest_only)
    assert r.status_code == 403
    await _drain(client, launcher)

    repo = ReviewLauncherRepository(db)
    row = await repo.create(
        kind="review", repo=repo_name, pr_number=3, payload={"x": 1}, labels={"job": "j"}
    )
    r = await client.get("/api/reviews/launcher/next?wait=0", headers=launcher)
    assert r.status_code == 200
    body = r.json()
    rid = body["request_id"]
    assert rid.startswith(str(row["id"]) + ".")
    assert (body["kind"], body["repo"], body["payload"], body["labels"]) == (
        "review",
        repo_name,
        {"x": 1},
        {"job": "j"},
    )
    # nothing else pending: a short wait answers 204
    assert (
        await client.get("/api/reviews/launcher/next?wait=1", headers=launcher)
    ).status_code == 204

    hb = await client.post(f"/api/reviews/launcher/{rid}/heartbeat", headers=launcher)
    assert hb.json() == {"cancel": False}
    await repo.request_cancel(str(row["id"]))
    hb = await client.post(f"/api/reviews/launcher/{rid}/heartbeat", headers=launcher)
    assert hb.json() == {"cancel": True}

    stale = f"{row['id']}.{uuid.uuid4()}"
    bad = await client.post(
        f"/api/reviews/launcher/{stale}/result", json={"status": "failed"}, headers=launcher
    )
    assert bad.status_code == 409
    ok = await client.post(
        f"/api/reviews/launcher/{rid}/result",
        json={"status": "succeeded", "result": {"r": 2}},
        headers=launcher,
    )
    assert ok.status_code == 200
    replay = await client.post(
        f"/api/reviews/launcher/{rid}/result",
        json={"status": "succeeded", "result": {"r": 3}},
        headers=launcher,
    )
    assert replay.status_code == 409
    done = await repo.get(str(row["id"]))
    assert (done["status"], done["result"]) == ("succeeded", {"r": 2})
    gone = await client.post(f"/api/reviews/launcher/{rid}/heartbeat", headers=launcher)
    assert gone.status_code == 410


async def test_release_and_lease_expiry(db, repo_name, client) -> None:
    launcher = await _token(db, repo_name, LAUNCHER_SCOPES)
    await _drain(client, launcher)
    repo = ReviewLauncherRepository(db)
    row = await repo.create(kind="recheck", repo=repo_name, pr_number=1, payload={}, labels={})
    rid = (await client.get("/api/reviews/launcher/next?wait=0", headers=launcher)).json()[
        "request_id"
    ]
    rel = await client.post(
        f"/api/reviews/launcher/{rid}/release", json={"reason": "quota"}, headers=launcher
    )
    assert rel.status_code == 200
    again = await repo.claim("w", lease_seconds=1)
    assert again["id"] == row["id"] and again["attempts"] == 1  # release spent no attempt
    await asyncio.sleep(1.2)
    await repo.requeue_expired()
    third = await repo.claim("w", lease_seconds=1)
    assert third["attempts"] == 2
    await asyncio.sleep(1.2)
    await repo.requeue_expired()
    final = await repo.get(str(row["id"]))
    assert (final["status"], final["status_reason"]) == ("failed", "lease_expired")


async def test_remote_bridge_round_trip_through_the_queue(db, repo_name) -> None:
    repo = ReviewLauncherRepository(db)
    codec = (lambda obj: {"obj": "PAYLOAD"}, lambda payload, work: ("decoded", payload))
    bridge = RemoteRunnerBridge(launcher_repo=repo, poll_s=0.05, codec=codec)
    job = SimpleNamespace(
        repo=repo_name, pr_number=9, budgets=SimpleNamespace(time_s=60), job_id="x"
    )
    labels = {"job": "job-x", "repo": "r", "pr": "9", "evil": "no"}  # not a uuid: no FK row

    async def launcher_side() -> None:
        for _ in range(100):
            row = await repo.claim("fake")
            if row is not None and row["repo"] == repo_name:
                assert row["payload"] == {"obj": "PAYLOAD"} and "evil" not in row["labels"]
                await repo.complete(
                    str(row["id"]),
                    str(row["claim_token"]),
                    status="succeeded",
                    result={"answer": 42},
                    error=None,
                )
                return
            await asyncio.sleep(0.05)

    out, _ = await asyncio.gather(
        bridge._remote("recheck", job, repo=repo_name, pr_number=9, labels=labels),
        launcher_side(),
    )
    assert out == ("decoded", {"answer": 42})

    async def failing_side() -> None:
        for _ in range(100):
            row = await repo.claim("fake")
            if row is not None and row["repo"] == repo_name:
                await repo.complete(
                    str(row["id"]),
                    str(row["claim_token"]),
                    status="failed",
                    result=None,
                    error={"reason": "launcher_error"},
                )
                return
            await asyncio.sleep(0.05)

    with pytest.raises(LauncherRequestError, match="launcher_error"):
        await asyncio.gather(
            bridge._remote("recheck", job, repo=repo_name, pr_number=9, labels=labels),
            failing_side(),
        )


async def _raw_payload(db: DatabasePool, row_id: object) -> str:
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        return await conn.fetchval(
            "SELECT payload FROM review_launcher_requests WHERE id = $1", row_id
        )


async def _claim_ours(repo: ReviewLauncherRepository, repo_name: str, **kw) -> dict:
    for _ in range(50):
        row = await repo.claim("fake", **kw)
        if row is not None and row["repo"] == repo_name:
            return row
        if row is not None:  # an earlier test's leftover: finish it
            await repo.complete(
                str(row["id"]), str(row["claim_token"]), status="failed", result=None, error=None
            )
    raise AssertionError("no claimable row")


async def test_every_terminal_transition_prunes_the_payload(db, repo_name) -> None:
    repo = ReviewLauncherRepository(db)
    big = {"tar": "x" * 4096}
    pruned = '{"pruned": true}'

    async def make() -> dict:
        return await repo.create(kind="review", repo=repo_name, pr_number=5, payload=big, labels={})

    # completed (each terminal status), result kept
    for status in ("succeeded", "failed", "cancelled"):
        row = await make()
        claimed = await _claim_ours(repo, repo_name)
        assert claimed["id"] == row["id"] and claimed["payload"] == big
        assert await repo.complete(
            str(row["id"]),
            str(claimed["claim_token"]),
            status=status,
            result={"r": status},
            error=None,
        )
        assert await _raw_payload(db, row["id"]) == pruned
        assert (await repo.get(str(row["id"])))["result"] == {"r": status}

    # cancel of a pending request prunes; cancel of a claimed one waits for the end
    row = await make()
    await repo.request_cancel(str(row["id"]))
    assert (await repo.get(str(row["id"])))["status"] == "cancelled"
    assert await _raw_payload(db, row["id"]) == pruned

    row = await make()
    claimed = await _claim_ours(repo, repo_name)
    await repo.request_cancel(str(row["id"]))
    assert json.loads(await _raw_payload(db, row["id"])) == big
    # a release of a cancel-requested claim cancels it instead of stranding it
    assert await repo.release(str(row["id"]), str(claimed["claim_token"]), "quota")
    done = await repo.get(str(row["id"]))
    assert (done["status"], done["status_reason"]) == ("cancelled", "cancelled")
    assert await _raw_payload(db, row["id"]) == pruned

    # a plain release keeps the payload for the next claim
    row = await make()
    claimed = await _claim_ours(repo, repo_name)
    assert await repo.release(str(row["id"]), str(claimed["claim_token"]), "quota")
    assert (await repo.get(str(row["id"])))["status"] == "pending"
    assert json.loads(await _raw_payload(db, row["id"])) == big

    # lease expiry: requeued keeps it, the final expiry prunes it
    first = await _claim_ours(repo, repo_name, lease_seconds=1)
    assert first["id"] == row["id"]
    await asyncio.sleep(1.2)
    await repo.requeue_expired()
    assert (await repo.get(str(row["id"])))["status"] == "pending"
    assert json.loads(await _raw_payload(db, row["id"])) == big
    await _claim_ours(repo, repo_name, lease_seconds=1)
    await asyncio.sleep(1.2)
    await repo.requeue_expired()
    final = await repo.get(str(row["id"]))
    assert (final["status"], final["status_reason"]) == ("failed", "lease_expired")
    assert await _raw_payload(db, row["id"]) == pruned


async def test_migration_092_blanks_finished_rows_idempotently(db, repo_name) -> None:
    import importlib

    import sqlalchemy as sa

    migration = importlib.import_module("neura.db.migrations.versions.092_launcher_prune_payload")
    repo = ReviewLauncherRepository(db)
    assert db.pool is not None
    ids = {}
    for status in ("pending", "claimed", "succeeded", "failed", "cancelled"):
        row = await repo.create(
            kind="review", repo=repo_name, pr_number=6, payload={"s": status}, labels={}
        )
        ids[status] = row["id"]
        async with db.pool.acquire() as conn:  # rows from before the repository pruned
            await conn.execute(
                "UPDATE review_launcher_requests SET status = $2 WHERE id = $1",
                row["id"],
                status,
            )
    async with db.pool.acquire() as conn:
        await conn.execute(
            "UPDATE review_launcher_requests SET payload = '{\"pruned\":true}' WHERE id = $1",
            ids["failed"],
        )

    statements: list[object] = []
    migration_op = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        execute=statements.append,
    )
    original = migration.op
    migration.op = migration_op
    try:
        migration.upgrade()
    finally:
        migration.op = original

    from sqlalchemy.dialects import postgresql

    def render(s: object) -> str:
        if isinstance(s, str):
            return s
        return str(s.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))

    for _ in range(2):  # idempotent
        async with db.pool.acquire() as conn, conn.transaction():
            for s in statements:
                await conn.execute(render(s))
    assert isinstance(statements[-1], sa.TextClause)

    payloads = {s: await _raw_payload(db, rid) for s, rid in ids.items()}
    assert json.loads(payloads["pending"]) == {"s": "pending"}
    assert json.loads(payloads["claimed"]) == {"s": "claimed"}
    assert payloads["succeeded"] == payloads["cancelled"] == '{"pruned": true}'
    assert payloads["failed"] == '{"pruned":true}'  # already pruned: left alone
