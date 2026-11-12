"""Live-Postgres proof for the ingest_events retention delete.

Opt in like ``tests/test_github_pr_details_repo.py``: set
``INGEST_TEST_DATABASE_URL`` to a Postgres DSN at Alembic head, connecting as a
role that may create roles (the RLS test logs in as a plain role). Unset (the
CI default) and the module skips.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from urllib.parse import unquote, urlparse

import pytest
import pytest_asyncio

from neura.db.connection import DatabasePool
from neura.ingest.repository import IngestEventRepository
from neura.ingest.retention import prune_ingest_events

_DSN = os.environ.get("INGEST_TEST_DATABASE_URL") or None
_RLS_ROLE = "ingest_retention_rls_test"

pytestmark = [
    pytest.mark.skipif(_DSN is None, reason="set INGEST_TEST_DATABASE_URL to opt in"),
    pytest.mark.asyncio,
]

NOW = datetime(2026, 11, 12, 5, 30)
CUTOFF = NOW - timedelta(days=30)


def _pool(user: str | None = None, password: str | None = None) -> DatabasePool:
    parsed = urlparse(_DSN or "")
    return DatabasePool(
        host=parsed.hostname or "localhost",
        port=parsed.port or 5432,
        user=user or unquote(parsed.username or "postgres"),
        password=password if password is not None else unquote(parsed.password or ""),
        db=(parsed.path or "/postgres").lstrip("/"),
        minsize=1,
        maxsize=2,
    )


@pytest_asyncio.fixture
async def db() -> AsyncIterator[DatabasePool]:
    pool = _pool()
    await pool.connect()
    try:
        yield pool
    finally:
        await pool.disconnect()


@pytest_asyncio.fixture
async def tenants(db: DatabasePool) -> AsyncIterator[tuple[str, str]]:
    suffix = uuid.uuid4().hex[:10]
    pair = (f"ret-a-{suffix}", f"ret-b-{suffix}")
    yield pair
    assert db.pool is not None
    await db.pool.execute("DELETE FROM ingest_events WHERE tenant_id = ANY($1::text[])", list(pair))
    await db.pool.execute("DELETE FROM enrich_queue WHERE tenant_id = ANY($1::text[])", list(pair))


async def _insert(db: DatabasePool, tenant_id: str, created_at: datetime, key: str) -> int:
    assert db.pool is not None
    return await db.pool.fetchval(
        """
        INSERT INTO ingest_events
            (tenant_id, source, event_type, idempotency_key, event_payload, created_at)
        VALUES ($1, 'github', 'pull_request', $2, '{"raw_event": "x"}'::jsonb, $3)
        RETURNING id
        """,
        tenant_id,
        key,
        created_at,
    )


async def _ids(db: DatabasePool, tenant_id: str) -> list[int]:
    assert db.pool is not None
    rows = await db.pool.fetch(
        "SELECT id FROM ingest_events WHERE tenant_id = $1 ORDER BY id", tenant_id
    )
    return [row["id"] for row in rows]


async def test_deletes_oldest_first_only_for_the_tenant_and_before_cutoff(
    db: DatabasePool, tenants: tuple[str, str]
) -> None:
    tenant, other = tenants
    old = [await _insert(db, tenant, CUTOFF - timedelta(days=10 - i), f"old-{i}") for i in range(5)]
    fresh = [
        await _insert(db, tenant, CUTOFF + timedelta(minutes=1 + i), f"new-{i}") for i in range(2)
    ]
    other_old = await _insert(db, other, CUTOFF - timedelta(days=5), "other-old")
    repo = IngestEventRepository(db)

    assert await repo.delete_created_before(tenant_id=tenant, cutoff=CUTOFF, limit=2) == 2
    assert await _ids(db, tenant) == old[2:] + fresh

    report = await prune_ingest_events(
        repo,
        tenant_id=tenant,
        retention_days=30,
        batch_size=2,
        max_rows=100,
        pause_seconds=0,
        now=NOW,
    )

    assert report.deleted == 3
    assert report.batches == 2
    assert await _ids(db, tenant) == fresh
    assert await _ids(db, other) == [other_old]


async def test_cap_leaves_the_newest_old_rows_for_the_next_run(
    db: DatabasePool, tenants: tuple[str, str]
) -> None:
    tenant, _ = tenants
    old = [await _insert(db, tenant, CUTOFF - timedelta(days=20 - i), f"old-{i}") for i in range(5)]
    repo = IngestEventRepository(db)

    report = await prune_ingest_events(
        repo,
        tenant_id=tenant,
        retention_days=30,
        batch_size=2,
        max_rows=3,
        pause_seconds=0,
        now=NOW,
    )

    assert report.deleted == 3
    assert report.capped is True
    assert await _ids(db, tenant) == old[3:]


async def test_enrich_queue_reference_is_nulled_not_blocking(
    db: DatabasePool, tenants: tuple[str, str]
) -> None:
    tenant, _ = tenants
    event_id = await _insert(db, tenant, CUTOFF - timedelta(days=1), "with-child")
    assert db.pool is not None
    child_id = await db.pool.fetchval(
        "INSERT INTO enrich_queue (tenant_id, ingest_event_id, job_type) "
        "VALUES ($1, $2, 'ingest_event') RETURNING id",
        tenant,
        event_id,
    )

    deleted = await IngestEventRepository(db).delete_created_before(
        tenant_id=tenant, cutoff=CUTOFF, limit=10
    )

    assert deleted == 1
    assert (
        await db.pool.fetchval("SELECT ingest_event_id FROM enrich_queue WHERE id = $1", child_id)
        is None
    )


async def test_row_level_security_binds_the_delete_to_the_tenant(
    db: DatabasePool, tenants: tuple[str, str]
) -> None:
    """As a role without BYPASSRLS, an unscoped delete sees nothing; the repo's does."""
    tenant, other = tenants
    assert db.pool is not None
    can_create = await db.pool.fetchval(
        "SELECT rolsuper OR rolcreaterole FROM pg_roles WHERE rolname = current_user"
    )
    if not can_create:
        pytest.skip("INGEST_TEST_DATABASE_URL role cannot create the RLS test role")
    password = uuid.uuid4().hex
    exists = await db.pool.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", _RLS_ROLE)
    verb = "ALTER" if exists else "CREATE"
    await db.pool.execute(
        f"{verb} ROLE {_RLS_ROLE} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{password}'"
    )
    await db.pool.execute(f"GRANT SELECT, DELETE ON ingest_events TO {_RLS_ROLE}")

    mine = [await _insert(db, tenant, CUTOFF - timedelta(days=2 + i), f"rls-{i}") for i in range(2)]
    theirs = await _insert(db, other, CUTOFF - timedelta(days=3), "rls-other")

    scoped = _pool(user=_RLS_ROLE, password=password)
    await scoped.connect()
    try:
        assert scoped.pool is not None
        unscoped = await scoped.pool.execute(
            "DELETE FROM ingest_events WHERE tenant_id = ANY($1::text[])", [tenant, other]
        )
        assert unscoped == "DELETE 0"

        deleted = await IngestEventRepository(scoped).delete_created_before(
            tenant_id=tenant, cutoff=CUTOFF, limit=10
        )
    finally:
        await scoped.disconnect()
        await db.pool.execute(f"REVOKE ALL ON ingest_events FROM {_RLS_ROLE}")
        await db.pool.execute(f"DROP ROLE IF EXISTS {_RLS_ROLE}")

    assert deleted == len(mine)
    assert await _ids(db, tenant) == []
    assert await _ids(db, other) == [theirs]
