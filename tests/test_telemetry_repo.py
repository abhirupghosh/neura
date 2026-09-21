"""Integration tests for the telemetry repositories (NEURA-644).

Exercises the real SQL against a live Postgres, mirroring the
``tests/test_code_session_repo.py`` DSN-resolution + inline-bootstrap
pattern so the suite stays independent of the Alembic toolchain. The
schema DDL mirrors migration ``052_telemetry_ingestion.py``.

Opt in by exporting any of ``TELEMETRY_TEST_DATABASE_URL`` /
``CODE_SESSION_TEST_DATABASE_URL`` / ``AGENT_ORCHESTRATOR_TEST_DATABASE_URL``
/ ``AGENT_WORKBENCH_TEST_DATABASE_URL`` / ``AGENT_WORKBENCH_DATABASE_URL`` /
``DESIGN_SYSTEM_DATABASE_URL``; otherwise every DB-backed class in this
module skips (the pure-helper and SQL-shape classes still run).

Coverage:

* :class:`TelemetryDeviceRepository`:
  - First ``register`` inserts; second ``register`` for the same
    ``(user_id, hostname)`` UPSERTs — refreshes ``last_seen_at`` and
    fills in previously-null ``os`` / ``daemon_version``.
* :class:`TelemetrySessionRepository`:
  - First ``upsert`` inserts a row; second ``upsert`` for the same
    ``(user_id, tool, external_session_id)`` preserves the earliest
    ``started_at`` and advances ``last_event_at`` via ``GREATEST``.
  - ``list_for_user`` filters by tool, paginates via the
    ``(last_event_at, id)`` keyset cursor.
* :class:`TelemetryEventRepository`:
  - ``insert_batch`` assigns contiguous 0-based ``seq`` per session and
    returns ``(accepted, deduped)``.
  - Re-uploading the same ``idempotency_key`` returns ``deduped`` count.
  - Dedupe is scoped to the session (migration 014): two users — or two
    sessions of one user — sharing an ``external_session_id`` mint the
    same ``idempotency_key`` and both keep their events.
  - A replayed batch is a true no-op; a partially-overlapping batch
    inserts only the new rows without burning ``seq`` numbers.
  - Two sessions get independent ``seq`` sequences.
  - ``list_for_session`` returns events in ``seq ASC`` order with
    keyset pagination via ``after_seq``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio

from neura.db.repositories import telemetry_repo as telemetry_repo_module
from neura.db.repositories.telemetry_repo import (
    LINEAGE_MAX_ROWS,
    LINEAGE_TIMEOUT_MS,
    EventInput,
    TelemetryDeviceRepository,
    TelemetryEventRepository,
    TelemetrySessionRepository,
    _decode_event_row,
)


def _resolve_test_dsn() -> str | None:
    for key in (
        "TELEMETRY_TEST_DATABASE_URL",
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

# Applied per-class rather than module-wide: the file also holds a few
# pure-helper / SQL-shape tests that never open a connection, and those
# must still run on a machine with no test DSN (CI sets none).
requires_db = pytest.mark.skipif(
    _DSN is None,
    reason=(
        "telemetry repo integration tests require a Postgres DSN. Set "
        "TELEMETRY_TEST_DATABASE_URL (or CODE_SESSION_TEST_DATABASE_URL / "
        "AGENT_ORCHESTRATOR_TEST_DATABASE_URL / AGENT_WORKBENCH_TEST_DATABASE_URL / "
        "AGENT_WORKBENCH_DATABASE_URL / DESIGN_SYSTEM_DATABASE_URL) to opt in."
    ),
)


# Schema bootstrap kept inline so the fixture does not depend on Alembic.
# Mirrors the DDL emitted by ``migrations_telemetry/versions/001_initial.py``
# (the post-cutover schema where the telemetry DB is a separate Postgres
# instance and ``user_id`` is a logical reference — no FK to users). The
# ``telemetry_test_users`` stub remains as a convenience so test helpers
# can satisfy ``_seed_user`` and assert cleanup semantics, but no FK
# binds the telemetry tables to it.
_BOOTSTRAP_SQL = """
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS public.telemetry_test_users (
    id VARCHAR(36) PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS public.telemetry_devices (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         VARCHAR(36) NOT NULL,
    hostname        TEXT NOT NULL,
    os              TEXT,
    daemon_version  TEXT,
    first_seen_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_telemetry_devices_user_hostname UNIQUE (user_id, hostname)
);
CREATE INDEX IF NOT EXISTS ix_telemetry_devices_user
    ON public.telemetry_devices (user_id);

CREATE TABLE IF NOT EXISTS public.telemetry_sessions (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id               VARCHAR(36) NOT NULL,
    device_id             UUID
        REFERENCES public.telemetry_devices(id) ON DELETE SET NULL,
    tool                  TEXT NOT NULL,
    external_session_id   TEXT NOT NULL,
    started_at            TIMESTAMPTZ,
    last_event_at         TIMESTAMPTZ,
    cwd                   TEXT,
    repo_owner            TEXT,
    repo_name             TEXT,
    repo_source           TEXT,
    branch                TEXT,
    base_commit           TEXT,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_telemetry_sessions_tool CHECK (tool IN ('claude', 'codex')),
    CONSTRAINT uq_telemetry_sessions_user_tool_external
        UNIQUE (user_id, tool, external_session_id)
);
CREATE INDEX IF NOT EXISTS ix_telemetry_sessions_user_last_event
    ON public.telemetry_sessions (user_id, last_event_at DESC);

CREATE TABLE IF NOT EXISTS public.telemetry_events (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id      UUID NOT NULL
        REFERENCES public.telemetry_sessions(id) ON DELETE CASCADE,
    seq             INTEGER NOT NULL,
    idempotency_key TEXT NOT NULL,
    type            TEXT NOT NULL,
    payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at     TIMESTAMPTZ NOT NULL,
    ingested_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_telemetry_events_type CHECK (type IN (
        'user_message', 'assistant_message', 'system_message',
        'tool_call', 'tool_result', 'subagent_spawn',
        'permission_mode_change', 'plan_update', 'interruption',
        'agent_question', 'hook_event', 'tool_denial',
        'session_meta', 'turn_context', 'mcp_call', 'attachment',
        'response_item', 'event_msg', 'exec_command_begin',
        'exec_command_end', 'patch_apply', 'reasoning', 'token_usage'
    )),
    CONSTRAINT uq_telemetry_events_seq UNIQUE (session_id, seq),
    -- Session-scoped, matching migration 014. A global key would let one
    -- user's replay silently suppress another user's events.
    CONSTRAINT uq_telemetry_events_session_idempotency
        UNIQUE (session_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS ix_telemetry_events_session_seq
    ON public.telemetry_events (session_id, seq);
"""


_TABLES = (
    "public.telemetry_events",
    "public.telemetry_sessions",
    "public.telemetry_devices",
    "public.telemetry_test_users",
)

# Derived tables, truncated alongside the raw ones when the database has
# them. They are NOT in ``_TABLES`` because ``_BOOTSTRAP_SQL`` does not
# create them: this module bootstraps its own minimal schema so it can
# run against a bare Postgres, while the migrated Timescale database also
# carries the fact tables. Left behind, fact rows survive a truncate that
# removed the raw rows they point at — which is exactly the state that
# made ``TestDerivationFailureIsolation`` fail in a way that looked like
# a production bug (``accepted == 3`` but the raw rows gone, the fact
# rows still there) rather than like leftover fixture state.
_OPTIONAL_TABLES = (
    "public.telemetry_fact_events",
    "public.telemetry_fact_sessions",
    "public.telemetry_fact_knowledge_touch",
)


async def _truncate_all(conn: asyncpg.Connection) -> None:
    """Truncate the core tables, plus any derived tables that exist."""
    present = [
        name
        for name in _OPTIONAL_TABLES
        if await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", name)
    ]
    tables = ", ".join((*_TABLES, *present))
    await conn.execute(f"TRUNCATE {tables} RESTART IDENTITY CASCADE")


_SCHEMA_INSTALLED = False


async def _init_connection(conn: asyncpg.Connection) -> None:
    """Match the telemetry pool's connection setup — i.e. do nothing.

    This used to register ``json.dumps``/``json.loads`` codecs for
    ``json``/``jsonb`` under the banner of "match the production pool".
    It did the opposite. :class:`neura.db.connection.DatabasePool` —
    which is what :mod:`neura.db.telemetry_pool` builds — passes no
    ``init`` to ``asyncpg.create_pool`` and registers no type codecs;
    only the ``agent_orchestrator`` / ``agent_workbench`` pools do.

    The mismatch silently corrupted every insert in this module.
    ``_payload_for_jsonb`` already returns a JSON **string** (asyncpg's
    default ``jsonb`` encoder wants ``str``), so a ``json.dumps``
    encoder on top of it double-encoded: ``{"uuid": "u0"}`` landed as
    the jsonb *scalar string* ``"{\\"uuid\\": \\"u0\\"}"`` instead of a
    jsonb object. ``jsonb_typeof`` said ``string``, and every
    ``payload->>'key'`` in the repository's SQL returned NULL.

    Round-tripping tests never noticed — the decoder unwrapped the
    outer layer and ``_decode_event_row`` parsed the inner string back
    into a dict — but anything asserting on SQL-side JSON extraction
    (branch lineage, tool-class filters) failed against a real DB while
    passing against fakes. Production was never affected: the real pool
    has no codec, so the bound string is parsed by Postgres into a
    genuine jsonb object.
    """
    return None


class _DatabasePoolAdapter:
    """Minimal ``DatabasePool`` facade over a raw asyncpg pool.

    Mirrors the adapter in ``tests/test_code_session_repo.py``.
    """

    dialect = "postgres"

    def __init__(self, raw_pool: asyncpg.Pool) -> None:
        self._raw = raw_pool

    @property
    def pool(self) -> asyncpg.Pool:
        return self._raw

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        from neura.db.connection import translate_placeholders

        pg_query = translate_placeholders(query, len(args))
        async with self._raw.acquire() as conn:
            rows = await conn.fetch(pg_query, *args)
            return [dict(r) for r in rows]


@pytest_asyncio.fixture()
async def pool() -> AsyncIterator[asyncpg.Pool]:
    """A pooled connection to the test database, freshly truncated.

    The truncate covers the derived ``telemetry_fact_*`` tables too (see
    :func:`_truncate_all`) so no test inherits fact rows pointing at raw
    rows a previous test's teardown removed.

    It is a whole-database truncate, so this module OWNS its ``_DSN``.
    ``tests/test_telemetry_agg_repo.py`` seeds the same table names; run
    the two modules concurrently against one database — two ``pytest``
    invocations, or ``-p xdist`` with them on different workers — and
    this fixture will wipe the other module's rows mid-test. Point
    ``TELEMETRY_TEST_DATABASE_URL`` at a per-module database if you need
    that, and keep them sequential otherwise (the default: pytest runs
    one module at a time in a single process).
    """
    global _SCHEMA_INSTALLED
    assert _DSN is not None
    pg_pool = await asyncpg.create_pool(dsn=_DSN, min_size=1, max_size=4, init=_init_connection)
    try:
        if not _SCHEMA_INSTALLED:
            async with pg_pool.acquire() as conn:
                await conn.execute(_BOOTSTRAP_SQL)
                await conn.execute(
                    "ALTER TABLE public.telemetry_sessions "
                    "ADD COLUMN IF NOT EXISTS repo_source TEXT"
                )
                # Bring the table to the shape it has AFTER the operator
                # contract step. ``_BOOTSTRAP_SQL`` is ``CREATE TABLE IF
                # NOT EXISTS``, so against a migrated database (the usual
                # case — ``TELEMETRY_TEST_DATABASE_URL`` normally points
                # at one) Alembic's table wins, and migration 014 is
                # expand-only: it adds the session-scoped unique index and
                # deliberately leaves the old global
                # ``uq_telemetry_events_idempotency`` in place so the
                # PREVIOUS release's targeted ``ON CONFLICT
                # (idempotency_key)`` keeps planning through the rolling
                # deploy. Dropping it is a separate, later operator action
                # (docs/telemetry-analytics.md §7.3) — and the cross-user
                # behaviour the session-scoped tests below assert only
                # exists once it has run. ``TestExpandPhaseRollbackSafety``
                # covers the other half: that BOTH statements plan while
                # both constraints coexist.
                await conn.execute(
                    "ALTER TABLE public.telemetry_events "
                    "DROP CONSTRAINT IF EXISTS uq_telemetry_events_idempotency"
                )
            _SCHEMA_INSTALLED = True
        async with pg_pool.acquire() as conn:
            await _truncate_all(conn)
        yield pg_pool
    finally:
        try:
            async with pg_pool.acquire() as conn:
                await _truncate_all(conn)
        finally:
            await pg_pool.close()


@pytest_asyncio.fixture()
async def repos(
    pool: asyncpg.Pool,
) -> tuple[
    TelemetryDeviceRepository,
    TelemetrySessionRepository,
    TelemetryEventRepository,
]:
    adapter = _DatabasePoolAdapter(pool)
    return (
        TelemetryDeviceRepository(adapter),  # type: ignore[arg-type]
        TelemetrySessionRepository(adapter),  # type: ignore[arg-type]
        TelemetryEventRepository(adapter),  # type: ignore[arg-type]
    )


async def _seed_user(pool: asyncpg.Pool) -> str:
    """Insert a stub user row to satisfy the FK; return its id."""
    user_id = uuid.uuid4().hex[:32]
    async with pool.acquire() as conn:
        await conn.execute("INSERT INTO public.telemetry_test_users (id) VALUES ($1)", user_id)
    return user_id


# ---------------------------------------------------------------------------
# Pure helpers (no DB)
# ---------------------------------------------------------------------------


class TestDecodeHelpers:
    def test_decode_event_row_parses_payload_string(self) -> None:
        decoded = _decode_event_row({"payload": json.dumps({"k": 1}), "seq": 0})
        assert decoded["payload"] == {"k": 1}

    def test_decode_event_row_passes_dict_through(self) -> None:
        decoded = _decode_event_row({"payload": {"k": 1}, "seq": 0})
        assert decoded["payload"] == {"k": 1}

    def test_decode_event_row_tolerates_invalid_json(self) -> None:
        decoded = _decode_event_row({"payload": "{not-json", "seq": 0})
        assert decoded["payload"] == "{not-json"  # left as-is


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------


@requires_db
class TestDeviceRegister:
    async def test_first_register_inserts(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        devices, _sessions, _events = repos
        user_id = await _seed_user(pool)
        row = await devices.register(
            user_id=user_id,
            hostname="my-mbp.local",
            os="darwin",
            daemon_version="0.1.0",
        )
        assert uuid.UUID(str(row["id"]))
        assert row["user_id"] == user_id
        assert row["hostname"] == "my-mbp.local"
        assert row["os"] == "darwin"
        assert row["daemon_version"] == "0.1.0"
        assert row["first_seen_at"] is not None
        assert row["last_seen_at"] is not None

    async def test_second_register_heartbeats_and_fills_nulls(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        devices, _sessions, _events = repos
        user_id = await _seed_user(pool)
        # First call with only hostname — os / daemon_version left null.
        first = await devices.register(user_id=user_id, hostname="my-mbp.local")
        assert first["os"] is None
        assert first["daemon_version"] is None

        # Second call from a daemon that now knows its version.
        second = await devices.register(
            user_id=user_id,
            hostname="my-mbp.local",
            os="darwin",
            daemon_version="0.2.0",
        )
        # Same row (UPSERT, not new insert).
        assert second["id"] == first["id"]
        assert second["first_seen_at"] == first["first_seen_at"]
        assert second["last_seen_at"] >= first["last_seen_at"]
        # Null fields backfilled.
        assert second["os"] == "darwin"
        assert second["daemon_version"] == "0.2.0"

    async def test_get_for_user_returns_only_matching_pair(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        devices, _sessions, _events = repos
        u1 = await _seed_user(pool)
        u2 = await _seed_user(pool)
        await devices.register(user_id=u1, hostname="h1")
        await devices.register(user_id=u2, hostname="h1")
        row = await devices.get_for_user(user_id=u1, hostname="h1")
        assert row is not None
        assert row["user_id"] == u1


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


@requires_db
class TestSessionUpsert:
    async def test_first_upsert_inserts_row(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        row = await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="sess-abc",
            started_at=t0,
            last_event_at=t0,
        )
        assert uuid.UUID(str(row["id"]))
        assert row["tool"] == "claude"
        assert row["external_session_id"] == "sess-abc"
        assert row["started_at"] == t0
        assert row["last_event_at"] == t0

    async def test_second_upsert_advances_last_event_at_via_greatest(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        t1 = t0 + timedelta(minutes=5)
        first = await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="sess-abc",
            started_at=t0,
            last_event_at=t0,
        )
        second = await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="sess-abc",
            started_at=t1,
            last_event_at=t1,
        )
        assert second["id"] == first["id"]
        assert second["started_at"] == t0
        assert second["last_event_at"] == t1  # GREATEST advanced

    async def test_late_earlier_event_updates_started_at(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        t1 = t0 + timedelta(minutes=5)
        await sessions.upsert(
            user_id=user_id,
            tool="codex",
            external_session_id="sess-late",
            started_at=t1,
            last_event_at=t1,
        )

        second = await sessions.upsert(
            user_id=user_id,
            tool="codex",
            external_session_id="sess-late",
            started_at=t0,
            last_event_at=t0,
        )

        assert second["started_at"] == t0
        assert second["last_event_at"] == t1

    async def test_out_of_order_last_event_at_does_not_regress(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t1 = datetime(2026, 5, 29, 10, 5, tzinfo=UTC)
        t0 = t1 - timedelta(minutes=5)
        await sessions.upsert(
            user_id=user_id, tool="claude", external_session_id="s", last_event_at=t1
        )
        second = await sessions.upsert(
            user_id=user_id, tool="claude", external_session_id="s", last_event_at=t0
        )
        assert second["last_event_at"] == t1

    async def test_get_for_user_returns_none_for_other_owner(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, _events = repos
        u1 = await _seed_user(pool)
        u2 = await _seed_user(pool)
        row = await sessions.upsert(user_id=u1, tool="claude", external_session_id="s")
        assert await sessions.get_for_user(session_id=str(row["id"]), user_id=u2) is None
        assert await sessions.get_for_user(session_id=str(row["id"]), user_id=u1) is not None


@requires_db
class TestSessionListAndPaginate:
    async def test_list_filters_by_tool(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        await sessions.upsert(
            user_id=user_id, tool="claude", external_session_id="c1", last_event_at=t0
        )
        await sessions.upsert(
            user_id=user_id, tool="codex", external_session_id="x1", last_event_at=t0
        )
        claude_rows = await sessions.list_for_user(user_id=user_id, tool="claude")
        assert len(claude_rows) == 1
        assert claude_rows[0]["tool"] == "claude"

    async def test_summary_view_projects_list_columns_only(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="summary-list",
            started_at=datetime(2026, 5, 29, 9, 59, tzinfo=UTC),
            last_event_at=datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
        )

        full_row = (await sessions.list_for_user(user_id=user_id))[0]
        summary_row = (await sessions.list_for_user(user_id=user_id, view="summary"))[0]

        assert {"device_id", "base_commit", "created_at"}.issubset(full_row)
        # The point of the summary view is that it is *narrower* than the
        # full row, not that it is frozen: the sessions list has since
        # grown a fork indicator (``kind`` / ``parent_external_id``), a
        # display ``nick`` and a ``first_prompt_preview``, all of which
        # the list UI renders per row. Keep the assertion exact so a new
        # column has to be added here deliberately, and keep asserting
        # that the heavy full-row-only columns stay out.
        assert set(summary_row) == {
            "id",
            "tool",
            "external_session_id",
            "started_at",
            "last_event_at",
            "cwd",
            "repo_owner",
            "repo_name",
            "branch",
            "kind",
            "nick",
            "parent_external_id",
            "first_prompt_preview",
        }
        assert not {"device_id", "base_commit", "created_at"} & set(summary_row)
        assert summary_row["external_session_id"] == "summary-list"

    async def test_list_paginates_via_keyset_cursor(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        base = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        for i in range(5):
            await sessions.upsert(
                user_id=user_id,
                tool="claude",
                external_session_id=f"s{i}",
                last_event_at=base + timedelta(minutes=i),
            )
        # First page of 2 — newest first.
        page1 = await sessions.list_for_user(user_id=user_id, limit=2)
        assert len(page1) == 2
        assert page1[0]["external_session_id"] == "s4"
        assert page1[1]["external_session_id"] == "s3"

        # Second page using the last row as cursor.
        page2 = await sessions.list_for_user(
            user_id=user_id,
            limit=2,
            before_last_event_at=page1[-1]["last_event_at"],
            before_id=str(page1[-1]["id"]),
        )
        assert len(page2) == 2
        assert page2[0]["external_session_id"] == "s2"
        assert page2[1]["external_session_id"] == "s1"


@requires_db
class TestSessionRepoRollups:
    async def test_list_repos_includes_unattributed_bucket(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        repo_session = await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="repo-session",
            last_event_at=t0,
        )
        await sessions.upsert(
            user_id=user_id,
            tool="codex",
            external_session_id="unattributed-session",
            last_event_at=t0 - timedelta(minutes=5),
        )
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE public.telemetry_sessions SET repo_name = $1 WHERE id = $2",
                "neura",
                repo_session["id"],
            )

        rows = await sessions.list_repos_for_user(user_id=user_id)

        assert [row["repo_key"] for row in rows] == ["neura", "__none__"]
        assert rows[0]["session_count"] == 1
        assert rows[0]["tools"] == ["claude"]
        assert rows[1]["session_count"] == 1
        assert rows[1]["tools"] == ["codex"]


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


def _ev(
    session_id: str,
    key: str,
    *,
    type: str = "user_message",  # noqa: A002 - mirrors column name
    occurred_at: datetime | None = None,
    payload: dict | None = None,
) -> EventInput:
    return EventInput(
        session_id=session_id,
        type=type,
        payload=payload or {},
        occurred_at=occurred_at or datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
        idempotency_key=key,
    )


@requires_db
class TestEventBatchInsert:
    async def test_empty_batch_returns_zero(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, _sessions, events_repo = repos
        result = await events_repo.insert_batch([])
        assert result.accepted == 0
        assert result.deduped == 0

    async def test_assigns_contiguous_seq(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])
        result = await events_repo.insert_batch([_ev(sid, "k0"), _ev(sid, "k1"), _ev(sid, "k2")])
        assert result.accepted == 3
        assert result.deduped == 0
        rows = await events_repo.list_for_session(session_id=sid)
        assert [r["seq"] for r in rows] == [0, 1, 2]
        assert [r["idempotency_key"] for r in rows] == ["k0", "k1", "k2"]

    async def test_replay_dedupes_on_idempotency_key(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])
        await events_repo.insert_batch([_ev(sid, "k0"), _ev(sid, "k1")])
        # Second batch overlaps the first two and adds two new.
        result = await events_repo.insert_batch(
            [_ev(sid, "k0"), _ev(sid, "k1"), _ev(sid, "k2"), _ev(sid, "k3")]
        )
        assert result.accepted == 2
        assert result.deduped == 2
        # seq stays contiguous across batches.
        rows = await events_repo.list_for_session(session_id=sid)
        assert [r["seq"] for r in rows] == [0, 1, 2, 3]

    async def test_per_session_seq_independence(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        s1 = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        s2 = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s2")
        sid1, sid2 = str(s1["id"]), str(s2["id"])
        await events_repo.insert_batch(
            [
                _ev(sid1, "a0"),
                _ev(sid2, "b0"),
                _ev(sid1, "a1"),
                _ev(sid2, "b1"),
            ]
        )
        rows1 = await events_repo.list_for_session(session_id=sid1)
        rows2 = await events_repo.list_for_session(session_id=sid2)
        assert [r["seq"] for r in rows1] == [0, 1]
        assert [r["seq"] for r in rows2] == [0, 1]
        assert [r["idempotency_key"] for r in rows1] == ["a0", "a1"]
        assert [r["idempotency_key"] for r in rows2] == ["b0", "b1"]

    async def test_same_idempotency_key_for_two_users_both_insert(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        # Migration 014. The daemon's idempotency_key hashes
        # (external_session_id, type, occurred_at, intrinsic_id) — no
        # user id. Two laptops that saw the same external_session_id (a
        # copied ~/.claude, a restored image, a shared pairing host)
        # therefore mint the SAME key. Under the old global UNIQUE the
        # second user's events were silently counted as deduped and
        # dropped. Both must now land.
        _devices, sessions, events_repo = repos
        user_a = await _seed_user(pool)
        user_b = await _seed_user(pool)
        shared_external = "collided-session-uuid"
        session_a = await sessions.upsert(
            user_id=user_a, tool="claude", external_session_id=shared_external
        )
        session_b = await sessions.upsert(
            user_id=user_b, tool="claude", external_session_id=shared_external
        )
        sid_a, sid_b = str(session_a["id"]), str(session_b["id"])
        # telemetry_sessions is unique on (user_id, tool,
        # external_session_id), so the collision never reaches the
        # session row itself.
        assert sid_a != sid_b

        result_a = await events_repo.insert_batch([_ev(sid_a, "identical-key")])
        result_b = await events_repo.insert_batch([_ev(sid_b, "identical-key")])
        assert (result_a.accepted, result_a.deduped) == (1, 0)
        assert (result_b.accepted, result_b.deduped) == (1, 0)

        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT session_id FROM public.telemetry_events "
                "WHERE idempotency_key = 'identical-key'"
            )
        assert len(rows) == 2
        assert {str(r["session_id"]) for r in rows} == {sid_a, sid_b}

    async def test_same_idempotency_key_in_two_sessions_of_one_user_both_insert(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        # The same scoping rule within one tenant: one user running both
        # CLIs can collide a key across tools.
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        claude = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="shared")
        codex = await sessions.upsert(user_id=user_id, tool="codex", external_session_id="shared")
        sid_claude, sid_codex = str(claude["id"]), str(codex["id"])
        assert sid_claude != sid_codex

        first = await events_repo.insert_batch([_ev(sid_claude, "dup")])
        second = await events_repo.insert_batch([_ev(sid_codex, "dup")])
        assert (first.accepted, first.deduped) == (1, 0)
        assert (second.accepted, second.deduped) == (1, 0)

        async with pool.acquire() as conn:
            count = await conn.fetchval(
                "SELECT count(*) FROM public.telemetry_events WHERE idempotency_key = 'dup'"
            )
        assert count == 2

    async def test_replayed_batch_is_a_true_no_op(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        # The daemon re-ships overlapping 5-minute windows, so a full
        # replay is the common case, not the edge case. It must not
        # burn seq numbers, duplicate raw rows, or double-derive facts.
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])
        batch = [_ev(sid, "k0"), _ev(sid, "k1"), _ev(sid, "k2")]

        first = await events_repo.insert_batch(batch)
        assert (first.accepted, first.deduped) == (3, 0)

        async with pool.acquire() as conn:
            raw_before = await conn.fetchval("SELECT count(*) FROM public.telemetry_events")
            facts_before = await conn.fetchval("SELECT count(*) FROM telemetry_fact_events")

        replay = await events_repo.insert_batch(batch)
        assert (replay.accepted, replay.deduped) == (0, 3)

        async with pool.acquire() as conn:
            raw_after = await conn.fetchval("SELECT count(*) FROM public.telemetry_events")
            facts_after = await conn.fetchval("SELECT count(*) FROM telemetry_fact_events")
        assert raw_after == raw_before == 3
        assert facts_after == facts_before

        rows = await events_repo.list_for_session(session_id=sid)
        assert [r["seq"] for r in rows] == [0, 1, 2]
        assert [r["idempotency_key"] for r in rows] == ["k0", "k1", "k2"]

    async def test_partial_duplicate_batch_inserts_only_the_new_rows(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        # Overlapping windows are partial, not total. The duplicate must
        # not consume a seq number — a gap would read downstream as a
        # dropped event.
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])
        await events_repo.insert_batch([_ev(sid, "k0"), _ev(sid, "k1")])

        overlap = await events_repo.insert_batch([_ev(sid, "k1"), _ev(sid, "k2"), _ev(sid, "k3")])
        assert (overlap.accepted, overlap.deduped) == (2, 1)

        rows = await events_repo.list_for_session(session_id=sid)
        assert [r["seq"] for r in rows] == [0, 1, 2, 3]
        assert [r["idempotency_key"] for r in rows] == ["k0", "k1", "k2", "k3"]

    async def test_duplicate_keys_within_one_batch_count_once(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        # Pins the in-batch ``seen_new_keys`` path: a key repeated inside
        # a single batch is caught before the INSERT, so the multi-VALUES
        # statement never self-conflicts.
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])

        result = await events_repo.insert_batch([_ev(sid, "k0"), _ev(sid, "k0")])
        assert (result.accepted, result.deduped) == (1, 1)

        rows = await events_repo.list_for_session(session_id=sid)
        assert [r["seq"] for r in rows] == [0]

    async def test_missing_session_marks_batch_deduped(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, _sessions, events_repo = repos
        nonexistent = str(uuid.uuid4())
        result = await events_repo.insert_batch([_ev(nonexistent, "k0"), _ev(nonexistent, "k1")])
        assert result.accepted == 0
        assert result.deduped == 2

    async def test_payload_round_trips(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])
        payload = {"tool": "Edit", "params": {"file": "x.py"}, "nested": {"a": [1, 2]}}
        await events_repo.insert_batch([_ev(sid, "k0", type="tool_call", payload=payload)])
        rows = await events_repo.list_for_session(session_id=sid)
        assert rows[0]["payload"] == payload

    async def test_cwd_without_git_remote_does_not_raise(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """Catchup rows often have cwd but no git remote.

        That used to bind Python None as ``$3 IS NOT NULL`` and 500 with
        ``IndeterminateDatatypeError``.
        """
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s-cwd")
        sid = str(session["id"])
        result = await events_repo.insert_batch(
            [_ev(sid, "k-cwd", payload={"cwd": "/home/abhirup/code/old-project"})]
        )
        assert result.accepted == 1
        assert result.deduped == 0

    async def test_list_for_session_filters_by_tool_class(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])
        await events_repo.insert_batch(
            [
                _ev(
                    sid,
                    "k0",
                    type="tool_call",
                    payload={"name": "Bash", "input": {"cmd": "pwd"}},
                ),
                _ev(
                    sid,
                    "k1",
                    type="tool_call",
                    payload={"name": "Edit", "input": {"file_path": "x.py"}},
                ),
            ]
        )

        rows = await events_repo.list_for_session(session_id=sid, tool_class="shell")

        assert [row["idempotency_key"] for row in rows] == ["k0"]

    async def test_list_for_session_tool_class_keeps_derived_event_types(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="codex", external_session_id="s1")
        sid = str(session["id"])
        await events_repo.insert_batch(
            [
                _ev(sid, "k0", type="mcp_call", payload={"payload": {"name": "mcp__figma__use"}}),
                _ev(sid, "k1", type="plan_update", payload={"payload": {"name": "update_plan"}}),
                _ev(sid, "k2", type="subagent_spawn", payload={"payload": {"name": "spawn_agent"}}),
                _ev(sid, "k3", type="tool_call", payload={"payload": {"name": "Bash"}}),
            ]
        )

        mcp_rows = await events_repo.list_for_session(session_id=sid, tool_class="mcp")
        plan_rows = await events_repo.list_for_session(session_id=sid, tool_class="plan")
        subagent_rows = await events_repo.list_for_session(session_id=sid, tool_class="subagent")

        assert [row["idempotency_key"] for row in mcp_rows] == ["k0"]
        assert [row["idempotency_key"] for row in plan_rows] == ["k1"]
        assert [row["idempotency_key"] for row in subagent_rows] == ["k2"]

    async def test_list_for_session_filters_grok_tool_calls_by_class(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="grok", external_session_id="s1")
        sid = str(session["id"])
        await events_repo.insert_batch(
            [
                _ev(
                    sid,
                    "k0",
                    type="tool_call",
                    payload={
                        "type": "assistant",
                        "tool_calls": [
                            {
                                "name": "read_file",
                                "arguments": {"target_file": "src/neura/main.py"},
                            }
                        ],
                    },
                ),
                _ev(
                    sid,
                    "k1",
                    type="tool_call",
                    payload={
                        "type": "assistant",
                        "tool_calls": [
                            {
                                "name": "str_replace",
                                "arguments": {"target_file": "src/neura/main.py"},
                            }
                        ],
                    },
                ),
                _ev(
                    sid,
                    "k2",
                    type="user_message",
                    payload={"content": "please inspect this"},
                ),
            ]
        )

        unfiltered = await events_repo.list_for_session(session_id=sid)
        reads = await events_repo.list_for_session(session_id=sid, tool_class="file_read")
        edits = await events_repo.list_for_session(session_id=sid, tool_class="file_edit")

        assert [row["idempotency_key"] for row in unfiltered] == ["k0", "k1", "k2"]
        assert [row["idempotency_key"] for row in reads] == ["k0"]
        assert [row["idempotency_key"] for row in edits] == ["k1"]


@requires_db
class TestDerivationFailureIsolation:
    """Characterisation tests for the ADR-0023 Decision 3 contract.

    The raw ``telemetry_events`` insert is the durable write; the
    Phase 2 fact projection is a best-effort derivative. Three failure
    modes are isolated by savepoints and per-session transactions, and
    all three are pinned here against a real Postgres — a mock cannot
    tell the difference between "the savepoint rolled back" and "the
    transaction is aborted and every later statement raises
    ``InFailedSQLTransaction``", which is exactly the distinction
    these tests exist to prove.
    """

    async def test_one_unparsable_event_does_not_fail_the_batch(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        # ``payload=None`` is the documented "flat-out malformed input
        # is allowed to raise" case (derivation/event.py). The raw
        # insert survives it — ``_payload_for_jsonb`` coerces a
        # non-dict to ``{}`` — but ``derive()`` gets ``None`` and
        # raises on ``.get``.
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])
        batch = [
            _ev(sid, "k0"),
            EventInput(
                session_id=sid,
                type="user_message",
                payload=None,  # type: ignore[arg-type]
                occurred_at=datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
                idempotency_key="k1",
            ),
            _ev(sid, "k2"),
        ]

        result = await events_repo.insert_batch(batch)

        assert result.accepted == 3
        assert result.deduped == 0
        assert result.derivation_failures == 1

        rows = await events_repo.list_for_session(session_id=sid)
        assert [r["seq"] for r in rows] == [0, 1, 2]
        assert [r["idempotency_key"] for r in rows] == ["k0", "k1", "k2"]

        async with pool.acquire() as conn:
            fact_count = await conn.fetchval(
                "SELECT count(*) FROM telemetry_fact_events WHERE session_id = $1",
                session["id"],
            )
            # The transaction was NOT aborted: the shape rollup runs
            # *after* the derivation failure, in the same transaction
            # and on the same cursor. If the failure had poisoned the
            # tx, this row would be missing.
            shape_count = await conn.fetchval(
                "SELECT count(*) FROM telemetry_fact_sessions WHERE session_id = $1",
                session["id"],
            )
        assert fact_count == 2
        assert shape_count == 1

    async def test_fact_insert_constraint_violation_keeps_the_raw_rows(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Derivation succeeds for every event, but one fact violates
        # ck_telemetry_fact_events_skill_source. The INSERT is a single
        # multi-VALUES statement, so *all* the fact rows are lost —
        # and the SAVEPOINT is what keeps that from taking the raw
        # rows (and the rest of the transaction) with it.
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])
        batch = [_ev(sid, "k0"), _ev(sid, "k1"), _ev(sid, "k2")]

        real_derive = telemetry_repo_module.derive
        poisoned: list[str] = []

        def _poisoned_derive(**kwargs: object):
            fact = real_derive(**kwargs)  # type: ignore[arg-type]
            fact.skill_source = "bogus"  # violates the CHECK
            poisoned.append(str(kwargs["event_id"]))
            return fact

        monkeypatch.setattr(telemetry_repo_module, "derive", _poisoned_derive)

        result = await events_repo.insert_batch(batch)

        assert result.accepted == 3
        # The poison actually fired — without this the
        # ``fact_count == 0`` below could be green for the wrong
        # reason. (A clean batch of these three events writes 3 fact
        # rows; see test_replayed_batch_is_a_true_no_op.)
        assert len(poisoned) == 3
        # derive() itself never raised — this is the insert-side
        # failure mode, not the per-event one.
        assert result.derivation_failures == 0

        rows = await events_repo.list_for_session(session_id=sid)
        assert [r["idempotency_key"] for r in rows] == ["k0", "k1", "k2"]

        async with pool.acquire() as conn:
            fact_count = await conn.fetchval(
                "SELECT count(*) FROM telemetry_fact_events WHERE session_id = $1",
                session["id"],
            )
            # A statement issued *after* the rolled-back savepoint, on
            # the same cursor: proof the transaction is usable, not
            # aborted.
            shape_count = await conn.fetchval(
                "SELECT count(*) FROM telemetry_fact_sessions WHERE session_id = $1",
                session["id"],
            )
        assert fact_count == 0
        assert shape_count == 1

    async def test_one_bad_session_does_not_affect_another_sessions_events(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # ``insert_batch`` groups by session and gives each group its
        # own transaction. A *fatal* error in one group (one that
        # escapes the savepoint handlers entirely) therefore cannot
        # roll back a sibling session's committed rows.
        #
        # Note: ``insert_batch`` does not swallow such an error, so the
        # surviving group has to be the one that ran *first*. That is
        # the same boundary either way — the assertion is that group 1
        # committed independently of group 2's fate.
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        good = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="good")
        bad = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="bad")
        good_sid = str(good["id"])
        bad_sid = str(bad["id"])

        real_payload_for_jsonb = telemetry_repo_module._payload_for_jsonb

        def _exploding_payload_for_jsonb(payload: dict) -> str:
            if isinstance(payload, dict) and payload.get("boom"):
                raise RuntimeError("simulated fatal encode failure")
            return real_payload_for_jsonb(payload)

        monkeypatch.setattr(
            telemetry_repo_module, "_payload_for_jsonb", _exploding_payload_for_jsonb
        )

        with pytest.raises(RuntimeError, match="simulated fatal encode failure"):
            await events_repo.insert_batch(
                [
                    _ev(good_sid, "g0"),
                    _ev(good_sid, "g1"),
                    _ev(bad_sid, "b0", payload={"boom": True}),
                ]
            )

        async with pool.acquire() as conn:
            good_count = await conn.fetchval(
                "SELECT count(*) FROM public.telemetry_events WHERE session_id = $1",
                good["id"],
            )
            bad_count = await conn.fetchval(
                "SELECT count(*) FROM public.telemetry_events WHERE session_id = $1",
                bad["id"],
            )
        assert good_count == 2
        assert bad_count == 0


@requires_db
class TestEventListPagination:
    async def test_after_seq_skips_already_seen(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])
        await events_repo.insert_batch([_ev(sid, f"k{i}") for i in range(5)])
        rest = await events_repo.list_for_session(session_id=sid, after_seq=1)
        assert [r["seq"] for r in rest] == [2, 3, 4]

    async def test_limit_truncates(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])
        await events_repo.insert_batch([_ev(sid, f"k{i}") for i in range(5)])
        page = await events_repo.list_for_session(session_id=sid, limit=2)
        assert [r["seq"] for r in page] == [0, 1]

    async def test_event_type_filter_keeps_keyset_order(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])
        await events_repo.insert_batch(
            [
                _ev(sid, "k0", type="user_message"),
                _ev(sid, "k1", type="tool_call"),
                _ev(sid, "k2", type="tool_result"),
                _ev(sid, "k3", type="tool_call"),
            ]
        )

        page = await events_repo.list_for_session(
            session_id=sid,
            after_seq=1,
            event_type="tool_call",
        )

        assert [r["seq"] for r in page] == [3]

    async def test_list_lineage_projects_uuid_and_parent_uuid(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        # Project 031: the branch classifier needs the whole session's
        # lineage, projected out of the payload without dragging the
        # payload itself back.
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s1")
        sid = str(session["id"])
        await events_repo.insert_batch(
            [
                _ev(sid, "k0", payload={"uuid": "u0", "parentUuid": None, "text": "hi"}),
                _ev(sid, "k1", payload={"uuid": "u1", "parentUuid": "u0"}),
                # No lineage keys at all — the Codex/Grok payload shape.
                _ev(sid, "k2", payload={"text": "no lineage"}),
            ]
        )

        rows = await events_repo.list_lineage_for_session(session_id=sid)

        # ``type`` and ``is_sidechain`` feed rules (e3)/(e4) of the branch
        # classifier. ``isSidechain`` projects to JSON *text*, so the
        # classifier parses "true"/"false" rather than a bool.
        # ``occurred_at`` is selected too — rule (e2) of the classifier
        # needs the wall-clock gap between adjacent events. ``_ev``
        # stamps every event with the same default instant.
        expected_at = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        assert [dict(r) for r in rows] == [
            {
                "seq": 0,
                "type": "user_message",
                "occurred_at": expected_at,
                "uuid": "u0",
                "parent_uuid": None,
                "is_sidechain": None,
            },
            {
                "seq": 1,
                "type": "user_message",
                "occurred_at": expected_at,
                "uuid": "u1",
                "parent_uuid": "u0",
                "is_sidechain": None,
            },
            {
                "seq": 2,
                "type": "user_message",
                "occurred_at": expected_at,
                "uuid": None,
                "parent_uuid": None,
                "is_sidechain": None,
            },
        ]
        # Payload is deliberately NOT selected. It still detoasts to serve
        # ``payload->>``, so the row cap and statement timeout on this
        # method — not the projection list — are what bound the read.
        assert all("payload" not in r for r in rows)

    async def test_list_lineage_returns_nothing_past_the_row_cap(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        # A lineage cut mid-session would read the truncation boundary as
        # a pile of abandoned branches, so over-cap degrades to "no
        # lineage" (everything active) rather than to a partial answer.
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="cap")
        sid = str(session["id"])
        await events_repo.insert_batch(
            [_ev(sid, f"k{i}", payload={"uuid": f"u{i}"}) for i in range(5)]
        )

        assert await events_repo.list_lineage_for_session(session_id=sid, limit=2) == []
        assert len(await events_repo.list_lineage_for_session(session_id=sid, limit=5)) == 5

    async def test_list_lineage_scopes_to_one_session(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        s_a = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="a")
        s_b = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="b")
        sid_a, sid_b = str(s_a["id"]), str(s_b["id"])
        await events_repo.insert_batch([_ev(sid_a, "ka", payload={"uuid": "ua"})])
        await events_repo.insert_batch([_ev(sid_b, "kb", payload={"uuid": "ub"})])

        rows_a = await events_repo.list_lineage_for_session(session_id=sid_a)
        rows_b = await events_repo.list_lineage_for_session(session_id=sid_b)

        assert [r["uuid"] for r in rows_a] == ["ua"]
        assert [r["uuid"] for r in rows_b] == ["ub"]


# ---------------------------------------------------------------------------
# In-session payload search — SQL shape + timeout contract (no DB)
# ---------------------------------------------------------------------------


class _QueryCanceledError(Exception):
    """Stands in for asyncpg's ``QueryCanceledError``, matched by name."""


class _StubSearchRepo(TelemetryEventRepository):
    """Records what ``_execute_timed`` was handed, without a connection.

    ``_execute_timed`` is the method's only DB seam, so stubbing it
    exercises everything around it — the SQL text, the argument order,
    the snippet post-processing, and the cancel handling — with no
    Postgres at all.
    """

    def __init__(self, rows: list[dict] | None = None, raises: BaseException | None = None) -> None:
        # Deliberately no ``super().__init__``: there is no pool to bind.
        self.calls: list[tuple[str, tuple, int]] = []
        self._rows = rows or []
        self._raises = raises

    async def _execute_timed(  # type: ignore[override]
        self, query: str, args: tuple = (), *, timeout_ms: int
    ) -> list[dict]:
        self.calls.append((query, args, timeout_ms))
        if self._raises is not None:
            raise self._raises
        return list(self._rows)


class TestSearchInSessionSqlShape:
    async def test_short_query_does_no_db_work(self) -> None:
        repo = _StubSearchRepo()

        found = await repo.search_in_session(session_id="s1", query=" a ")

        assert found.rows == []
        assert found.scan == "skipped"
        assert repo.calls == []

    async def test_sql_shape_and_argument_order(self) -> None:
        repo = _StubSearchRepo(
            rows=[
                {
                    "id": "evt-1",
                    "seq": 7,
                    "type": "tool_call",
                    "occurred_at": datetime(2026, 5, 29, tzinfo=UTC),
                    "match_pos": 3,
                    "snippet": '{"cmd":  "bash -lc ls"}',
                }
            ]
        )

        found = await repo.search_in_session(
            session_id="s1", query="Bash", after_seq=4, limit=25, timeout_ms=1234
        )

        assert found.scan == "complete"
        sql, args, timeout_ms = repo.calls[0]
        assert "FROM telemetry_events" in sql
        assert "WHERE session_id = %s AND seq > %s" in sql
        assert "payload::text ILIKE %s ESCAPE '\\'" in sql
        assert "ORDER BY seq ASC LIMIT %s" in sql
        assert sql.count("%s") == 6
        # Lowered needle twice (position + substring offset), then the
        # keyset + pattern + limit.
        assert args == ("bash", "bash", "s1", 4, "%Bash%", 25)
        assert timeout_ms == 1234

    async def test_snippet_is_collapsed_and_offset_indexes_into_it(self) -> None:
        repo = _StubSearchRepo(
            rows=[
                {
                    "id": "evt-1",
                    "seq": 7,
                    "type": "tool_call",
                    "occurred_at": None,
                    "match_pos": 10,
                    "snippet": '{"cmd":\n\n  "bash -lc ls"}',
                }
            ]
        )

        found = await repo.search_in_session(session_id="s1", query="bash")

        row = found.rows[0]
        assert row["snippet"] == '{"cmd": "bash -lc ls"}'
        assert row["snippet_offset"] == row["snippet"].index("bash")
        assert row["seq"] == 7
        assert "match_pos" not in row

    async def test_clipped_window_is_marked_with_ellipses(self) -> None:
        # match_pos past the 120-char lead ⇒ left edge moved; a
        # full-width window ⇒ more text after it.
        raw = "x" * 200 + "bash" + "y" * 116
        repo = _StubSearchRepo(
            rows=[
                {
                    "id": "evt-1",
                    "seq": 1,
                    "type": "tool_call",
                    "occurred_at": None,
                    "match_pos": 500,
                    "snippet": raw,
                }
            ]
        )

        found = await repo.search_in_session(session_id="s1", query="bash")

        snippet = found.rows[0]["snippet"]
        assert snippet.startswith("…")
        assert snippet.endswith("…")
        assert found.rows[0]["snippet_offset"] == snippet.index("bash")

    async def test_offset_is_in_utf16_code_units_not_code_points(self) -> None:
        # The sole consumer is JavaScript ``String.slice``, which indexes
        # UTF-16. Each astral character before the match costs one extra
        # code unit, so a Python code-point offset lands the highlight
        # short — here five units short, mid-word.
        repo = _StubSearchRepo(
            rows=[
                {
                    "id": "evt-1",
                    "seq": 3,
                    "type": "assistant_message",
                    "occurred_at": None,
                    "match_pos": 1,
                    "snippet": "🎉🎉🎉🎉🎉 result: foobar tail",
                }
            ]
        )

        found = await repo.search_in_session(session_id="s1", query="foobar")

        row = found.rows[0]
        snippet = row["snippet"]
        # What JS would do with the reported offset/length.
        units = snippet.encode("utf-16-le")
        start = row["snippet_offset"] * 2
        end = start + row["match_length"] * 2
        assert units[start:end].decode("utf-16-le") == "foobar"
        # ...and it is NOT the code-point index, which is what broke.
        assert row["snippet_offset"] != snippet.index("foobar")

    async def test_match_length_measures_the_collapsed_needle(self) -> None:
        # The snippet is whitespace-collapsed before the search, so a
        # query with a run of whitespace matches a SHORTER run than the
        # raw query. Reporting the raw length over-runs the highlight.
        repo = _StubSearchRepo(
            rows=[
                {
                    "id": "evt-1",
                    "seq": 4,
                    "type": "assistant_message",
                    "occurred_at": None,
                    "match_pos": 1,
                    "snippet": "foo bar baz",
                }
            ]
        )

        found = await repo.search_in_session(session_id="s1", query="foo  bar")

        row = found.rows[0]
        assert row["match_length"] == len("foo bar")
        start = row["snippet_offset"]
        assert row["snippet"][start : start + row["match_length"]] == "foo bar"

    async def test_lost_match_reports_negative_offset_with_a_length(self) -> None:
        repo = _StubSearchRepo(
            rows=[
                {
                    "id": "evt-1",
                    "seq": 5,
                    "type": "assistant_message",
                    "occurred_at": None,
                    "match_pos": 1,
                    "snippet": "nothing relevant here",
                }
            ]
        )

        found = await repo.search_in_session(session_id="s1", query="bash")

        assert found.rows[0]["snippet_offset"] == -1
        assert found.rows[0]["match_length"] == 4

    async def test_canceled_scan_returns_timed_out_instead_of_raising(self) -> None:
        repo = _StubSearchRepo(raises=_QueryCanceledError("canceling statement"))

        found = await repo.search_in_session(session_id="s1", query="bash")

        assert found.rows == []
        assert found.scan == "timed_out"

    async def test_non_cancel_error_still_propagates(self) -> None:
        repo = _StubSearchRepo(raises=RuntimeError("boom"))

        with pytest.raises(RuntimeError, match="boom"):
            await repo.search_in_session(session_id="s1", query="bash")


# ---------------------------------------------------------------------------
# Rewind lineage — SQL shape, row cap and timeout contract (no DB)
# ---------------------------------------------------------------------------


class TestListLineageSqlShape:
    """``list_lineage_for_session`` is a scan wearing a point-read's clothes.

    ``payload`` is TOASTed JSONB, so ``payload->>'uuid'`` detoasts and
    decompresses every row in the session; the narrow projection list
    does not make the read narrow. The route calls it on every page of
    the reader, so an unbounded, untimed version could pin a pool
    connection long after the client gave up. These pin the bounds.
    """

    async def test_projects_the_columns_the_classifier_reads(self) -> None:
        repo = _StubSearchRepo(rows=[{"seq": 0, "uuid": "u0"}])

        await repo.list_lineage_for_session(session_id="s1")

        sql, args, timeout_ms = repo.calls[0]
        assert "payload->>'uuid' AS uuid" in sql
        assert "payload->>'parentUuid' AS parent_uuid" in sql
        # Rules (e3)/(e4): without these the classifier cannot tell a
        # rewind from a hook line or a subagent sidechain.
        assert "payload->>'isSidechain' AS is_sidechain" in sql
        assert "SELECT seq, type, " in sql
        assert "WHERE session_id = %s ORDER BY seq ASC LIMIT %s" in sql
        assert args == ("s1", LINEAGE_MAX_ROWS + 1)
        assert timeout_ms == LINEAGE_TIMEOUT_MS

    async def test_runs_under_a_statement_timeout(self) -> None:
        # Regression: this used to go through ``_execute``, which sets no
        # statement_timeout, so a slow scan could not be aborted at all.
        repo = _StubSearchRepo(rows=[])

        await repo.list_lineage_for_session(session_id="s1", timeout_ms=999)

        assert repo.calls[0][2] == 999

    async def test_canceled_scan_degrades_to_no_lineage(self) -> None:
        # Empty lineage ⇒ ``classify_branches`` says "unavailable" ⇒ the
        # reader shows every event as active. Failing toward "all real
        # work" is the whole point.
        repo = _StubSearchRepo(raises=_QueryCanceledError("canceling statement"))

        assert await repo.list_lineage_for_session(session_id="s1") == []

    async def test_non_cancel_error_still_propagates(self) -> None:
        repo = _StubSearchRepo(raises=RuntimeError("boom"))

        with pytest.raises(RuntimeError, match="boom"):
            await repo.list_lineage_for_session(session_id="s1")

    async def test_over_cap_returns_nothing_rather_than_a_partial_lineage(self) -> None:
        # Over-fetch by one detects truncation. A lineage cut mid-session
        # would read the cut as a pile of abandoned branches, so a
        # partial answer is worse than no answer.
        repo = _StubSearchRepo(rows=[{"seq": i, "uuid": f"u{i}"} for i in range(4)])

        assert await repo.list_lineage_for_session(session_id="s1", limit=3) == []
        assert len(await repo.list_lineage_for_session(session_id="s1", limit=4)) == 4


class TestMigration014IndexRebuild:
    """Migration ``014`` is expand-only and must stay that way.

    Two hazards, both reproduced by the pre-merge adversarial review
    (``docs/reviews/2026-09-21-feat-transcripts-1c-ingest-hardening-adversarial.md``):

    1. Dropping ``uq_telemetry_events_idempotency`` in the same release
       as the code that stops needing it breaks the *previous* release,
       which still emits the targeted ``ON CONFLICT (idempotency_key)``.
       Railway serves the old replica until the new one is healthy, so
       every ingest POST in that window 500s — and a rollback leaves
       ingest failing indefinitely. The drop is an operator contract
       step in a later release, never a statement in this file.
    2. ``CREATE INDEX CONCURRENTLY`` is unbounded in wall time and runs
       under the container's ``timeout 90``. Without a server-side
       budget the client is killed while the backend keeps building,
       orphaning a ``ShareUpdateExclusiveLock`` that the next boot
       attempt queues behind. So the builds carry ``lock_timeout`` +
       ``statement_timeout``, and a build that does not fit is logged
       and skipped rather than failing the deploy — safe precisely
       because nothing is dropped.

    An interrupted build also leaves an INVALID index under the target
    name, which ``IF NOT EXISTS`` would then skip; the sweep is what
    makes the retry real.
    """

    def test_migration_is_expand_only_and_bounded(self) -> None:
        """Source-level pin of the contract — runs in CI, no DB needed."""
        source = (
            Path(__file__).resolve().parents[1]
            / "src/neura/db/migrations_telemetry/versions/014_scope_event_idempotency.py"
        ).read_text()
        code = re.sub(r'"""(?:.|\n)*?"""', "", source)

        # (1) Expand-only: the global constraint is never dropped here.
        assert "DROP CONSTRAINT" not in code
        assert "ALTER TABLE telemetry_events" not in code

        # (2) Both CONCURRENTLY builds run under a server-side budget, set
        #     before either of them is issued.
        lock_timeout = code.index("SET lock_timeout")
        statement_timeout = code.index("SET statement_timeout")
        build = code.index("CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS")
        drift_build = code.index("CREATE INDEX CONCURRENTLY IF NOT EXISTS")
        assert lock_timeout < build
        assert statement_timeout < build
        assert lock_timeout < drift_build
        assert statement_timeout < drift_build

        # A failed build must not abort the migration.
        assert "except Exception as exc:  # noqa: BLE001 — deliberately non-fatal" in code

        # The invalid-index sweep precedes each CONCURRENTLY build.
        assert "i.indisvalid" in source
        assert "index_validity(name) is False" in source
        assert "DROP INDEX CONCURRENTLY IF EXISTS" in source
        assert code.index("_drop_if_invalid(name)") < code.index("op.execute(ddl)")

        # ``DROP INDEX CONCURRENTLY`` is refused inside a ``DO $$`` body
        # (it is a transaction block), so the check must stay client-side.
        # Docstrings were stripped above — several of them say "DO $$"
        # while explaining precisely why none is emitted.
        assert "DO $$" not in code

    def test_upgrade_skips_a_build_it_cannot_finish(self, monkeypatch) -> None:  # noqa: ANN001
        """A timed-out index build is logged, swept and tolerated.

        The alternative — raising — is what turned a slow
        ``CONCURRENTLY`` into a dead deploy. Safe only because 014 drops
        nothing: the old global constraint still enforces uniqueness, so
        a missing replacement index costs a prefetch plan, not a
        contract.
        """
        path = (
            Path(__file__).resolve().parents[1]
            / "src/neura/db/migrations_telemetry/versions/014_scope_event_idempotency.py"
        )
        # Loaded by path: the module name starts with a digit, so it is
        # not importable as a dotted name.
        spec = importlib.util.spec_from_file_location("_mig014", path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        executed: list[str] = []

        def fake_execute(sql: str) -> None:
            executed.append(sql)
            if "CONCURRENTLY IF NOT EXISTS" in sql:
                raise RuntimeError("canceling statement due to statement timeout")

        monkeypatch.setattr(mod.op, "execute", fake_execute)
        monkeypatch.setattr(mod, "index_validity", lambda _name: None)

        assert mod._build_index("some_idx", "CREATE INDEX CONCURRENTLY IF NOT EXISTS x") is False
        # The budget is restored and the caller keeps going — no raise.
        assert any("CONCURRENTLY IF NOT EXISTS" in sql for sql in executed)

    @requires_db
    async def test_invalid_index_is_rebuilt_rather_than_skipped(self, pool: asyncpg.Pool) -> None:
        """The Postgres behaviour the guard exists for, end to end."""
        name = f"ix_fixer_{uuid.uuid4().hex[:8]}"
        table = f"t_fixer_{uuid.uuid4().hex[:8]}"
        validity = (
            "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
            "WHERE c.relname = $1"
        )
        async with pool.acquire() as conn:
            await conn.execute(f"CREATE TABLE {table} (a int)")
            try:
                await conn.execute(f"INSERT INTO {table} VALUES (1), (1)")
                with pytest.raises(asyncpg.UniqueViolationError):
                    await conn.execute(f"CREATE UNIQUE INDEX CONCURRENTLY {name} ON {table}(a)")
                assert await conn.fetchval(validity, name) is False

                # The naive retry reports success and changes nothing.
                await conn.execute(
                    f"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table}(a)"
                )
                assert await conn.fetchval(validity, name) is False

                # The migration's sweep + rebuild leaves it enforcing.
                await conn.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
                await conn.execute(
                    f"DELETE FROM {table} WHERE ctid = (SELECT max(ctid) FROM {table})"
                )
                await conn.execute(
                    f"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table}(a)"
                )
                assert await conn.fetchval(validity, name) is True
            finally:
                await conn.execute(f"DROP TABLE IF EXISTS {table} CASCADE")


class TestExpandPhaseRollbackSafety:
    """The previous release must keep working against the 014 schema.

    ``origin/main``'s ``_insert_session_batch`` emits the *targeted*
    ``ON CONFLICT (idempotency_key) DO NOTHING``. Postgres has to infer
    an arbiter index on that column alone, so dropping
    ``uq_telemetry_events_idempotency`` makes the statement unplannable
    (SQLSTATE 42P10, ``InvalidColumnReferenceError``) — not a row error,
    a *planning* error on every single ingest INSERT.

    Railway keeps the previous deployment serving until the new one
    passes ``/health``, and Alembic runs at new-container start, so the
    old replica is guaranteed to serve some ingest against the new
    schema. If 014 dropped the constraint, that window would be 100%
    5xx — and, worse, redeploying the previous image afterwards would
    leave ingest failing indefinitely with no automated way back.

    Hence expand/contract: 014 adds, the operator drops later. These
    tests pin both halves of what makes that safe.
    """

    def test_migration_014_leaves_the_global_constraint_in_place(self) -> None:
        source = (
            Path(__file__).resolve().parents[1]
            / "src/neura/db/migrations_telemetry/versions/014_scope_event_idempotency.py"
        ).read_text()
        code = re.sub(r'"""(?:.|\n)*?"""', "", source)
        assert "DROP CONSTRAINT" not in code

    def test_shipped_insert_uses_an_untargeted_on_conflict(self) -> None:
        """Untargeted plans under BOTH schema shapes; targeted does not."""
        source = (
            Path(__file__).resolve().parents[1] / "src/neura/db/repositories/telemetry_repo.py"
        ).read_text()
        code = re.sub(r'"""(?:.|\n)*?"""', "", source)
        assert "ON CONFLICT (idempotency_key)" not in code
        assert "ON CONFLICT DO NOTHING " in code

    @requires_db
    async def test_both_clauses_plan_while_both_constraints_coexist(
        self, pool: asyncpg.Pool
    ) -> None:
        """The expand-phase schema, reproduced on a throwaway table.

        Asserts the property the rolling deploy depends on: with the
        session-scoped unique index added and the global constraint still
        present, the OLD targeted statement and the NEW untargeted one
        both plan. Then drops the global constraint — the operator
        contract step — and shows the old statement stops planning, which
        is exactly why the drop cannot ship in this release.
        """
        table = f"t_expand_{uuid.uuid4().hex[:8]}"
        async with pool.acquire() as conn:
            await conn.execute(
                f"CREATE TABLE {table} ("
                "  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),"
                "  session_id UUID NOT NULL,"
                "  idempotency_key TEXT NOT NULL,"
                "  CONSTRAINT uq_expand_global UNIQUE (idempotency_key),"
                "  CONSTRAINT uq_expand_scoped UNIQUE (session_id, idempotency_key)"
                ")"
            )
            old_stmt = (
                f"INSERT INTO {table} (session_id, idempotency_key) VALUES ($1, $2) "
                "ON CONFLICT (idempotency_key) DO NOTHING"
            )
            new_stmt = (
                f"INSERT INTO {table} (session_id, idempotency_key) VALUES ($1, $2) "
                "ON CONFLICT DO NOTHING"
            )
            sid = str(uuid.uuid4())
            try:
                await conn.execute(old_stmt, sid, "k-old")
                await conn.execute(new_stmt, sid, "k-new")
                # Replays of both are no-ops, not errors.
                await conn.execute(old_stmt, sid, "k-old")
                await conn.execute(new_stmt, sid, "k-new")
                assert await conn.fetchval(f"SELECT count(*) FROM {table}") == 2

                # The contract step.
                await conn.execute(f"ALTER TABLE {table} DROP CONSTRAINT uq_expand_global")
                with pytest.raises(asyncpg.InvalidColumnReferenceError):
                    await conn.execute(old_stmt, sid, "k-after")
                # The shipped statement is unaffected.
                await conn.execute(new_stmt, sid, "k-after")
                assert await conn.fetchval(f"SELECT count(*) FROM {table}") == 3
            finally:
                await conn.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
