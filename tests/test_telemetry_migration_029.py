"""Telemetry migration 029: Claude ``wf_*`` sessions become ``workflow_run`` — up, down, up.

DB-backed: set ``TELEMETRY_TEST_DATABASE_URL`` to a TimescaleDB migrated to
head with ``alembic -c alembic_telemetry.ini``. Skips unless the database is
alembic-managed at the script head (the tests downgrade and re-upgrade it).
The statement-level contract is in ``tests/test_workflow_run_kind.py``.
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
REVISION = "029_workflow_run_kind"
PREVIOUS = "028_session_repo_inference"
AUDIT = "telemetry_session_kind_corrections"
_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)


def _plain_dsn() -> str:
    assert _DSN is not None
    return _DSN.replace("postgresql+asyncpg://", "postgresql://", 1)


def _head() -> str:
    cfg = Config(str(REPO_ROOT / "alembic_telemetry.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "src/neura/db/migrations_telemetry"))
    head = ScriptDirectory.from_config(cfg).get_current_head()
    assert head is not None
    return head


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


async def _truncate(c: asyncpg.Connection) -> None:
    await c.execute("TRUNCATE telemetry_sessions CASCADE")
    if await c.fetchval(f"SELECT to_regclass('public.{AUDIT}') IS NOT NULL"):
        # No foreign key to telemetry_sessions, so the cascade misses it.
        await c.execute(f"TRUNCATE {AUDIT}")


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    c = await asyncpg.connect(_plain_dsn())
    try:
        version = await c.fetchval("SELECT version_num FROM alembic_version")
        if version != _head():
            pytest.skip(f"test DB is not alembic-managed at head (found {version!r})")
        await _truncate(c)
        yield c
    finally:
        try:
            await _truncate(c)
        finally:
            await c.close()


async def _session(
    conn: asyncpg.Connection, ext: str, kind: str | None, *, tool: str = "claude"
) -> str:
    return await conn.fetchval(
        "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, kind) "
        "VALUES ('u1', $1, $2, $3) RETURNING id::text",
        tool,
        ext,
        kind,
    )


async def _kinds(conn: asyncpg.Connection) -> dict[str, str | None]:
    rows = await conn.fetch(
        "SELECT tool || ':' || external_session_id AS k, kind FROM telemetry_sessions"
    )
    return {r["k"]: r["kind"] for r in rows}


async def _seed(conn: asyncpg.Connection) -> None:
    """Every shape the predicate must take or leave, as the previous release left them."""
    await _session(conn, "wf_journal", "human_root")  # the bug
    await _session(conn, "wf_unset", None)  # kind never stamped
    await _session(conn, "wf_state", "workflow_run")  # state.json with run_id: already right
    await _session(conn, "wf_spawned", "spawned_subagent")  # never re-ranked by this revision
    await _session(conn, "acaefc5d3f2b4404d", "human_root")  # agent transcript in the wf dir
    await _session(conn, "bed5f243-bc78-4ac4-81eb-f9514597b3eb", "human_root")  # a person
    await _session(conn, "wfx_lookalike", "human_root")  # ``_`` is literal in the pattern
    await _session(conn, "wf_grok", "human_root", tool="grok")  # Claude only


_BEFORE = {
    "claude:wf_journal": "human_root",
    "claude:wf_unset": None,
    "claude:wf_state": "workflow_run",
    "claude:wf_spawned": "spawned_subagent",
    "claude:acaefc5d3f2b4404d": "human_root",
    "claude:bed5f243-bc78-4ac4-81eb-f9514597b3eb": "human_root",
    "claude:wfx_lookalike": "human_root",
    "grok:wf_grok": "human_root",
}
_AFTER = {**_BEFORE, "claude:wf_journal": "workflow_run", "claude:wf_unset": "workflow_run"}


async def test_up_down_up(conn: asyncpg.Connection) -> None:
    down = _alembic("downgrade", PREVIOUS)
    assert down.returncode == 0, down.stderr
    try:
        assert not await conn.fetchval(f"SELECT to_regclass('public.{AUDIT}') IS NOT NULL")
        await _seed(conn)
        assert await _kinds(conn) == _BEFORE

        up = _alembic("upgrade", REVISION)
        assert up.returncode == 0, up.stderr
        assert await _kinds(conn) == _AFTER
        audit = await conn.fetch(
            f"SELECT s.external_session_id AS ext, c.previous_kind, c.new_kind, c.reason "
            f"FROM {AUDIT} c JOIN telemetry_sessions s ON s.id = c.session_id ORDER BY 1"
        )
        assert [tuple(r) for r in audit] == [
            ("wf_journal", "human_root", "workflow_run", "claude_workflow_journal"),
            ("wf_unset", None, "workflow_run", "claude_workflow_journal"),
        ]

        # New ingest writes a wf_ run as workflow_run from the start.
        await _session(conn, "wf_after_upgrade", "workflow_run")

        down = _alembic("downgrade", PREVIOUS)
        assert down.returncode == 0, down.stderr
        # Exactly the corrected rows go back; the rest are untouched.
        assert await _kinds(conn) == {**_BEFORE, "claude:wf_after_upgrade": "workflow_run"}
        assert not await conn.fetchval(f"SELECT to_regclass('public.{AUDIT}') IS NOT NULL")
    finally:
        up = _alembic("upgrade", "head")
        assert up.returncode == 0, up.stderr
    assert await conn.fetchval("SELECT version_num FROM alembic_version") == _head()
    assert await _kinds(conn) == {**_AFTER, "claude:wf_after_upgrade": "workflow_run"}
    assert await conn.fetchval(f"SELECT count(*) FROM {AUDIT}") == 2


async def test_downgrade_leaves_a_row_ingest_moved_on(conn: asyncpg.Connection) -> None:
    """A corrected row that is no longer ``workflow_run`` is not the migration's to restore."""
    down = _alembic("downgrade", PREVIOUS)
    assert down.returncode == 0, down.stderr
    try:
        sid = await _session(conn, "wf_journal", "human_root")
        up = _alembic("upgrade", REVISION)
        assert up.returncode == 0, up.stderr
        # Something later re-kinded it (an operator, a future revision).
        await conn.execute(
            "UPDATE telemetry_sessions SET kind = 'workflow_agent' WHERE id = $1::uuid", sid
        )
        down = _alembic("downgrade", PREVIOUS)
        assert down.returncode == 0, down.stderr
        assert await _kinds(conn) == {"claude:wf_journal": "workflow_agent"}
    finally:
        up = _alembic("upgrade", "head")
        assert up.returncode == 0, up.stderr


async def test_upgrade_is_rerunnable(conn: asyncpg.Connection) -> None:
    """A boot killed after the statement but before the stamp re-runs it cleanly."""
    await _session(conn, "wf_journal", "human_root")
    stamp = _alembic("stamp", PREVIOUS)
    assert stamp.returncode == 0, stamp.stderr
    first = _alembic("upgrade", REVISION)
    assert first.returncode == 0, first.stderr
    stamp = _alembic("stamp", PREVIOUS)
    assert stamp.returncode == 0, stamp.stderr
    again = _alembic("upgrade", "head")
    assert again.returncode == 0, again.stderr
    assert await _kinds(conn) == {"claude:wf_journal": "workflow_run"}
    assert await conn.fetchval(f"SELECT count(*) FROM {AUDIT}") == 1
    assert await conn.fetchval("SELECT version_num FROM alembic_version") == _head()
