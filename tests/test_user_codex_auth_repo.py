"""Integration tests for :class:`UserCodexAuthRepository` (Project 015 P2).

Exercises the real SQL (``ON CONFLICT`` upsert, the monotonic
``last_refresh`` write-back guard, idempotent soft-revoke) against a live
Postgres — mirroring ``tests/test_code_session_repo.py``'s DSN-resolution +
inline-bootstrap pattern so the suite stays independent of Alembic. The
DDL mirrors migration ``051_user_codex_auth.py`` (plus a minimal ``users``
table to satisfy the FK).

Opt in by exporting any of ``CODE_SESSION_TEST_DATABASE_URL`` /
``AGENT_ORCHESTRATOR_TEST_DATABASE_URL`` / ``AGENT_WORKBENCH_TEST_DATABASE_URL``
/ ``AGENT_WORKBENCH_DATABASE_URL`` / ``DESIGN_SYSTEM_DATABASE_URL``;
otherwise every test in this module skips.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio

from neura.db.repositories.user_codex_auth_repo import UserCodexAuthRepository


def _resolve_test_dsn() -> str | None:
    for key in (
        "CODE_SESSION_TEST_DATABASE_URL",
        "AGENT_ORCHESTRATOR_TEST_DATABASE_URL",
        "AGENT_WORKBENCH_TEST_DATABASE_URL",
        "AGENT_WORKBENCH_DATABASE_URL",
        "DESIGN_SYSTEM_DATABASE_URL",
    ):
        v = os.environ.get(key)
        if v:
            return v
    return None


_DSN = _resolve_test_dsn()

pytestmark = pytest.mark.skipif(
    _DSN is None,
    reason="No test Postgres DSN configured (set CODE_SESSION_TEST_DATABASE_URL).",
)


class _PoolAdapter:
    """Minimal DatabasePool-shaped adapter over a raw asyncpg pool.

    Translates the repo's ``%s`` placeholders to ``$N`` and exposes the
    ``execute`` / ``pool`` surface BaseRepository uses.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool
        self.dialect = "postgres"

    @property
    def pool(self) -> asyncpg.Pool:
        return self._pool

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        from neura.db.connection import looks_like_select, translate_placeholders

        pg = translate_placeholders(query, len(args))
        async with self._pool.acquire() as conn:
            if looks_like_select(pg):
                rows = await conn.fetch(pg, *args)
                return [dict(r) for r in rows]
            await conn.execute(pg, *args)
            return []


@pytest_asyncio.fixture
async def repo() -> AsyncIterator[UserCodexAuthRepository]:
    assert _DSN is not None
    dsn = _DSN.replace("postgresql+asyncpg://", "postgresql://")
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=2)
    suffix = uuid.uuid4().hex[:8]
    users_tbl = f"users_{suffix}"
    auth_tbl = f"user_codex_auth_{suffix}"
    async with pool.acquire() as conn:
        await conn.execute(f"CREATE TABLE {users_tbl} (id VARCHAR(36) PRIMARY KEY)")
        await conn.execute(
            f"CREATE TABLE {auth_tbl} ("
            "user_id VARCHAR(36) PRIMARY KEY, "
            "auth_json_encrypted TEXT NOT NULL, "
            "account_id TEXT, "
            "last_refresh TIMESTAMPTZ, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "revoked_at TIMESTAMPTZ, "
            f"CONSTRAINT fk_user FOREIGN KEY (user_id) REFERENCES {users_tbl}(id) "
            "ON DELETE CASCADE)"
        )
        await conn.execute(f"INSERT INTO {users_tbl} (id) VALUES ('u-1')")

    class _Repo(UserCodexAuthRepository):
        TABLE = auth_tbl

    try:
        yield _Repo(_PoolAdapter(pool))
    finally:
        async with pool.acquire() as conn:
            await conn.execute(f"DROP TABLE IF EXISTS {auth_tbl}")
            await conn.execute(f"DROP TABLE IF EXISTS {users_tbl}")
        await pool.close()


_NOW = datetime(2026, 5, 20, tzinfo=UTC)


async def test_upsert_and_get_active(repo: UserCodexAuthRepository) -> None:
    row = await repo.upsert(
        user_id="u-1", auth_json_encrypted="ct-1", account_id="acct", last_refresh=_NOW
    )
    assert row["auth_json_encrypted"] == "ct-1"
    active = await repo.get_active("u-1")
    assert active is not None
    assert active["account_id"] == "acct"


async def test_upsert_overwrites_and_unrevokes(repo: UserCodexAuthRepository) -> None:
    await repo.upsert(user_id="u-1", auth_json_encrypted="ct-1", account_id="a", last_refresh=_NOW)
    await repo.revoke("u-1")
    assert await repo.get_active("u-1") is None
    # Reconnect overwrites + clears revoked_at.
    await repo.upsert(user_id="u-1", auth_json_encrypted="ct-2", account_id="b", last_refresh=_NOW)
    active = await repo.get_active("u-1")
    assert active is not None
    assert active["auth_json_encrypted"] == "ct-2"
    assert active["revoked_at"] is None


async def test_revoke_is_idempotent(repo: UserCodexAuthRepository) -> None:
    await repo.upsert(user_id="u-1", auth_json_encrypted="ct", account_id=None, last_refresh=None)
    first = await repo.revoke("u-1")
    assert first is not None and first["revoked_at"] is not None
    # Second revoke is a no-op that still returns the row.
    second = await repo.revoke("u-1")
    assert second is not None and second["revoked_at"] is not None


async def test_update_if_newer_guard(repo: UserCodexAuthRepository) -> None:
    await repo.upsert(user_id="u-1", auth_json_encrypted="ct-1", account_id="a", last_refresh=_NOW)
    # Older write-back is rejected (returns None, leaves stored token intact).
    older = await repo.update_auth_if_newer(
        user_id="u-1", auth_json_encrypted="stale", last_refresh=_NOW - timedelta(days=1)
    )
    assert older is None
    assert (await repo.get_active("u-1"))["auth_json_encrypted"] == "ct-1"
    # Newer write-back lands.
    newer = await repo.update_auth_if_newer(
        user_id="u-1", auth_json_encrypted="fresh", last_refresh=_NOW + timedelta(days=1)
    )
    assert newer is not None and newer["auth_json_encrypted"] == "fresh"


async def test_update_if_newer_rejects_null_timestamp(repo: UserCodexAuthRepository) -> None:
    await repo.upsert(user_id="u-1", auth_json_encrypted="ct", account_id="a", last_refresh=_NOW)
    assert (
        await repo.update_auth_if_newer(user_id="u-1", auth_json_encrypted="x", last_refresh=None)
        is None
    )


async def test_list_connected_excludes_revoked(repo: UserCodexAuthRepository) -> None:
    await repo.upsert(user_id="u-1", auth_json_encrypted="ct", account_id="a", last_refresh=_NOW)
    assert len(await repo.list_connected()) == 1
    await repo.revoke("u-1")
    assert await repo.list_connected() == []
