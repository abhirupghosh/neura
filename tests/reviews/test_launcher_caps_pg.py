"""The A5 capability gate against a real Postgres (neura-review LIVE-CONTRACT A5).

Set ``REVIEW_PG_SUPERUSER_DSN`` (a throwaway server; this test creates and drops its own database)
to run; skipped otherwise. Alembic head is not required: the SQL of migrations 090 and 096 is
captured from their ``upgrade()`` and applied to a fresh database (090's foreign key to
``review_jobs`` dropped), and the repository then runs as a non-superuser role, so forced row-level
security and the tenant policy are exercised.

Covers: the claim filter on ``requires`` (a launcher without the capability skips the row, a
capable one claims it), the caps recorded on a claim, presence recorded on an idle poll (bootstrap
with only flagged-repository traffic), a rollback (the capable launcher's row overwritten with no
caps), a heartbeat keeping a busy launcher fresh, and a stale launcher counting as unknown.
"""

from __future__ import annotations

import importlib.util
import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import asyncpg
import pytest
import pytest_asyncio

from neura.db.repositories.review_launcher_repo import ReviewLauncherRepository
from neura.reviews import wire_mirror as wm
from neura.server import api_reviews_launcher as api

_DSN = os.environ.get("REVIEW_PG_SUPERUSER_DSN") or None
VERSIONS = Path(__file__).resolve().parents[2] / "src/neura/db/migrations/versions"

pytestmark = [
    pytest.mark.skipif(_DSN is None, reason="needs REVIEW_PG_SUPERUSER_DSN (throwaway server)"),
    pytest.mark.asyncio,
]


def _migration_sql(name: str) -> list[str]:
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    statements: list[str] = []
    module.op = SimpleNamespace(
        execute=lambda sql: statements.append(str(sql)),
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
    )
    module.upgrade()
    return [s.replace("REFERENCES review_jobs(id) ON DELETE SET NULL", "") for s in statements]


class _Pool:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool


@pytest_asyncio.fixture
async def repo() -> AsyncIterator[ReviewLauncherRepository]:
    assert _DSN is not None
    db = f"a5_caps_{uuid.uuid4().hex[:10]}"
    admin = await asyncpg.connect(_DSN)
    await admin.execute(f"CREATE DATABASE {db}")
    url = urlparse(_DSN)
    target = url._replace(path=f"/{db}").geturl()
    setup = await asyncpg.connect(target)
    role = f"app_{uuid.uuid4().hex[:8]}"
    try:
        for name in ("090_review_launcher", "096_review_launcher_presence"):
            for sql in _migration_sql(name):
                if sql.strip().upper().startswith("SET LOCAL"):
                    continue
                await setup.execute(sql)
        await setup.execute(f"CREATE ROLE {role} LOGIN PASSWORD 'x' NOSUPERUSER NOBYPASSRLS")
        await setup.execute(f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {role}")
        app_dsn = url._replace(
            netloc=f"{role}:x@{url.hostname}:{url.port or 5432}", path=f"/{db}"
        ).geturl()
        pool = await asyncpg.create_pool(app_dsn, min_size=1, max_size=4)
        try:
            yield ReviewLauncherRepository(_Pool(pool))
        finally:
            await pool.close()
    finally:
        await setup.close()
        await admin.execute(f"DROP DATABASE IF EXISTS {db} WITH (FORCE)")
        await admin.execute(f"DROP ROLE IF EXISTS {role}")
        await admin.close()


async def _create(repo: ReviewLauncherRepository, *, shallow: bool) -> str:
    labels = {"repo": "o/r", "pr": "1"}
    if shallow:
        labels["requires"] = wm.SHALLOW_MIRROR_CAP
    row = await repo.create(kind="review", repo="o/r", pr_number=1, payload={"p": 1}, labels=labels)
    return str(row["id"])


async def _age(repo: ReviewLauncherRepository, launcher: str, seconds: int) -> None:
    async with repo._scoped("platform") as conn:
        await conn.execute(
            "UPDATE review_launcher_presence SET last_seen_at = now() - make_interval(secs => $2) "
            "WHERE launcher = $1",
            launcher,
            float(seconds),
        )


async def test_claim_skips_a_shallow_request_for_a_launcher_without_the_capability(repo) -> None:
    shallow = await _create(repo, shallow=True)
    plain = await _create(repo, shallow=False)
    old = await repo.claim("launcher:old", caps=[])
    assert old is not None and str(old["id"]) == plain
    assert old["labels"]["launcher_caps"] == [] and old["labels"]["repo"] == "o/r"
    assert await repo.claim("launcher:old", caps=[]) is None  # the shallow row stays pending
    new = await repo.claim("launcher:new", caps=["shallow-mirror"])
    assert new is not None and str(new["id"]) == shallow
    assert new["labels"]["launcher_caps"] == ["shallow-mirror"]
    assert new["labels"]["requires"] == "shallow-mirror"


async def test_bootstrap_with_only_flagged_traffic(repo) -> None:
    assert await repo.latest_launcher_caps() is None  # nobody polled yet: full mirror
    shallow = await _create(repo, shallow=True)
    # An idle poll (the API records presence before claiming) is enough; no claim needed.
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(ctx=SimpleNamespace(review_launcher_repo=repo)))
    )
    await repo.record_presence("launcher:new", ["shallow-mirror"])
    assert await repo.latest_launcher_caps() == ["shallow-mirror"]
    out = await api.next_request(request, SimpleNamespace(id="new"), wait=0, caps="shallow-mirror")
    assert out["request_id"].startswith(shallow)


