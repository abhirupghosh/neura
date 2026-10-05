"""Telemetry migration 028: jev repository attribution — widened CHECKs, table, round trip.

DB-backed: set ``TELEMETRY_TEST_DATABASE_URL`` to a TimescaleDB migrated to
head with ``alembic -c alembic_telemetry.ini``. The round-trip tests skip unless
the database is alembic-managed at the script head (they downgrade through 028
and re-upgrade it), so a later revision does not silently retire them.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio
from alembic.config import Config
from alembic.script import ScriptDirectory

REPO_ROOT = Path(__file__).resolve().parents[1]
_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)


def _plain_dsn() -> str:
    assert _DSN is not None
    return _DSN.replace("postgresql+asyncpg://", "postgresql://", 1)


def _alembic(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "TELEMETRY_DATABASE_URL": _plain_dsn()}
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic_telemetry.ini", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    c = await asyncpg.connect(_plain_dsn())
    try:
        await c.execute("TRUNCATE telemetry_sessions, telemetry_productivity_state CASCADE")
        yield c
    finally:
        await c.close()


async def _constraint(conn: asyncpg.Connection, name: str) -> str:
    return (
        await conn.fetchval(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = $1", name
        )
        or ""
    )


def _head() -> str:
    cfg = Config(str(REPO_ROOT / "alembic_telemetry.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "src/neura/db/migrations_telemetry"))
    head = ScriptDirectory.from_config(cfg).get_current_head()
    assert head is not None
    return head


async def _at_head(conn: asyncpg.Connection) -> None:
    version = await conn.fetchval("SELECT version_num FROM alembic_version")
    if version != _head():
        pytest.skip(f"test DB is not alembic-managed at head (found {version!r})")


async def _session(conn: asyncpg.Connection, ext: str, **repo: str | None) -> str:
    return await conn.fetchval(
        "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, repo_owner, "
        "repo_name, repo_source) VALUES ('u1', 'claude', $1, $2, $3, $4) RETURNING id::text",
        ext,
        repo.get("owner"),
        repo.get("name"),
        repo.get("source"),
    )


async def test_checks_and_columns(conn: asyncpg.Connection) -> None:
    assert "'jev'" in await _constraint(conn, "ck_telemetry_sessions_repo_source")
    assert "'jev'" in await _constraint(conn, "ck_session_repos_source")
    assert "'secondary'" in await _constraint(conn, "ck_session_repos_role")
    sid = await _session(conn, "a", owner="abhirupghosh", name="repobox", source="jev")
    await conn.execute(
        "INSERT INTO telemetry_session_repos (session_id, repo_owner, repo_name, role, source, "
        "confidence) VALUES ($1::uuid, 'abhirupghosh', 'UI', 'secondary', 'jev', 0.8)",
        sid,
    )
    with pytest.raises(asyncpg.CheckViolationError):
        await conn.execute(
            "INSERT INTO telemetry_session_repos (session_id, repo_name, role, confidence) "
            "VALUES ($1::uuid, 'x', 'secondary', 1.5)",
            sid,
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await conn.execute(
            "INSERT INTO telemetry_session_repos (session_id, repo_name, role) "
            "VALUES ($1::uuid, 'y', 'tertiary')",
            sid,
        )
    await conn.execute(
        "INSERT INTO telemetry_session_repo_inference (family_root_session_id, "
        "question_set_version, user_id) VALUES ($1::uuid, 'repo_attribution.v1', 'u1')",
        sid,
    )
    with pytest.raises(asyncpg.UniqueViolationError):
        await conn.execute(
            "INSERT INTO telemetry_session_repo_inference (family_root_session_id, "
            "question_set_version, user_id) VALUES ($1::uuid, 'repo_attribution.v1', 'u1')",
            sid,
        )
    # Cascades from the root session.
    await conn.execute("DELETE FROM telemetry_sessions WHERE id = $1::uuid", sid)
    assert await conn.fetchval("SELECT count(*) FROM telemetry_session_repo_inference") == 0


async def test_downgrade_with_jev_rows_then_upgrade(conn: asyncpg.Connection) -> None:
    await _at_head(conn)
    jev = await _session(conn, "jev", owner="abhirupghosh", name="repobox", source="jev")
    git = await _session(conn, "git", owner="abhirupghosh", name="platform", source="git_remote")
    await conn.execute(
        "INSERT INTO telemetry_session_repos (session_id, repo_owner, repo_name, role, source, "
        "confidence) VALUES ($1::uuid, 'abhirupghosh', 'repobox', 'primary', 'jev', 0.9), "
        "($2::uuid, 'abhirupghosh', 'platform', 'primary', 'git_remote', NULL), "
        "($2::uuid, 'abhirupghosh', 'UI', 'secondary', 'jev', 0.8), "
        "($2::uuid, '', 'grab', 'extra', 'path_prefix', NULL)",
        jev,
        git,
    )
    await conn.execute(
        "INSERT INTO telemetry_productivity_state (key, details) "
        "VALUES ('repo_inference.daily_spend', '{}'::jsonb)"
    )

    down = _alembic("downgrade", "027_digest_export_feed")
    assert down.returncode == 0, down.stderr
    try:
        assert not await conn.fetchval(
            "SELECT to_regclass('public.telemetry_session_repo_inference') IS NOT NULL"
        )
        assert "jev" not in await _constraint(conn, "ck_telemetry_sessions_repo_source")
        assert "secondary" not in await _constraint(conn, "ck_session_repos_role")
        # What the job wrote is gone; every deterministic row is untouched.
        assert tuple(
            await conn.fetchrow(
                "SELECT repo_owner, repo_name, repo_source FROM telemetry_sessions "
                "WHERE id = $1::uuid",
                jev,
            )
        ) == (None, None, None)
        rows = await conn.fetch(
            "SELECT repo_name, role, source FROM telemetry_session_repos ORDER BY repo_name"
        )
        assert [tuple(r) for r in rows] == [
            ("grab", "extra", "path_prefix"),
            ("platform", "primary", "git_remote"),
        ]
        leftover = await conn.fetchval(
            "SELECT count(*) FROM telemetry_productivity_state WHERE key LIKE 'repo_inference.%'"
        )
        assert leftover == 0
    finally:
        up = _alembic("upgrade", "head")
        assert up.returncode == 0, up.stderr
    assert await conn.fetchval("SELECT version_num FROM alembic_version") == _head()
    for name in (
        "ck_telemetry_sessions_repo_source",
        "ck_session_repos_source",
        "ck_session_repos_role",
    ):
        assert await conn.fetchval(
            "SELECT convalidated FROM pg_constraint WHERE conname = $1", name
        )


async def test_upgrade_is_rerunnable_after_a_partial_apply(conn: asyncpg.Connection) -> None:
    """VALIDATE runs after the DDL commits, before the stamp: a re-run must succeed."""
    await _at_head(conn)
    stamp = _alembic("stamp", "027_digest_export_feed")
    assert stamp.returncode == 0, stamp.stderr
    up = _alembic("upgrade", "head")
    assert up.returncode == 0, up.stderr
    assert await conn.fetchval("SELECT version_num FROM alembic_version") == _head()
