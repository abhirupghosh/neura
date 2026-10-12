"""Telemetry migration 030 + the task-notification re-stamp script.

The vocabulary pins are pure Python. The rest is DB-backed: set
``TELEMETRY_TEST_DATABASE_URL`` to a TimescaleDB migrated to head with
``alembic -c alembic_telemetry.ini``. Those tests skip unless the database is
alembic-managed at the script head (they downgrade and re-upgrade it).
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any, get_args

import pytest
import pytest_asyncio

from neura.server.api_telemetry import TelemetrySpeaker
from neura.telemetry.chat_network import EVENT_SPEAKERS, Speaker

REPO_ROOT = Path(__file__).resolve().parents[1]
REVISION = "030_task_notification_speaker"
PREVIOUS = "029_workflow_run_kind"
_MIGRATION = (
    REPO_ROOT / "src/neura/db/migrations_telemetry/versions/030_task_notification_speaker.py"
)
_SCRIPT = REPO_ROOT / "scripts/restamp_task_notification_speaker.py"
_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")
_needs_db = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)


def _load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def script() -> Iterator[ModuleType]:
    module = _load(_SCRIPT, "restamp_task_notification_speaker_script")
    try:
        yield module
    finally:
        sys.modules.pop(module.__name__, None)


# ---------------------------------------------------------------------------
# Vocabulary pins (pure)
# ---------------------------------------------------------------------------


def test_migration_vocabulary_is_the_classifiers() -> None:
    migration = _load(_MIGRATION, "telemetry_migration_030")
    sys.modules.pop(migration.__name__, None)
    assert sorted(migration.SPEAKERS) == sorted(EVENT_SPEAKERS)
    assert len(set(migration.SPEAKERS)) == len(migration.SPEAKERS)
    assert get_args(Speaker) == EVENT_SPEAKERS
    assert get_args(TelemetrySpeaker) == EVENT_SPEAKERS
    assert set(migration.SPEAKERS) - set(migration.PREVIOUS_SPEAKERS) == {"task_notification"}


def test_script_restamps_only_what_ingest_would(script: ModuleType) -> None:
    notice = {
        "userType": "external",
        "origin": {"kind": "task-notification"},
        "message": {"role": "user", "content": "<task-notification>x</task-notification>"},
    }
    assert script.is_restamp(notice)
    assert script.is_restamp(json.dumps(notice))
    legacy = {"userType": "external", "message": {"content": "<task-notification>\n<status>"}}
    assert script.is_restamp(legacy)
    person = {"userType": "external", "message": {"content": "what is a <task-notification>?"}}
    assert not script.is_restamp(person)
    assert not script.is_restamp("not json")
    assert not script.is_restamp(["a list"])


def test_script_help_warns_against_a_production_run(
    script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        script._parse_args(["--help"])
    help_text = " ".join(capsys.readouterr().out.split())
    assert "Do not run --apply in production unless something reads" in help_text
    assert "continuous aggregates" in help_text


def test_script_is_a_dry_run_by_default(script: ModuleType) -> None:
    assert script._parse_args([]).apply is False
    assert script._parse_args(["--apply"]).apply is True


@pytest.mark.parametrize(
    "argv",
    [
        ["--batch-size", "0"],
        ["--window-days", "0"],
        ["--since", "2026-10-02", "--until", "2026-10-01"],
    ],
)
def test_script_rejects_bad_bounds(script: ModuleType, argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        script._parse_args(argv)
    assert exc.value.code == 2


# ---------------------------------------------------------------------------
# DB-backed
# ---------------------------------------------------------------------------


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
        await c.execute("TRUNCATE telemetry_sessions CASCADE")
        yield c
    finally:
        try:
            await c.execute("TRUNCATE telemetry_sessions CASCADE")
        finally:
            await c.close()


_T0 = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
_NOTICE = "<task-notification>\n<status>completed</status>\n<summary>done</summary>"


async def _seed(conn: Any) -> dict[str, str]:
    """One fact row per shape the re-stamp must take or leave; key -> source event id."""
    session_id = await conn.fetchval(
        "INSERT INTO telemetry_sessions (user_id, tool, external_session_id) "
        "VALUES ('u1', 'claude', 's1') RETURNING id::text"
    )
    shapes: list[tuple[str, str, str | None, dict[str, Any]]] = [
        # key, event_type, stored speaker, payload
        (
            "structured",
            "user_message",
            "human",
            {
                "userType": "external",
                "origin": {"kind": "task-notification"},
                "message": {"role": "user", "content": _NOTICE},
            },
        ),
        (
            "legacy_text",
            "user_message",
            "human",
            {"userType": "external", "message": {"role": "user", "content": _NOTICE}},
        ),
        (
            "blocks",
            "user_message",
            "human",
            {
                "userType": "external",
                "message": {"role": "user", "content": [{"type": "text", "text": _NOTICE}]},
            },
        ),
        (
            "meta",
            "user_message",
            "injected",
            {
                "userType": "external",
                "isMeta": True,
                "origin": {"kind": "task-notification"},
                "message": {"content": "[SYSTEM NOTIFICATION - NOT USER INPUT]\n\n" + _NOTICE},
            },
        ),
        (
            "codex",
            "user_message",
            "unknown",
            {"payload": {"type": "user_message", "message": "<subagent_notification>x"}},
        ),
        (
            "person",
            "user_message",
            "human",
            {"userType": "external", "message": {"content": "why is <task-notification> mine?"}},
        ),
        (
            "unstamped",
            "user_message",
            None,
            {"userType": "external", "message": {"content": _NOTICE}},
        ),
        (
            "tool_output",
            "user_message",
            "tool_result",
            {"message": {"content": [{"type": "tool_result", "content": _NOTICE}]}},
        ),
        ("assistant", "assistant_message", None, {"message": {"content": _NOTICE}}),
        (
            # ``turnOrigin`` marks the whole turn a notification started.
            "compaction",
            "user_message",
            "injected",
            {
                "userType": "external",
                "isCompactSummary": True,
                "turnOrigin": "task_notification",
                "message": {"content": "This session is being continued from before."},
            },
        ),
        (
            "pasted_by_a_person",
            "user_message",
            "human",
            {
                "userType": "external",
                "origin": {"kind": "human"},
                "message": {"content": _NOTICE + "\nwhy did this fail?"},
            },
        ),
    ]
    sources: dict[str, str] = {}
    for seq, (key, event_type, speaker, payload) in enumerate(shapes):
        # Spread across weeks so the walk crosses windows and chunks.
        at = _T0 + timedelta(days=4 * seq)
        source = await conn.fetchval(
            "INSERT INTO telemetry_events "
            "(session_id, seq, idempotency_key, type, payload, occurred_at) "
            "VALUES ($1::uuid, $2, $3, $4, $5::jsonb, $6) RETURNING id::text",
            session_id,
            seq,
            f"k-{key}",
            event_type,
            json.dumps(payload),
            at,
        )
        await conn.execute(
            "INSERT INTO telemetry_fact_events "
            "(session_id, user_id, occurred_at, event_type, provider, source_event_id, speaker) "
            "VALUES ($1::uuid, 'u1', $2, $3, 'claude', $4::uuid, $5)",
            session_id,
            at,
            event_type,
            source,
            speaker,
        )
        sources[key] = source
    return sources


async def _speakers(conn: Any, sources: dict[str, str]) -> dict[str, str | None]:
    rows = await conn.fetch("SELECT source_event_id::text AS s, speaker FROM telemetry_fact_events")
    by_source = {r["s"]: r["speaker"] for r in rows}
    return {key: by_source[source] for key, source in sources.items()}


_BEFORE = {
    "structured": "human",
    "legacy_text": "human",
    "blocks": "human",
    "meta": "injected",
    "codex": "unknown",
    "person": "human",
    "unstamped": None,
    "tool_output": "tool_result",
    "assistant": None,
    "compaction": "injected",
    "pasted_by_a_person": "human",
}
_RESTAMPED = {
    **_BEFORE,
    "structured": "task_notification",
    "legacy_text": "task_notification",
    "blocks": "task_notification",
    "meta": "task_notification",
    "codex": "task_notification",
}


async def _constraint_def(conn: Any) -> str:
    return await conn.fetchval(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = 'ck_telemetry_fact_events_speaker' "
        "AND conrelid = 'telemetry_fact_events'::regclass"
    )


async def _validated(conn: Any) -> bool:
    return await conn.fetchval(
        "SELECT convalidated FROM pg_constraint "
        "WHERE conname = 'ck_telemetry_fact_events_speaker' "
        "AND conrelid = 'telemetry_fact_events'::regclass"
    )


@_needs_db
async def test_up_restamp_down_up(conn: Any, script: ModuleType) -> None:
    import asyncpg

    down = _alembic("downgrade", PREVIOUS)
    assert down.returncode == 0, down.stderr
    try:
        sources = await _seed(conn)
        assert "task_notification" not in await _constraint_def(conn)
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE telemetry_fact_events SET speaker = 'task_notification' "
                "WHERE source_event_id = $1::uuid",
                sources["structured"],
            )
        # The script refuses to run before the migration.
        with pytest.raises(SystemExit, match="migration 030"):
            await script.run(conn, since=None, until=None, apply=True)

        up = _alembic("upgrade", REVISION)
        assert up.returncode == 0, up.stderr
        assert "task_notification" in await _constraint_def(conn)
        assert await _validated(conn) is True
        # The migration itself rewrites no rows.
        assert await _speakers(conn, sources) == _BEFORE

        dry = await script.run(conn, since=None, until=None, batch_size=2, window_days=7)
        assert dry.updated == 0
        assert sum(dry.matched.values()) == 5
        assert dry.matched == {"human": 3, "injected": 1, "unknown": 1}
        assert await _speakers(conn, sources) == _BEFORE

        applied = await script.run(
            conn, since=None, until=None, batch_size=2, window_days=7, apply=True
        )
        assert applied.updated == 5 and applied.lost == 0
        assert applied.windows > 1
        assert await _speakers(conn, sources) == _RESTAMPED

        # Re-runnable: nothing left to do.
        again = await script.run(conn, since=None, until=None, apply=True)
        assert again.updated == 0
        assert await _speakers(conn, sources) == _RESTAMPED

        down = _alembic("downgrade", PREVIOUS)
        assert down.returncode == 0, down.stderr
        cleared = {k: (None if v == "task_notification" else v) for k, v in _RESTAMPED.items()}
        assert await _speakers(conn, sources) == cleared
        assert "task_notification" not in await _constraint_def(conn)
        assert await _validated(conn) is True
    finally:
        up = _alembic("upgrade", "head")
        assert up.returncode == 0, up.stderr
    assert await conn.fetchval("SELECT version_num FROM alembic_version") == _head()


@_needs_db
async def test_restamp_respects_the_time_bounds(conn: Any, script: ModuleType) -> None:
    sources = await _seed(conn)
    # Only the first two shapes (days 0 and 4) fall inside [T0, T0 + 5d).
    stats = await script.run(
        conn, since=_T0, until=_T0 + timedelta(days=5), window_days=1, apply=True
    )
    assert stats.updated == 2
    got = await _speakers(conn, sources)
    assert got["structured"] == got["legacy_text"] == "task_notification"
    assert got["blocks"] == "human"


@_needs_db
async def test_restamp_leaves_a_row_ingest_moved_on(conn: Any, script: ModuleType) -> None:
    """The UPDATE matches only the speaker the page read (optimistic)."""
    sources = await _seed(conn)
    page_sql = script._PAGE_SQL

    class _Racing:
        """Re-stamps one candidate between the page read and the update."""

        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

        async def fetch(self, sql: str, *args: Any) -> Any:
            rows = await self._inner.fetch(sql, *args)
            if sql == page_sql:
                await self._inner.execute(
                    "UPDATE telemetry_fact_events SET speaker = 'teammate' "
                    "WHERE source_event_id = $1::uuid",
                    sources["structured"],
                )
            return rows

    stats = await script.run(_Racing(conn), since=None, until=None, apply=True)
    assert stats.updated == 4 and stats.lost == 1
    assert (await _speakers(conn, sources))["structured"] == "teammate"


@_needs_db
async def test_upgrade_is_rerunnable(conn: Any) -> None:
    """A boot killed after the DDL but before the stamp re-runs it cleanly."""
    stamp = _alembic("stamp", PREVIOUS)
    assert stamp.returncode == 0, stamp.stderr
    again = _alembic("upgrade", "head")
    assert again.returncode == 0, again.stderr
    assert "task_notification" in await _constraint_def(conn)
    assert await conn.fetchval("SELECT version_num FROM alembic_version") == _head()


@_needs_db
async def test_a_lock_timeout_surfaces_as_lock_not_available(conn: Any) -> None:
    """A reader holding one chunk past ``lock_timeout`` fails the boot with the real error.

    The timeout reset used to run in ``finally:`` on the aborted transaction,
    so the boot log said ``InFailedSQLTransactionError`` and hid the lock.
    """
    import asyncio

    import asyncpg

    await _seed(conn)
    chunk = await conn.fetchval("SELECT show_chunks('telemetry_fact_events')::text LIMIT 1")
    assert chunk
    stamp = _alembic("stamp", PREVIOUS)
    assert stamp.returncode == 0, stamp.stderr
    holder = await asyncpg.connect(_plain_dsn())
    try:
        tx = holder.transaction()
        await tx.start()
        await holder.execute(f"LOCK TABLE {chunk} IN ACCESS SHARE MODE")
        blocked = await asyncio.to_thread(_alembic, "upgrade", REVISION)
        await tx.rollback()
    finally:
        await holder.close()
    try:
        assert blocked.returncode != 0
        assert "LockNotAvailable" in blocked.stderr, blocked.stderr[-2000:]
        assert "InFailedSQLTransaction" not in blocked.stderr, blocked.stderr[-2000:]
        assert await conn.fetchval("SELECT version_num FROM alembic_version") == PREVIOUS
    finally:
        up = _alembic("upgrade", "head")
        assert up.returncode == 0, up.stderr
    assert "task_notification" in await _constraint_def(conn)