async def test_rollback_turns_the_gate_off_on_the_first_poll(repo) -> None:
    await repo.record_presence("launcher:l1", ["shallow-mirror"])
    assert await repo.latest_launcher_caps() == ["shallow-mirror"]
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(ctx=SimpleNamespace(review_launcher_repo=repo)))
    )
    # The same token, now an older launcher: its poll sends no caps.
    assert (await api.next_request(request, SimpleNamespace(id="l1"), wait=0, caps="")).status_code
    assert await repo.latest_launcher_caps() == []
    obj = SimpleNamespace(mirror=None)
    assert wm.trimmed_object(
        "review",
        obj,
        "abhirupghosh/neura-frontend",
        launcher_caps=await repo.latest_launcher_caps(),
    ) == (obj, None)


async def test_a_heartbeat_keeps_a_busy_launcher_fresh_and_a_quiet_one_expires(repo) -> None:
    await repo.record_presence("launcher:busy", ["shallow-mirror"])
    await _age(repo, "launcher:busy", 300)
    assert await repo.latest_launcher_caps() is None  # stale: unknown, full mirror
    await repo.touch_presence("launcher:busy")
    assert await repo.latest_launcher_caps() == ["shallow-mirror"]
    rows = await _rows(repo)
    assert rows == [("launcher:busy", ["shallow-mirror"])]


async def test_any_fresh_capable_launcher_opens_the_gate(repo) -> None:
    await repo.record_presence("launcher:old", [])
    await repo.record_presence("launcher:new", ["shallow-mirror"])
    assert await repo.latest_launcher_caps() == ["shallow-mirror"]
    await _age(repo, "launcher:new", 300)
    assert await repo.latest_launcher_caps() == []


async def test_presence_is_tenant_scoped(repo) -> None:
    await repo.record_presence("launcher:t", ["shallow-mirror"], tenant_id="other-tenant")
    assert await repo.latest_launcher_caps() is None
    assert await repo.latest_launcher_caps(tenant_id="other-tenant") == ["shallow-mirror"]


async def _rows(repo: ReviewLauncherRepository) -> list[tuple[str, list[str]]]:
    async with repo._scoped("platform") as conn:
        records = await conn.fetch("SELECT launcher, caps FROM review_launcher_presence")
    return [(r["launcher"], list(r["caps"])) for r in records]
