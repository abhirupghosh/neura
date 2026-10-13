"""Telemetry migration 031: two nullable columns, nothing else.

Every telemetry revision runs in one transaction, so anything 031 did beyond
adding the columns would hold ``ACCESS EXCLUSIVE`` on ``telemetry_sessions``
until the deploy's migration step committed. The data it needs is the
lineage sweep's job (``tests/test_telemetry_repo.py``,
``TestLineageRootsAgainstPostgres``). Pure tests pin the shape; the DB-backed
ones need ``TELEMETRY_TEST_DATABASE_URL`` (a TimescaleDB migrated to head with
``alembic -c alembic_telemetry.ini``) and skip unless the database is
alembic-managed at head (they downgrade and re-upgrade).
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import pytest_asyncio

from neura.telemetry.session_lineage import CODEX_KIND_REASON

REPO_ROOT = Path(__file__).resolve().parents[1]
REVISION = "031_session_lineage"
PREVIOUS = "030_task_notification_speaker"
_MIGRATION = REPO_ROOT / "src/neura/db/migrations_telemetry/versions/031_session_lineage.py"
_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")
_needs_db = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("telemetry_migration_031", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _upgrade_statements() -> list[str]:
    """The string literals ``upgrade()`` hands to ``_bounded``."""
    tree = ast.parse(_MIGRATION.read_text())
    upgrade = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "upgrade")
    return [
        node.value
        for node in ast.walk(upgrade)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def test_upgrade_only_adds_nullable_columns() -> None:
    statements = [s for s in _upgrade_statements() if s.strip() and s != "postgresql"]
    assert statements == [
        "ALTER TABLE telemetry_sessions ADD COLUMN IF NOT EXISTS parent_via TEXT",
        "ALTER TABLE telemetry_sessions ADD COLUMN IF NOT EXISTS lineage_root_id UUID",
    ]
    source = _MIGRATION.read_text()
    assert "CREATE INDEX" not in source
    assert "telemetry_events" not in source


def test_frozen_reason_matches_the_sweep_s() -> None:
    assert _load().REASON == CODEX_KIND_REASON


def _plain_dsn() -> str:
    assert _DSN is not None
    return _DSN.replace("postgresql+asyncpg://", "postgresql://", 1)


def _head() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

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


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[Any]:
    import asyncpg

    c = await asyncpg.connect(_plain_dsn())
    try:
        version = await c.fetchval("SELECT version_num FROM alembic_version")
        if version != _head():
            pytest.skip(f"test DB is not alembic-managed at head (found {version!r})")
        await c.execute("TRUNCATE telemetry_sessions, telemetry_session_edges CASCADE")
        yield c
    finally:
        try:
            await c.execute("TRUNCATE telemetry_sessions, telemetry_session_edges CASCADE")
            await c.execute(
                "DELETE FROM telemetry_session_kind_corrections WHERE reason = $1",
                CODEX_KIND_REASON,
            )
        finally:
            await c.close()


_SESSIONS = 20_000
_EVENTS_PER_SESSION = 5


async def _seed_realistic(conn: Any) -> None:
    """Sessions with parents, edges and first events (what 031 used to read)."""
    await conn.execute(
        "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, kind, "
        " parent_external_id, last_event_at) "
        "SELECT 'u' || (g % 20), CASE WHEN g % 3 = 0 THEN 'codex' ELSE 'claude' END, "
        " 's' || g, 'human_root', CASE WHEN g % 2 = 0 THEN 's' || (g - 1) END, now() "
        "FROM generate_series(1, $1) g",
        _SESSIONS,
    )
    await conn.execute(
        "INSERT INTO telemetry_session_edges (user_id, tool, src_external_id, "
        " dst_external_id, rel, via) "
        "SELECT user_id, tool, parent_external_id, external_session_id, 'spawned_subagent', "
        " 'session_meta.parent_thread_id' FROM telemetry_sessions "
        "WHERE parent_external_id IS NOT NULL"
    )
    payload = json.dumps(
        {"type": "session_meta", "payload": {"source": {"subagent": "review"}}, "pad": "x" * 512}
    )
    await conn.execute(
        "INSERT INTO telemetry_events (session_id, seq, idempotency_key, type, payload, "
        " occurred_at) "
        "SELECT s.id, n, s.id::text || '-' || n, 'session_meta', $1::jsonb, now() "
        "FROM telemetry_sessions s CROSS JOIN generate_series(0, $2 - 1) n",
        payload,
        _EVENTS_PER_SESSION,
    )
    await conn.execute("ANALYZE telemetry_sessions")


@_needs_db
async def test_upgrade_is_catalog_only_on_a_realistic_table(conn: Any) -> None:
    """No rewrite, no backfill, no index: the upgrade holds its lock for milliseconds.

    The reviewer measured the previous 031 at 31-33 s with events present,
    during which a concurrent read waited 29.5 s. ``relfilenode`` unchanged
    proves no table rewrite; every row still ``NULL`` proves no backfill.
    """
    down = _alembic("downgrade", PREVIOUS)
    assert down.returncode == 0, down.stderr
    try:
        await _seed_realistic(conn)
        before = await conn.fetchval(
            "SELECT relfilenode FROM pg_class WHERE relname = 'telemetry_sessions'"
        )
        started = time.perf_counter()
        up = _alembic("upgrade", "head")
        elapsed = time.perf_counter() - started
    finally:
        if _alembic("current").stdout.find(REVISION) < 0:
            _alembic("upgrade", "head")
    assert up.returncode == 0, up.stderr

    after = await conn.fetchval(
        "SELECT relfilenode FROM pg_class WHERE relname = 'telemetry_sessions'"
    )
    assert after == before
    filled = await conn.fetchval(
        "SELECT count(*) FROM telemetry_sessions "
        "WHERE parent_via IS NOT NULL OR lineage_root_id IS NOT NULL OR kind <> 'human_root'"
    )
    assert filled == 0
    indexes = await conn.fetch(
        "SELECT indexname FROM pg_indexes WHERE tablename = 'telemetry_sessions' "
        "AND indexdef LIKE '%lineage_root_id%'"
    )
    assert indexes == []
    # Includes the alembic process start; the DDL itself is milliseconds.
    assert elapsed < 20, f"upgrade took {elapsed:.1f} s"


@_needs_db
async def test_downgrade_restores_the_kinds_the_sweep_corrected(conn: Any) -> None:
    sid = await conn.fetchval(
        "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, kind) "
        "VALUES ('u1', 'codex', 'g', 'spawned_subagent') RETURNING id"
    )
    await conn.execute(
        "INSERT INTO telemetry_session_kind_corrections "
        "(session_id, previous_kind, new_kind, reason) "
        "VALUES ($1, 'human_root', 'spawned_subagent', $2)",
        sid,
        CODEX_KIND_REASON,
    )
    down = _alembic("downgrade", PREVIOUS)
    try:
        assert down.returncode == 0, down.stderr
        assert (
            await conn.fetchval("SELECT kind FROM telemetry_sessions WHERE id = $1", sid)
            == "human_root"
        )
        columns = await conn.fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'telemetry_sessions' "
            "AND column_name IN ('parent_via', 'lineage_root_id')"
        )
        assert columns == []
    finally:
        up = _alembic("upgrade", "head")
        assert up.returncode == 0, up.stderr
