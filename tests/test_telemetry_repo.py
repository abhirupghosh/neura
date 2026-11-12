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

import ast
import importlib.util
import json
import os
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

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
from neura.telemetry.chat_network import session_identity_from_payloads
from neura.telemetry.repo_catalog import (
    canonical_name_sql,
    canonicalize,
    is_canonical_sql,
    matches_repo_sql,
)
from neura.telemetry.session_lineage import is_top_level_sql, launched_sql, lineage_parent_sql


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
    CONSTRAINT ck_telemetry_sessions_tool
        CHECK (tool IN ('claude', 'codex', 'grok', 'cursor', 'devin')),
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
-- No separate (session_id, seq) index: migration 034 dropped it as a
-- duplicate of uq_telemetry_events_seq.
"""

# Everything migrations 004-011 added on top of `001_initial`, expressed
# idempotently so it is a no-op against an already-migrated database.
#
# `_BOOTSTRAP_SQL` mirrors 001 only, and it drifted: against a bare
# Postgres every session query in this module died on `column "kind" does
# not exist`, and the session-list query in particular took the
# undefined-table retry and never exercised the fact JOIN it exists to
# test. Keeping this next to the bootstrap rather than inline in the
# fixture is what makes the drift visible the next time a migration adds
# a column the repositories project.
_BOOTSTRAP_LATER_MIGRATIONS_SQL = """
-- 008_chat_network + 009_file_access_and_repo_source
ALTER TABLE public.telemetry_sessions
    ADD COLUMN IF NOT EXISTS kind                 TEXT,
    ADD COLUMN IF NOT EXISTS family_id            TEXT,
    ADD COLUMN IF NOT EXISTS parent_external_id   TEXT,
    ADD COLUMN IF NOT EXISTS workflow_id          TEXT,
    ADD COLUMN IF NOT EXISTS nick                 TEXT,
    ADD COLUMN IF NOT EXISTS agent_path           TEXT,
    ADD COLUMN IF NOT EXISTS originator           TEXT,
    ADD COLUMN IF NOT EXISTS github_issue         TEXT,
    ADD COLUMN IF NOT EXISTS first_speaker        TEXT,
    ADD COLUMN IF NOT EXISTS first_prompt_preview TEXT,
    ADD COLUMN IF NOT EXISTS repo_source          TEXT;

CREATE INDEX IF NOT EXISTS ix_telemetry_sessions_parent
    ON public.telemetry_sessions (user_id, tool, parent_external_id);

CREATE TABLE IF NOT EXISTS public.telemetry_session_edges (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         VARCHAR(36) NOT NULL,
    tool            TEXT NOT NULL,
    src_external_id TEXT NOT NULL,
    dst_external_id TEXT NOT NULL,
    rel             TEXT NOT NULL,
    via             TEXT,
    label           TEXT,
    occurred_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_telemetry_session_edges_link
        UNIQUE (user_id, tool, src_external_id, dst_external_id, rel)
);

-- 029_workflow_run_kind (the audit table the lineage sweep records its
-- Codex kind corrections in)
CREATE TABLE IF NOT EXISTS public.telemetry_session_kind_corrections (
    session_id    UUID NOT NULL,
    reason        TEXT NOT NULL,
    previous_kind TEXT,
    new_kind      TEXT NOT NULL,
    corrected_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_telemetry_session_kind_corrections PRIMARY KEY (session_id, reason)
);

-- 031_session_lineage (two nullable columns, nothing else)
ALTER TABLE public.telemetry_sessions
    ADD COLUMN IF NOT EXISTS parent_via      TEXT,
    ADD COLUMN IF NOT EXISTS lineage_root_id UUID;

-- 011_knowledge_touch_and_session_repos
CREATE TABLE IF NOT EXISTS public.telemetry_session_repos (
    session_id  UUID NOT NULL
        REFERENCES public.telemetry_sessions(id) ON DELETE CASCADE,
    repo_owner  TEXT NOT NULL DEFAULT '',
    repo_name   TEXT NOT NULL,
    role        TEXT NOT NULL,
    source      TEXT,
    first_seen  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_telemetry_session_repos PRIMARY KEY (session_id, repo_name)
);

-- 003_tool_taxonomy. Seeded from the migration's own tuple below rather
-- than a copy of it, so the two can never disagree.
CREATE TABLE IF NOT EXISTS public.tool_taxonomy (
    provider            TEXT NOT NULL,
    tool_name_raw       TEXT NOT NULL,
    tool_name_canonical TEXT NOT NULL,
    category            TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (provider, tool_name_raw),
    CONSTRAINT ck_tool_taxonomy_category CHECK (category IN (
        'shell', 'filesystem', 'search', 'agent', 'plan',
        'network', 'mcp', 'other'
    ))
);

"""

# The ``telemetry_fact_sessions`` columns the session list projects, plus
# migration 004's three NOT NULL-without-default columns.
#
# Deliberately NOT part of the bootstrap above: this module's stance (see
# ``_OPTIONAL_TABLES``) is that the fact tables exist only on a migrated
# database, and the derivation tests depend on that — they exercise the
# writer, which needs the real ~30-column table, and a partial stand-in
# would break them rather than help. So the list tests that need the JOIN
# create this for their own duration and drop it again — *only* when the
# database did not already have it (see ``_fact_table``).
#
# ``user_id`` / ``provider`` / ``started_at`` are carried even though the
# list projects none of them, so that :meth:`_fact` writes one INSERT that
# satisfies both this stand-in and the migrated table. Without them the
# same INSERT raised ``NotNullViolationError`` against every migrated
# database — the module's own documented common case.
_FACT_SESSIONS_REQUIRED_COLUMNS = ("session_id", "user_id", "provider", "started_at")
_FACT_SESSIONS_DROP_SQL = "DROP TABLE IF EXISTS public.telemetry_fact_sessions"
_FACT_SESSIONS_STUB_SQL = """
CREATE TABLE IF NOT EXISTS public.telemetry_fact_sessions (
    session_id          UUID PRIMARY KEY
        REFERENCES public.telemetry_sessions(id) ON DELETE CASCADE,
    user_id             VARCHAR(36) NOT NULL,
    provider            TEXT NOT NULL,
    started_at          TIMESTAMPTZ NOT NULL,
    duration_sec        INTEGER,
    user_turn_count     INTEGER NOT NULL DEFAULT 0,
    tool_calls          INTEGER NOT NULL DEFAULT 0,
    hook_block_count    INTEGER NOT NULL DEFAULT 0,
    tool_denial_count   INTEGER NOT NULL DEFAULT 0,
    interruption_count  INTEGER NOT NULL DEFAULT 0,
    stuck_loop_detected BOOLEAN NOT NULL DEFAULT FALSE
);
"""


@asynccontextmanager
async def _fact_sessions_stub(pool: Any) -> AsyncIterator[None]:
    """Guarantee ``telemetry_fact_sessions`` exists, undoing only our own work.

    The drop is conditional on *this helper* having created the table.
    ``TELEMETRY_TEST_DATABASE_URL`` normally points at a migrated database
    (the ``pool`` fixture says so itself), where ``CREATE TABLE IF NOT
    EXISTS`` is a no-op and the table being dropped would be Alembic's —
    taking every later derivation test in the session down with it
    ("relation does not exist") and costing the operator an
    ``alembic -c alembic_telemetry.ini upgrade head`` to get it back.
    """
    pre_existing = bool(
        await pool.fetchval("SELECT to_regclass('public.telemetry_fact_sessions') IS NOT NULL")
    )
    if not pre_existing:
        await pool.execute(_FACT_SESSIONS_STUB_SQL)
    try:
        yield
    finally:
        if not pre_existing:
            await pool.execute(_FACT_SESSIONS_DROP_SQL)


async def _seed_tool_taxonomy(conn: asyncpg.Connection) -> None:
    """Fill ``tool_taxonomy`` from migration 003's own seed tuple.

    Imported rather than transcribed: a copied table would drift from the
    shipped taxonomy silently, and the tool-class filters under test read
    the real one.
    """
    # `import_module` rather than an `import` statement: the module name
    # starts with a digit, which the statement form cannot spell.
    migration = importlib.import_module("neura.db.migrations_telemetry.versions.003_tool_taxonomy")
    seed = getattr(migration, "_TAXONOMY_SEED", ())
    if not seed:
        return
    await conn.executemany(
        "INSERT INTO public.tool_taxonomy "
        "(provider, tool_name_raw, tool_name_canonical, category) "
        "VALUES ($1, $2, $3, $4) ON CONFLICT (provider, tool_name_raw) DO NOTHING",
        seed,
    )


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
    "public.telemetry_session_edges",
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
                await conn.execute(_BOOTSTRAP_LATER_MIGRATIONS_SQL)
                await _seed_tool_taxonomy(conn)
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


async def _reroot(pool: asyncpg.Pool, sessions: TelemetrySessionRepository) -> None:
    """Refresh every session's materialized root, as ingest does per batch."""
    ids = [str(r["id"]) for r in await pool.fetch("SELECT id FROM public.telemetry_sessions")]
    await sessions.refresh_lineage_roots(ids)


def _reroot_before_reads(pool: asyncpg.Pool, sessions: TelemetrySessionRepository) -> None:
    """Make the read methods refresh roots first: the seeded rows are 'ingested'.

    These tests seed with ``upsert``, which does not re-root (ingest calls
    ``refresh_lineage_roots`` after its upserts). The incremental refresh is
    tested on its own in ``TestLineageRootsAgainstPostgres``.
    """
    for name in ("list_for_user", "list_repos_for_user", "count_for_user", "list_children"):
        original = getattr(sessions, name)

        async def wrapped(*args: Any, _original: Any = original, **kwargs: Any) -> Any:
            await _reroot(pool, sessions)
            return await _original(*args, **kwargs)

        setattr(sessions, name, wrapped)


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
class TestSessionListRollUpAgainstPostgres:
    """The roll-up predicate, executed — not substring-matched.

    `TestSessionListSqlShape` asserts the generated string. These cases run
    it: the LEFT JOIN onto `telemetry_fact_sessions`, the LEFT JOIN LATERAL
    child count and the correlated `NOT EXISTS` all have to survive contact
    with a planner, and the roll-up's whole contract is about which rows come
    back — a thing no substring can express.
    """

    @pytest_asyncio.fixture(autouse=True)
    async def _rerooting(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _reroot_before_reads(pool, repos[1])

    @pytest_asyncio.fixture(autouse=True)
    async def _fact_table(self, pool: asyncpg.Pool) -> AsyncIterator[None]:
        """Create the projected fact columns for this class, then drop them.

        Scoped rather than bootstrapped: the derivation tests need the real
        ~30-column table or none at all, and leaving a ten-column stand-in
        behind would break them on the next test in the module. A table the
        database already had is left exactly where it was — see
        :func:`_fact_sessions_stub`.
        """
        async with _fact_sessions_stub(pool):
            yield

    @staticmethod
    async def _fact(
        pool: asyncpg.Pool,
        session_id: str,
        *,
        hook_blocks: int = 0,
        turns: int = 3,
    ) -> None:
        # Every NOT NULL-without-default column of the migrated table is
        # written, so this one INSERT works against both the stand-in above
        # and Alembic's real table. See ``_FACT_SESSIONS_REQUIRED_COLUMNS``.
        await pool.execute(
            "INSERT INTO public.telemetry_fact_sessions "
            "(session_id, user_id, provider, started_at, "
            " duration_sec, user_turn_count, tool_calls, hook_block_count) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
            uuid.UUID(str(session_id)),
            "fact-fixture-user",
            "claude",
            datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
            600,
            turns,
            9,
            hook_blocks,
        )

    async def test_projects_the_fact_rollup_and_child_count(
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
        parent = await sessions.upsert(
            user_id=user_id, tool="claude", external_session_id="p1", last_event_at=t0
        )
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="c1",
            last_event_at=t0,
            identity={"parent_external_id": "p1"},
        )
        await self._fact(pool, parent["id"], hook_blocks=0, turns=7)

        rows = await sessions.list_for_user(user_id=user_id, view="summary", roll_up_children=True)

        assert [r["external_session_id"] for r in rows] == ["p1"]
        row = rows[0]
        # Every projected fact column, by name. A rename in
        # ``_SESSION_FACT_COLUMNS`` raises UndefinedColumnError here rather
        # than 500ing every ``GET /api/telemetry/sessions`` in production
        # behind a green CI run.
        assert row["duration_sec"] == 600
        assert row["user_turn_count"] == 7
        assert row["tool_calls"] == 9
        assert row["hook_block_count"] == 0
        assert row["tool_denial_count"] == 0
        assert row["interruption_count"] == 0
        assert row["stuck_loop_detected"] is False
        assert row["child_count"] == 1

    async def test_roll_up_lists_roots_and_moves_an_orphan_to_its_own_view(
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
            user_id=user_id, tool="claude", external_session_id="p1", last_event_at=t0
        )
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="c1",
            last_event_at=t0,
            identity={"parent_external_id": "p1"},
        )
        # Parent was never ingested: no page can host this agent run.
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="orphan",
            last_event_at=t0,
            identity={"parent_external_id": "never-ingested"},
        )

        rows = await sessions.list_for_user(user_id=user_id, roll_up_children=True)
        orphans = await sessions.list_for_user(user_id=user_id, roll_up_children=True, orphans=True)
        flat = await sessions.list_for_user(user_id=user_id)

        assert [r["external_session_id"] for r in rows] == ["p1"]
        assert [r["external_session_id"] for r in orphans] == ["orphan"]
        # Nothing silently disappears: every session is in exactly one of the
        # two views or on its parent's page.
        assert sorted(r["external_session_id"] for r in flat) == ["c1", "orphan", "p1"]
        by_ext = {r["external_session_id"]: r for r in flat}
        assert by_ext["c1"]["parent_listed"] is True
        assert by_ext["orphan"]["parent_listed"] is False
        assert by_ext["p1"]["parent_listed"] is False
        # The rail count promises exactly the list the toggle opens.
        assert await sessions.count_for_user(user_id=user_id, orphans=True) == len(orphans) == 1
        assert await sessions.count_for_user(user_id=user_id) == len(rows) == 1

    async def test_errored_child_surfaces_its_clean_parent(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """A root whose only match is a child is listed, the child is not.

        A spawned subagent with hook blocks under a human parent with none.
        The list used to answer "Has errors" with the child as a top-level
        row; the child belongs to the parent's page, so the parent is the
        row that matches.
        """
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        parent = await sessions.upsert(
            user_id=user_id, tool="claude", external_session_id="p1", last_event_at=t0
        )
        child = await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="c1",
            last_event_at=t0,
            identity={"parent_external_id": "p1"},
        )
        await self._fact(pool, parent["id"], hook_blocks=0)
        await self._fact(pool, child["id"], hook_blocks=3)
        # A clean family must not match.
        await sessions.upsert(
            user_id=user_id, tool="claude", external_session_id="clean", last_event_at=t0
        )

        rows = await sessions.list_for_user(user_id=user_id, roll_up_children=True, has_errors=True)

        assert [r["external_session_id"] for r in rows] == ["p1"]
        # The flat opt-out still answers per session.
        flat = await sessions.list_for_user(user_id=user_id, has_errors=True)
        assert [r["external_session_id"] for r in flat] == ["c1"]

    async def test_family_match_reaches_a_grandchild(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """workflow run -> workflow agent -> subagent: the root is still found."""
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        await sessions.upsert(
            user_id=user_id, tool="grok", external_session_id="root", last_event_at=t0
        )
        await sessions.upsert(
            user_id=user_id,
            tool="grok",
            external_session_id="wf_1",
            last_event_at=t0,
            identity={"parent_external_id": "root", "kind": "workflow_run"},
        )
        await sessions.upsert(
            user_id=user_id,
            tool="grok",
            external_session_id="agent",
            last_event_at=t0,
            identity={"parent_external_id": "wf_1", "kind": "workflow_agent"},
        )
        await sessions.upsert(
            user_id=user_id,
            tool="grok",
            external_session_id="sub",
            last_event_at=t0,
            identity={
                "parent_external_id": "agent",
                "kind": "spawned_subagent",
                "github_issue": "abhirupghosh/neura#7",
            },
        )

        rows = await sessions.list_for_user(
            user_id=user_id, roll_up_children=True, has_issue_ref=True
        )
        assert [r["external_session_id"] for r in rows] == ["root"]
        # Nothing below the root is a row in either view.
        assert (
            await sessions.list_for_user(user_id=user_id, roll_up_children=True, orphans=True) == []
        )
        # Each level is one hop of the tree endpoint.
        kids = await sessions.list_children(user_id=user_id, tool="grok", parent_external_id="wf_1")
        assert [k["external_session_id"] for k in kids] == ["agent"]
        assert kids[0]["child_count"] == 1
        tops = await sessions.resolve_family_tops([str(k["id"]) for k in kids])
        root_row = (await sessions.list_for_user(user_id=user_id, roll_up_children=True))[0]
        assert tops == {str(kids[0]["id"]): str(root_row["id"])}

    async def test_child_in_another_repo_surfaces_its_parent_under_that_repo(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """A subagent that ran in a sibling worktree, under a parent in the main repo."""
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="p1",
            last_event_at=t0,
            identity={"repo_name": "neura"},
        )
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="c1",
            last_event_at=t0,
            identity={"parent_external_id": "p1", "repo_name": "transcripts-ia"},
        )

        rows = await sessions.list_for_user(
            user_id=user_id, repo_name="transcripts-ia", roll_up_children=True
        )

        assert [r["external_session_id"] for r in rows] == ["p1"]

    async def test_a_memory_parent_leaves_its_child_an_orphan(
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
        # A `memory:` row is never listed and has no page to host a child, so
        # the child heads its family and is listed with the orphans.
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="memory:abc",
            last_event_at=t0,
        )
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="c1",
            last_event_at=t0,
            identity={"parent_external_id": "memory:abc"},
        )

        assert await sessions.list_for_user(user_id=user_id, roll_up_children=True) == []
        orphans = await sessions.list_for_user(user_id=user_id, roll_up_children=True, orphans=True)
        assert [r["external_session_id"] for r in orphans] == ["c1"]

    async def test_a_program_started_session_is_an_orphan(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """``codex exec`` with nothing linking it to a session: the orphans view."""
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        await sessions.upsert(
            user_id=user_id,
            tool="codex",
            external_session_id="exec-1",
            last_event_at=t0,
            identity={"originator": "codex_exec"},
        )
        # Its own subagent folds under it, in the orphans view too.
        await sessions.upsert(
            user_id=user_id,
            tool="codex",
            external_session_id="exec-1-sub",
            last_event_at=t0,
            identity={"parent_external_id": "exec-1", "kind": "spawned_subagent"},
        )
        await sessions.upsert(
            user_id=user_id,
            tool="codex",
            external_session_id="desktop",
            last_event_at=t0,
            identity={"originator": "Codex Desktop"},
        )

        rows = await sessions.list_for_user(user_id=user_id, roll_up_children=True)
        orphans = await sessions.list_for_user(user_id=user_id, roll_up_children=True, orphans=True)

        assert [r["external_session_id"] for r in rows] == ["desktop"]
        assert [r["external_session_id"] for r in orphans] == ["exec-1"]
        assert orphans[0]["originator"] == "codex_exec"

    async def test_family_match_pages_on_the_roots_own_position(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """Roots found through a child page by their own ``(last_event_at, id)``.

        Six families, every root clean and every root's newest child errored,
        children newer than any root. Paged two at a time the roots come
        back exactly once each, in the roots' own order, and no child ever.
        """
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        for i in range(6):
            root = await sessions.upsert(
                user_id=user_id,
                tool="claude",
                external_session_id=f"r{i}",
                last_event_at=t0 + timedelta(minutes=i),
            )
            child = await sessions.upsert(
                user_id=user_id,
                tool="claude",
                external_session_id=f"r{i}-c",
                last_event_at=t0 + timedelta(hours=1, minutes=i),
                identity={"parent_external_id": f"r{i}"},
            )
            await self._fact(pool, root["id"], hook_blocks=0)
            await self._fact(pool, child["id"], hook_blocks=1)

        seen: list[str] = []
        cursor: tuple[datetime | None, str | None] = (None, None)
        for _ in range(4):
            page = await sessions.list_for_user(
                user_id=user_id,
                roll_up_children=True,
                has_errors=True,
                limit=2,
                before_last_event_at=cursor[0],
                before_id=cursor[1],
            )
            if not page:
                break
            seen.extend(r["external_session_id"] for r in page)
            cursor = (page[-1]["last_event_at"], str(page[-1]["id"]))

        assert seen == ["r5", "r4", "r3", "r2", "r1", "r0"]

    async def test_repo_rollup_counts_top_level_rows(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """The header/facet count must describe the list beneath it."""
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="p1",
            last_event_at=t0,
            identity={"repo_name": "neura"},
        )
        for i in range(3):
            await sessions.upsert(
                user_id=user_id,
                tool="claude",
                external_session_id=f"c{i}",
                last_event_at=t0,
                identity={"parent_external_id": "p1", "repo_name": "neura"},
            )
        # Never listed, and so never counted.
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="memory:zzz",
            last_event_at=t0,
            identity={"repo_name": "neura"},
        )

        rollup = {r["repo_key"]: r for r in await sessions.list_repos_for_user(user_id=user_id)}
        listed = await sessions.list_for_user(
            user_id=user_id, repo_name="neura", roll_up_children=True
        )

        assert rollup["neura"]["session_count"] == 4  # parent + 3 children
        assert rollup["neura"]["root_session_count"] == len(listed) == 1
        assert rollup["neura"]["orphan_root_count"] == 0

    async def test_repo_rollup_counts_families_with_a_member_in_the_repo(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """A parent whose children worked elsewhere counts there too, once.

        Subagents change repo constantly: a worktree sibling directory derives
        its own ``repo_name`` and a child with no recoverable cwd lands in the
        ``__none__`` bucket. The list answers those repos with the parent (the
        family match), so the rail has to count the parent there, once per
        family however many children worked there.
        """
        _devices, sessions, _events = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="p1",
            last_event_at=t0,
            identity={"repo_name": "neura"},
        )
        # Two children in a *different* repo…
        for ext in ("c-other", "c-other-2"):
            await sessions.upsert(
                user_id=user_id,
                tool="claude",
                external_session_id=ext,
                last_event_at=t0,
                identity={"parent_external_id": "p1", "repo_name": "neura-frontend"},
            )
        # …a child in a directory that is no catalog repository (unattributed)…
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="c-junk",
            last_event_at=t0,
            identity={"parent_external_id": "p1", "repo_name": "workspace"},
        )
        # …a child with no recoverable repo at all…
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="c-none",
            last_event_at=t0,
            identity={"parent_external_id": "p1"},
        )
        # …and an orphan in the frontend, which only the orphans view lists.
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="lost",
            last_event_at=t0,
            identity={"parent_external_id": "gone", "repo_name": "neura-frontend"},
        )

        rollup = {r["repo_key"]: r for r in await sessions.list_repos_for_user(user_id=user_id)}
        in_other = await sessions.list_for_user(
            user_id=user_id, repo_name="neura-frontend", roll_up_children=True
        )
        orphans_in_other = await sessions.list_for_user(
            user_id=user_id, repo_name="neura-frontend", roll_up_children=True, orphans=True
        )
        unattributed = await sessions.list_for_user(
            user_id=user_id, repo_name_is_null=True, roll_up_children=True
        )

        assert [r["external_session_id"] for r in in_other] == ["p1"]
        assert rollup["neura-frontend"]["root_session_count"] == len(in_other) == 1
        assert rollup["neura-frontend"]["orphan_root_count"] == len(orphans_in_other) == 1
        assert [r["external_session_id"] for r in unattributed] == ["p1"]
        assert rollup["__none__"]["root_session_count"] == len(unattributed) == 1
        assert "workspace" not in rollup
        assert rollup["neura"]["root_session_count"] == 1
        # The rail's orphan count follows the facets of the list it opens.
        assert (
            await sessions.count_for_user(
                user_id=user_id, repo_name="neura-frontend", orphans=True
            )
            == len(orphans_in_other)
            == 1
        )
        assert (
            await sessions.count_for_user(user_id=user_id, repo_name="neura", orphans=True)
            == 0
        )


@requires_db
class TestWorkflowRunKindAgainstPostgres:
    """Claude ``wf_<id>`` runs: ingest upgrades them, the human list leaves them out."""

    _JOURNAL = (
        {"type": "launched"},
        {"type": "started", "key": "v2:59f1", "agentId": "acaefc5d3f2b4404d"},
        {"type": "result", "key": "v2:59f1", "agentId": "acaefc5d3f2b4404d", "result": "ok"},
    )

    @pytest_asyncio.fixture(autouse=True)
    async def _fact_table(self, pool: asyncpg.Pool) -> AsyncIterator[None]:
        async with _fact_sessions_stub(pool):
            yield

    @pytest_asyncio.fixture(autouse=True)
    async def _rerooting(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _reroot_before_reads(pool, repos[1])

    async def test_ingest_upgrades_a_stored_human_root_and_never_downgrades(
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
        t0 = datetime(2026, 10, 5, 9, 0, tzinfo=UTC)
        # What the previous release stored for a journal batch.
        legacy = {"kind": "human_root"}
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="wf_1",
            last_event_at=t0,
            identity=legacy,
        )
        # The next journal batch, classified by this release.
        row = await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="wf_1",
            last_event_at=t0 + timedelta(minutes=1),
            identity=session_identity_from_payloads(
                list(self._JOURNAL), atomic_id="wf_1", tool="claude"
            ),
        )
        assert row["kind"] == "workflow_run"
        # A release still writing the old classification cannot lower it.
        row = await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="wf_1",
            last_event_at=t0 + timedelta(minutes=2),
            identity=legacy,
        )
        assert row["kind"] == "workflow_run"

    async def test_rolled_up_list_and_repo_counts_leave_workflow_runs_out(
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
        t0 = datetime(2026, 10, 5, 9, 0, tzinfo=UTC)

        async def upsert(ext: str, **identity: str) -> None:
            await sessions.upsert(
                user_id=user_id,
                tool=identity.pop("tool", "claude"),
                external_session_id=ext,
                last_event_at=t0,
                identity=identity,
            )

        # A person's session with no repository (the "unattributed" bucket) ...
        await upsert("bed5f243-bc78-4ac4-81eb-f9514597b3eb", kind="human_root")
        # ... the workflow run it launched, which names no parent and no repo ...
        await upsert("wf_1", kind="workflow_run")
        # ... a Grok workflow agent that names the run as its parent ...
        await upsert("g-agent", kind="workflow_agent", parent_external_id="wf_g", tool="grok")
        await upsert("wf_g", kind="workflow_run", tool="grok")
        # ... and an orphaned human-root row nothing else claims.
        await upsert("orphan", kind="human_root", parent_external_id="never-ingested")

        # The list people read holds only the session a person started.
        rolled = await sessions.list_for_user(user_id=user_id, roll_up_children=True)
        assert [r["external_session_id"] for r in rolled] == [
            "bed5f243-bc78-4ac4-81eb-f9514597b3eb",
        ]
        unattributed = await sessions.list_for_user(
            user_id=user_id, repo_name_is_null=True, roll_up_children=True
        )
        assert len(unattributed) == 1
        # The runs nothing captured launched, and the orphan, are listed
        # apart; the Grok agent folds under its run.
        orphans = await sessions.list_for_user(user_id=user_id, roll_up_children=True, orphans=True)
        assert sorted(r["external_session_id"] for r in orphans) == ["orphan", "wf_1", "wf_g"]

        rollup = {r["repo_key"]: r for r in await sessions.list_repos_for_user(user_id=user_id)}
        assert rollup["__none__"]["root_session_count"] == len(unattributed) == 1
        assert rollup["__none__"]["orphan_root_count"] == len(orphans) == 3
        assert rollup["__none__"]["session_count"] == 5

        # The flat opt-out still lists every one of them.
        everything = await sessions.list_for_user(user_id=user_id)
        assert len(everything) == 5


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
        # The fact rollup is only projected when the derived table is
        # present — ``_BOOTSTRAP_SQL`` doesn't create it, so on a bare
        # Postgres the query degrades to the fact-less shape on purpose.
        has_facts = await pool.fetchval(
            "SELECT to_regclass('public.telemetry_fact_sessions') IS NOT NULL"
        )
        expected = {
            "id",
            "user_id",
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
            "github_issue",
            # Who started it, and whether its parent is on record: together
            # with ``kind`` they say whether the row is an orphan.
            "originator",
            "parent_via",
            "parent_listed",
            # Subagent rollup — always available, it's a self-lateral.
            "child_count",
        }
        if has_facts:
            expected |= {
                "duration_sec",
                # The rollup's own start: the route masks a duration measured
                # from the placeholder (it may differ from ``started_at``).
                "fact_started_at",
                "user_turn_count",
                "tool_calls",
                "hook_block_count",
                "tool_denial_count",
                "interruption_count",
                "stuck_loop_detected",
            }
        assert set(summary_row) == expected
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


@requires_db
class TestTeamScopeAgainstPostgres:
    """``user_id=None`` reads every owner's sessions (D2 team scope)."""

    async def _two_owners(
        self, pool: asyncpg.Pool, sessions: TelemetrySessionRepository
    ) -> tuple[str, str, dict, dict]:
        alice = await _seed_user(pool)
        bob = await _seed_user(pool)
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        a = await sessions.upsert(
            user_id=alice, tool="claude", external_session_id="a-root", last_event_at=t0
        )
        b = await sessions.upsert(
            user_id=bob,
            tool="claude",
            external_session_id="b-root",
            last_event_at=t0 - timedelta(minutes=1),
        )
        # Bob's subagent: rolled up under Bob's root, never under Alice's.
        await sessions.upsert(
            user_id=bob,
            tool="claude",
            external_session_id="b-child",
            last_event_at=t0 - timedelta(minutes=2),
            identity={"parent_external_id": "b-root", "kind": "spawned_subagent"},
        )
        return alice, bob, a, b

    async def test_list_for_user_none_lists_everyone(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, _events = repos
        alice, bob, _a, _b = await self._two_owners(pool, sessions)

        team = await sessions.list_for_user(user_id=None, view="summary", roll_up_children=True)
        assert [r["external_session_id"] for r in team] == ["a-root", "b-root"]
        assert {r["user_id"] for r in team} == {alice, bob}

        flat = await sessions.list_for_user(user_id=None)
        assert len(flat) == 3
        only_bob = await sessions.list_for_user(user_id=bob)
        assert {r["external_session_id"] for r in only_bob} == {"b-root", "b-child"}

    async def test_list_repos_for_user_none_rolls_up_everyone(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, _events = repos
        await self._two_owners(pool, sessions)

        rows = await sessions.list_repos_for_user(user_id=None)

        assert [row["repo_key"] for row in rows] == ["__none__"]
        assert rows[0]["session_count"] == 3
        assert rows[0]["root_session_count"] == 2

    async def test_list_summaries_by_ids(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _devices, sessions, _events = repos
        alice, bob, a, b = await self._two_owners(pool, sessions)

        rows = await sessions.list_summaries_by_ids([str(a["id"]), str(b["id"])])

        by_id = {str(r["id"]): r for r in rows}
        assert by_id[str(a["id"])]["user_id"] == alice
        assert by_id[str(b["id"])]["user_id"] == bob
        assert by_id[str(b["id"])]["child_count"] == 1
        assert "hostname" in by_id[str(a["id"])]
        assert await sessions.list_summaries_by_ids([]) == []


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

    async def test_nameless_cwd_does_not_lock_out_file_paths_fallback(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """A cwd that derives no repo must not stamp ``repo_source``.

        ``/home/dev/code`` is a clone root, not a repo. Stamping
        ``cwd_heuristic`` on the still-nameless row ranked it 2 and the
        rank-1 ``file_paths`` fallback could never fire — in the same batch
        or any later one (adversarial review 2026-09-24, blocker).
        """
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s-fp")
        sid = str(session["id"])
        touch = {
            "cwd": "/home/dev/code",
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Read",
                        "input": {"file_path": "/home/dev/code/neura-frontend/app/page.tsx"},
                    }
                ]
            },
        }
        # Batch 1: cwd only. Batch 2: the file touch.
        await events_repo.insert_batch([_ev(sid, "k-fp-0", payload={"cwd": "/home/dev/code"})])
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT repo_name, repo_source FROM telemetry_sessions WHERE id = $1::uuid", sid
            )
        assert row["repo_name"] is None
        assert row["repo_source"] is None

        await events_repo.insert_batch([_ev(sid, "k-fp-1", type="tool_call", payload=touch)])
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT repo_owner, repo_name, repo_source FROM telemetry_sessions "
                "WHERE id = $1::uuid",
                sid,
            )
            primary = await conn.fetch(
                "SELECT repo_name FROM telemetry_session_repos "
                "WHERE session_id = $1::uuid AND role = 'primary'",
                sid,
            )
        assert row["repo_name"] == "neura-frontend"
        assert row["repo_source"] == "file_paths"
        assert [r["repo_name"] for r in primary] == ["neura-frontend"]

    async def test_nameless_cwd_heuristic_row_recovers_file_paths(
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
        session = await sessions.upsert(
            user_id=user_id, tool="claude", external_session_id="s-fp-legacy"
        )
        sid = str(session["id"])
        await events_repo.insert_batch(
            [_ev(sid, "k-fp-legacy-0", payload={"cwd": "/home/dev/code"})]
        )
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE telemetry_sessions SET repo_owner = NULL, repo_name = NULL, "
                "repo_source = 'cwd_heuristic' WHERE id = $1::uuid",
                sid,
            )

        touch = {
            "cwd": "/home/dev/code",
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Read",
                        "input": {"file_path": "/home/dev/code/neura-frontend/app/page.tsx"},
                    }
                ]
            },
        }
        await events_repo.insert_batch([_ev(sid, "k-fp-legacy-1", type="tool_call", payload=touch)])

        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT repo_name, repo_source FROM telemetry_sessions WHERE id = $1::uuid",
                sid,
            )
        assert tuple(row) == ("neura-frontend", "file_paths")

    async def test_named_legacy_null_source_keeps_equal_rank_cwd(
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
        session = await sessions.upsert(
            user_id=user_id, tool="claude", external_session_id="s-legacy-null-source"
        )
        sid = str(session["id"])
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE telemetry_sessions SET repo_owner = 'abhirupghosh', "
                "repo_name = 'platform', repo_source = NULL WHERE id = $1::uuid",
                sid,
            )

        await events_repo.insert_batch(
            [
                _ev(
                    sid,
                    "k-legacy-null-source",
                    payload={"cwd": "/home/dev/code/neura-frontend"},
                )
            ]
        )

        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT repo_owner, repo_name, repo_source, cwd "
                "FROM telemetry_sessions WHERE id = $1::uuid",
                sid,
            )
        assert tuple(row) == (
            "abhirupghosh",
            "platform",
            None,
            "/home/dev/code/neura-frontend",
        )

    async def test_rank_upgrade_replaces_owner_and_primary_fanout(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """A higher-ranked name brings its own (possibly NULL) owner.

        Keeping the previous owner produced repositories that never existed
        (``alice/project-b``); keeping the previous ``primary`` fan-out row
        left ``?repo_key=<old>`` matching the session.
        """
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s-up")
        sid = str(session["id"])
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE telemetry_sessions SET repo_owner = 'alice', repo_name = 'project-a', "
                "repo_source = 'file_paths' WHERE id = $1::uuid",
                sid,
            )
            await conn.execute(
                "INSERT INTO telemetry_session_repos "
                "(session_id, repo_owner, repo_name, role, source, first_seen) "
                "VALUES ($1::uuid, 'alice', 'project-a', 'primary', 'file_paths', now())",
                sid,
            )
        await events_repo.insert_batch(
            [_ev(sid, "k-up-0", payload={"cwd": "/home/abhirup/code/project-b"})]
        )
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT repo_owner, repo_name, repo_source FROM telemetry_sessions "
                "WHERE id = $1::uuid",
                sid,
            )
            primary = await conn.fetch(
                "SELECT repo_name FROM telemetry_session_repos "
                "WHERE session_id = $1::uuid AND role = 'primary'",
                sid,
            )
        assert (row["repo_owner"], row["repo_name"], row["repo_source"]) == (
            None,
            "project-b",
            "cwd_heuristic",
        )
        assert [r["repo_name"] for r in primary] == ["project-b"]

    async def test_jev_attribution_yields_to_a_cwd(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """``jev`` is the lowest rung: the first deterministic answer replaces it."""
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s-j")
        sid = str(session["id"])
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE telemetry_sessions SET repo_owner = 'abhirupghosh', "
                "repo_name = 'guessed', repo_source = 'jev' WHERE id = $1::uuid",
                sid,
            )
            await conn.execute(
                "INSERT INTO telemetry_session_repos "
                "(session_id, repo_owner, repo_name, role, source, confidence) "
                "VALUES ($1::uuid, 'abhirupghosh', 'guessed', 'primary', 'jev', 0.7)",
                sid,
            )
        await events_repo.insert_batch(
            [_ev(sid, "k-j-0", payload={"cwd": "/home/abhirup/code/repobox"})]
        )
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT repo_owner, repo_name, repo_source FROM telemetry_sessions "
                "WHERE id = $1::uuid",
                sid,
            )
            fan = await conn.fetch(
                "SELECT repo_name, role, source FROM telemetry_session_repos "
                "WHERE session_id = $1::uuid",
                sid,
            )
        assert tuple(row) == (None, "repobox", "cwd_heuristic")
        assert [tuple(r) for r in fan] == [("repobox", "primary", "cwd_heuristic")]

    async def test_a_non_catalog_cwd_does_not_displace_jev(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """A launch directory naming no catalog repository is what jev replaced.

        Letting it back in would undo the answer on every resumed batch; the
        cwd itself is still recorded.
        """
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s-jn")
        sid = str(session["id"])
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE telemetry_sessions SET repo_owner = 'abhirupghosh', "
                "repo_name = 'repobox', repo_source = 'jev' WHERE id = $1::uuid",
                sid,
            )
        await events_repo.insert_batch(
            [_ev(sid, "k-jn-0", payload={"cwd": "/home/abhirup/code/real-repo"})]
        )
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT repo_owner, repo_name, repo_source, cwd FROM telemetry_sessions "
                "WHERE id = $1::uuid",
                sid,
            )
        assert tuple(row) == ("abhirupghosh", "repobox", "jev", "/home/abhirup/code/real-repo")

    async def test_a_non_catalog_touched_path_does_not_displace_jev(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """Review finding: a touched path outside the catalog is no better than jev's answer.

        Letting it in would make the session a slot again, and jev would
        re-infer it on every pass.
        """
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s-jt")
        sid = str(session["id"])
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE telemetry_sessions SET repo_owner = 'abhirupghosh', "
                "repo_name = 'repobox', repo_source = 'jev' WHERE id = $1::uuid",
                sid,
            )
        touch = {
            "cwd": "/home/dev/code",
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Read",
                        "input": {"file_path": "/home/dev/code/scratch-dir/app.py"},
                    }
                ]
            },
        }
        await events_repo.insert_batch([_ev(sid, "k-jt-1", type="tool_call", payload=touch)])
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT repo_owner, repo_name, repo_source FROM telemetry_sessions "
                "WHERE id = $1::uuid",
                sid,
            )
        assert tuple(row) == ("abhirupghosh", "repobox", "jev")

    async def test_a_non_catalog_cwd_does_not_take_back_a_catalog_touched_path(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """Review finding: jev replaced ``worksheets``, a touched path replaced jev.

        The next batch from the same launch directory must not restore
        ``worksheets`` (a slot again, so jev would be paid to replace it on
        every resume).
        """
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s-jw")
        sid = str(session["id"])
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE telemetry_sessions SET repo_owner = 'abhirupghosh', "
                "repo_name = 'repobox', repo_source = 'jev' WHERE id = $1::uuid",
                sid,
            )
        cwd = "/home/dev/code/worksheets/x"
        touch = {
            "cwd": cwd,
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Read",
                        "input": {"file_path": "/home/dev/code/neura/src/app.py"},
                    }
                ]
            },
        }

        async def state() -> tuple[tuple, list[tuple]]:
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT repo_name, repo_source FROM telemetry_sessions WHERE id = $1::uuid",
                    sid,
                )
                primary = await conn.fetch(
                    "SELECT repo_name, source FROM telemetry_session_repos "
                    "WHERE session_id = $1::uuid AND role = 'primary'",
                    sid,
                )
            return tuple(row), [tuple(r) for r in primary]

        await events_repo.insert_batch([_ev(sid, "k-jw-1", type="tool_call", payload=touch)])
        assert await state() == (
            ("neura", "file_paths"),
            [("neura", "file_paths")],
        )

        await events_repo.insert_batch([_ev(sid, "k-jw-2", payload={"cwd": cwd})])
        assert await state() == (
            ("neura", "file_paths"),
            [("neura", "file_paths")],
        )

    async def test_jev_attribution_yields_to_touched_paths(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """Even the ``file_paths`` fallback outranks a ``jev`` reading."""
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s-jf")
        sid = str(session["id"])
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE telemetry_sessions SET repo_name = 'guessed', repo_source = 'jev' "
                "WHERE id = $1::uuid",
                sid,
            )
        touch = {
            "cwd": "/home/dev/code",
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Read",
                        "input": {"file_path": "/home/dev/code/neura-frontend/app/page.tsx"},
                    }
                ]
            },
        }
        await events_repo.insert_batch([_ev(sid, "k-jf-1", type="tool_call", payload=touch)])
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT repo_name, repo_source FROM telemetry_sessions WHERE id = $1::uuid", sid
            )
        assert tuple(row) == ("neura-frontend", "file_paths")

    async def test_jev_repo_is_never_stamped_onto_facts_or_touches(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """A batch ingested after a jev fill: facts and touches carry no jev guess.

        The job re-infers (or clears) its answer without restamping them, and a
        touch namespaced with the guess would read back as evidence for it.
        """
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s-jn")
        sid = str(session["id"])
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE telemetry_sessions SET repo_owner = 'abhirupghosh', "
                "repo_name = 'guessed', repo_source = 'jev' WHERE id = $1::uuid",
                sid,
            )
        # A relative path, no clone prefix: nothing deterministic to replace jev with.
        stray = {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Read", "input": {"file_path": "src/app.py"}}
                ]
            },
        }
        await events_repo.insert_batch(
            [
                _ev(sid, "k-jn-0"),
                _ev(sid, "k-jn-1", type="tool_call", payload=stray),
            ]
        )
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT repo_name, repo_source FROM telemetry_sessions WHERE id = $1::uuid", sid
            )
            facts = await conn.fetch(
                "SELECT repo_name FROM telemetry_fact_events WHERE session_id = $1::uuid", sid
            )
            shape = await conn.fetchval(
                "SELECT repo_name FROM telemetry_fact_sessions WHERE session_id = $1::uuid", sid
            )
            namespaces = await conn.fetch(
                "SELECT namespace FROM telemetry_fact_knowledge_touch WHERE session_id = $1::uuid",
                sid,
            )
        assert tuple(row) == ("guessed", "jev")
        assert facts and [r["repo_name"] for r in facts] == [None] * len(facts)
        assert shape is None
        assert namespaces and "guessed" not in {r["namespace"] for r in namespaces}

    async def test_path_prefix_extra_takes_over_a_jev_secondary(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """A repo jev said the session touched, now proven by a path: the row is the path's."""
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s-jx")
        sid = str(session["id"])
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO telemetry_session_repos "
                "(session_id, repo_owner, repo_name, role, source, confidence) "
                "VALUES ($1::uuid, '', 'neura-frontend', 'secondary', 'jev', 0.8)",
                sid,
            )
        touch = {
            "cwd": "/home/dev/code/platform",
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Read",
                        "input": {"file_path": "/home/dev/code/neura-frontend/app/page.tsx"},
                    }
                ]
            },
        }
        await events_repo.insert_batch([_ev(sid, "k-jx-1", type="tool_call", payload=touch)])
        async with pool.acquire() as conn:
            fan = {
                r["repo_name"]: (r["role"], r["source"])
                for r in await conn.fetch(
                    "SELECT repo_name, role, source FROM telemetry_session_repos "
                    "WHERE session_id = $1::uuid",
                    sid,
                )
            }
        assert fan == {
            "platform": ("primary", "cwd_heuristic"),
            "neura-frontend": ("extra", "path_prefix"),
        }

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
# Timed-read stub (no DB) — shared by the lineage SQL-shape tests below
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


def _not_null_columns_without_default(module_name: str, table: str) -> set[str]:
    """Columns migration ``module_name`` declares NOT NULL with no default.

    Parsed from the migration's source rather than executed: ``upgrade()``
    needs a live Alembic context, and what this needs is the declaration,
    not the DDL. Those columns are exactly the ones any INSERT against the
    migrated table must name.
    """
    spec = importlib.util.find_spec(module_name)
    assert spec is not None and spec.origin is not None
    tree = ast.parse(Path(spec.origin).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "create_table"):
            continue
        if not (node.args and isinstance(node.args[0], ast.Constant)):
            continue
        if node.args[0].value != table:
            continue
        required: set[str] = set()
        for column in node.args[1:]:
            if not (isinstance(column, ast.Call) and isinstance(column.func, ast.Attribute)):
                continue
            if column.func.attr != "Column" or not column.args:
                continue
            name = column.args[0]
            if not isinstance(name, ast.Constant):
                continue
            kwargs = {kw.arg: kw.value for kw in column.keywords}
            nullable = kwargs.get("nullable")
            is_not_null = isinstance(nullable, ast.Constant) and nullable.value is False
            if is_not_null and "server_default" not in kwargs:
                required.add(str(name.value))
        return required
    raise AssertionError(f"no create_table({table!r}) in {module_name}")


class _RecordingPool:
    """Enough ``asyncpg.Pool`` for the fact-table fixture, with no database."""

    def __init__(self, *, table_exists: bool) -> None:
        self._table_exists = table_exists
        self.executed: list[str] = []

    async def fetchval(self, query: str, *args: object) -> object:
        assert "to_regclass" in query
        return self._table_exists

    async def execute(self, query: str, *args: object) -> None:
        self.executed.append(query)


class TestFactSessionsStubMatchesTheMigratedTable:
    """The class-scoped fact stand-in must not fight the real table.

    ``TELEMETRY_TEST_DATABASE_URL`` normally points at a *migrated*
    database. There ``CREATE TABLE IF NOT EXISTS`` no-ops, so
    ``TestSessionListRollUpAgainstPostgres`` writes its rows into Alembic's
    real table — and every NOT NULL column it fails to name is a
    ``NotNullViolationError`` that no DSN-less CI run would ever catch.
    These two assertions are the drift guard; they need no database.
    """

    def test_stub_carries_every_required_column(self) -> None:
        required = _not_null_columns_without_default(
            "neura.db.migrations_telemetry.versions.004_fact_sessions",
            "telemetry_fact_sessions",
        )
        assert required == set(_FACT_SESSIONS_REQUIRED_COLUMNS)
        for column in required:
            assert f"\n    {column} " in _FACT_SESSIONS_STUB_SQL, column

    async def test_fact_insert_names_every_required_column(self) -> None:
        pool = _RecordingPool(table_exists=True)

        await TestSessionListRollUpAgainstPostgres._fact(
            pool, "0f8f1f4c-0000-4000-8000-000000000001"
        )

        insert = pool.executed[0]
        named = {part.strip() for part in insert.split("(", 1)[1].split(")", 1)[0].split(",")}
        assert set(_FACT_SESSIONS_REQUIRED_COLUMNS) <= named

    async def test_fixture_leaves_a_pre_existing_table_alone(self) -> None:
        """The migrated table is Alembic's, not the fixture's to drop."""
        pool = _RecordingPool(table_exists=True)

        async with _fact_sessions_stub(pool):
            pass

        assert pool.executed == []

    async def test_fixture_still_creates_and_drops_its_own_table(self) -> None:
        pool = _RecordingPool(table_exists=False)

        async with _fact_sessions_stub(pool):
            pass

        assert pool.executed == [_FACT_SESSIONS_STUB_SQL, _FACT_SESSIONS_DROP_SQL]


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


# ---------------------------------------------------------------------------
# Session list — SQL shape, facets and the fact-table fallback (no DB)
# ---------------------------------------------------------------------------


class UndefinedTableError(Exception):
    """Stands in for asyncpg's error of the same name, matched by name."""


class _StubSessionListRepo(TelemetrySessionRepository):
    """Records the SQL handed to ``_execute``, without a connection.

    ``_execute`` is the only DB seam in ``list_for_user``, so stubbing it
    exercises the whole query builder — projection, joins, predicates and
    argument order — on a machine with no Postgres.
    """

    def __init__(self, *, missing_tables: tuple[str, ...] = ()) -> None:
        # Deliberately no ``super().__init__``: there is no pool to bind.
        self.calls: list[tuple[str, tuple]] = []
        self._missing = missing_tables

    async def _execute(self, query: str, args: tuple = ()) -> list[dict]:  # type: ignore[override]
        self.calls.append((query, args))
        for table in self._missing:
            if table in query:
                raise UndefinedTableError(f'relation "{table}" does not exist')
        return []


def _where_of(sql: str) -> str:
    return sql.split(" WHERE ", 1)[1].split(" ORDER BY ", 1)[0]


def _family_walk(sql: str) -> str:
    """The body of the family match's ``s.id IN (SELECT …)``, paren-balanced.

    Substring-splitting on ``))`` cuts at the repo predicate's own nested
    sub-select, so the boundary has to be found by counting parens.
    """
    opener = "s.id IN (SELECT COALESCE(ss.lineage_root_id, ss.id)"
    start = sql.index(opener) + len("s.id IN (")
    depth = 1
    for i in range(start, len(sql)):
        if sql[i] == "(":
            depth += 1
        elif sql[i] == ")":
            depth -= 1
            if depth == 0:
                return sql[start:i]
    raise AssertionError("unbalanced family match in generated SQL")


class TestSessionListSqlShape:
    async def test_default_shape_joins_facts_and_child_count(self) -> None:
        repo = _StubSessionListRepo()

        await repo.list_for_user(user_id="u1", view="summary")

        sql, args = repo.calls[0]
        assert "LEFT JOIN telemetry_fact_sessions f ON f.session_id = s.id" in sql
        assert "LEFT JOIN LATERAL (SELECT COUNT(*)::int AS child_count" in sql
        # Lineage children only: a fork or a quoted thread id is no child.
        assert (
            "k.parent_external_id = s.external_session_id "
            f"AND {lineage_parent_sql('k')} IS NOT NULL) c ON TRUE"
        ) in sql
        assert "f.duration_sec, f.started_at AS fact_started_at, f.user_turn_count" in sql
        assert "f.tool_calls" in sql
        assert "s.github_issue" in sql
        assert "ORDER BY s.last_event_at DESC NULLS LAST, s.id DESC" in sql
        # No facet opted into ⇒ none of their predicates are emitted.
        where = sql.split(") c ON TRUE", 1)[1]
        assert "EXISTS" not in where
        assert "lineage_root_id" not in where
        assert "s.last_event_at >= %s" not in sql
        assert "COALESCE(f.hook_block_count" not in sql
        assert "s.github_issue IS NOT NULL" not in sql
        assert args == ("u1", "memory:%", 50)
        # Columns the fake outcome vocabulary must never read.
        assert "session_outcome" not in sql
        assert "distinct_tools_used" not in sql

    async def test_every_predicate_is_alias_qualified(self) -> None:
        repo = _StubSessionListRepo()

        await repo.list_for_user(
            user_id="u1",
            tool="claude",
            repo_name_is_null=True,
            since=datetime(2026, 5, 1, tzinfo=UTC),
            has_errors=True,
            has_issue_ref=True,
            before_last_event_at=datetime(2026, 5, 29, tzinfo=UTC),
            before_id="s9",
        )

        where = _where_of(repo.calls[0][0])
        # An unqualified column would be ambiguous against the joined
        # ``f`` / ``c`` / lateral scopes — catch it before Postgres does.
        for column in (
            "user_id",
            "tool",
            "repo_name",
            "external_session_id",
            "last_event_at",
            "github_issue",
        ):
            assert not re.search(rf"(?<![.\w]){column}\b", where), f"unqualified {column}"

    async def test_roll_up_lists_family_roots_people_started(self) -> None:
        repo = _StubSessionListRepo()

        await repo.list_for_user(user_id="u1", roll_up_children=True)

        sql, args = repo.calls[0]
        where = _where_of(sql)
        # Top of its family: no parent, or one that was never captured. A
        # ``memory:`` parent is never itself listed, so a child of one heads
        # its family.
        assert is_top_level_sql("s") in where
        assert "NOT starts_with(lp.external_session_id, 'memory:')" in where
        # ...and started by a person: the agent runs with no captured parent
        # are the orphans view's, not this list's.
        assert f"NOT {launched_sql('s')}" in where
        # No facet ⇒ no family walk.
        assert "WITH RECURSIVE" not in where
        assert args == ("u1", "memory:%", 50)

    async def test_orphans_view_lists_the_launched_roots(self) -> None:
        repo = _StubSessionListRepo()

        await repo.list_for_user(user_id="u1", roll_up_children=True, orphans=True)

        where = _where_of(repo.calls[0][0])
        assert is_top_level_sql("s") in where
        assert launched_sql("s") in where
        assert f"NOT {launched_sql('s')}" not in where

    async def test_rolled_up_facets_match_the_family(self) -> None:
        """A root is listed when it or any session below it matches every facet.

        The bug this replaces: a child whose parent failed a facet the child
        passed (an errored subagent of a clean parent) used to become a
        top-level row itself, putting agent runs back on the list. Now its
        root surfaces instead: the matching children's materialized roots,
        computed once per query. No walk at read time.
        """
        repo = _StubSessionListRepo()
        since = datetime(2026, 5, 1, tzinfo=UTC)

        await repo.list_for_user(
            user_id="u1",
            tool="claude",
            repo_name="transcripts-ia",
            roll_up_children=True,
            since=since,
            has_errors=True,
            has_issue_ref=True,
            before_last_event_at=datetime(2026, 5, 29, tzinfo=UTC),
            before_id="s9",
        )

        sql, args = repo.calls[0]
        family = _family_walk(sql)
        # Uncorrelated (computed once): the children in the outer query's
        # scope that satisfy every facet together...
        assert family.startswith(
            "SELECT COALESCE(ss.lineage_root_id, ss.id) FROM telemetry_sessions ss WHERE "
        )
        assert "RECURSIVE" not in sql
        assert "ss.user_id = %s" in family
        assert "ss.tool = %s" in family
        assert "ss.repo_name = %s" in family
        assert "SELECT session_id FROM telemetry_session_repos WHERE repo_name = %s" in family
        assert "ss.last_event_at >= %s" in family
        assert "mf.session_id = ss.id" in family
        assert "ss.github_issue IS NOT NULL" in family
        assert " s." not in family.replace("ss.", "")
        # The cursor is NOT in it: it pages on the root's own position.
        assert "ss.last_event_at, ss.id" not in family
        assert "(s.last_event_at, s.id) < (%s, %s)" in sql
        # One set for the root and its family (an OR of the root's own
        # facets and the family set was computed twice), so the facet args
        # appear once: the row's scope, the member scope and facets, then
        # the cursor.
        assert " OR s.id IN (" not in sql
        assert args[:3] == ("u1", "memory:%", "claude")
        assert args[3:9] == ("u1", "memory:%", "claude", "transcripts-ia", "transcripts-ia", since)
        assert args[-1] == 50

    async def test_family_match_drops_has_errors_without_the_fact_table(self) -> None:
        """The walk honours the same ``with_facts`` contract as the row clause."""
        repo = _StubSessionListRepo(missing_tables=("telemetry_fact_sessions",))

        await repo.list_for_user(user_id="u1", roll_up_children=True, has_issue_ref=True)

        retry = repo.calls[1][0]
        assert "telemetry_fact_sessions" not in retry
        assert "ss.github_issue IS NOT NULL" in retry

    async def test_rolled_up_rows_are_top_level_by_construction(self) -> None:
        """No per-row parent probe in the rolled-up list: every row has none."""
        repo = _StubSessionListRepo()

        await repo.list_for_user(user_id="u1", roll_up_children=True)
        await repo.list_for_user(user_id="u1")

        rolled, flat = repo.calls[0][0], repo.calls[1][0]
        assert "false AS parent_listed" in rolled
        assert f"NOT {is_top_level_sql('s')} AS parent_listed" in flat

    async def test_since_and_issue_facets_narrow_the_query(self) -> None:
        repo = _StubSessionListRepo()
        since = datetime(2026, 5, 1, tzinfo=UTC)

        await repo.list_for_user(user_id="u1", since=since, has_issue_ref=True, limit=10)

        sql, args = repo.calls[0]
        assert "s.last_event_at >= %s" in sql
        assert "s.github_issue IS NOT NULL" in sql
        assert args == ("u1", "memory:%", since, 10)

    async def test_has_errors_reads_only_writable_counters(self) -> None:
        repo = _StubSessionListRepo()

        await repo.list_for_user(user_id="u1", has_errors=True)

        sql = repo.calls[0][0]
        assert (
            "(COALESCE(f.hook_block_count, 0) + COALESCE(f.tool_denial_count, 0) > 0 "
            "OR COALESCE(f.stuck_loop_detected, false))"
        ) in sql

    async def test_missing_fact_table_retries_without_the_join(self) -> None:
        repo = _StubSessionListRepo(missing_tables=("telemetry_fact_sessions",))

        rows = await repo.list_for_user(user_id="u1", view="summary")

        assert rows == []
        assert len(repo.calls) == 2
        retry = repo.calls[1][0]
        assert "telemetry_fact_sessions" not in retry
        assert "COALESCE(f.hook_block_count" not in retry
        # The self-lateral child count survives — it needs no fact table.
        assert "AS child_count" in retry
        assert "s.github_issue" in retry

    async def test_has_errors_without_the_fact_table_returns_nothing(self) -> None:
        """Unfiltered rows under a checked "Has errors" box is the one lie.

        The fact-less retry drops the ``has_errors`` predicate by contract,
        so its rows are every session in the window. Returning them would
        present them as error-carrying. Nothing can be *known* to carry an
        error when no fact row exists, so the honest answer is empty.
        """
        repo = _StubSessionListRepo(missing_tables=("telemetry_fact_sessions",))

        rows = await repo.list_for_user(user_id="u1", has_errors=True, view="summary")

        assert rows == []
        retry = repo.calls[1][0]
        assert "COALESCE(f.hook_block_count" not in retry

    async def test_missing_fact_table_keeps_the_extras_union(self) -> None:
        """A missing fact table must not cost the repo predicate its extras half.

        The dispatch used to key on "is a repo filter set", which routed a
        missing ``telemetry_fact_sessions`` into ``_list_for_user_scalar``
        — whose WHERE narrows to ``s.repo_name`` alone. Sessions attributed
        to the repo only as a path-prefix extra vanished with no trace.
        """
        repo = _StubSessionListRepo(missing_tables=("telemetry_fact_sessions",))

        rows = await repo.list_for_user(
            user_id="u1", repo_name="neura", roll_up_children=True, limit=5
        )

        assert rows == []
        assert len(repo.calls) == 2
        retry = repo.calls[1][0]
        assert "telemetry_fact_sessions" not in retry
        # The extras UNION half of the repo predicate is intact.
        assert "SELECT rk.session_id FROM telemetry_session_repos rk" in retry

    async def test_missing_session_repos_table_falls_back_to_scalar(self) -> None:
        repo = _StubSessionListRepo(missing_tables=("telemetry_session_repos",))

        rows = await repo.list_for_user(
            user_id="u1", repo_name="neura", roll_up_children=True, limit=5
        )

        assert rows == []
        scalar_sql, scalar_args = repo.calls[-1]
        assert "telemetry_session_repos" not in scalar_sql
        # A catalog key matches every spelling of the repository, inline, on
        # every family member (the root is one of them).
        ref = canonicalize(None, "neura")
        assert matches_repo_sql("ss.repo_name", ref) in scalar_sql
        assert is_top_level_sql("s") in scalar_sql
        # Same projection as the primary path — the two must not drift.
        assert "LEFT JOIN telemetry_fact_sessions f ON f.session_id = s.id" in scalar_sql
        assert "AS child_count" in scalar_sql
        assert "AS parent_listed" in scalar_sql
        # The catalog repo predicate binds nothing; the children walk is scoped
        # to the same owner.
        assert scalar_args == ("u1", "memory:%", "u1", "memory:%", 5)

    async def test_a_non_catalog_key_matches_its_spelling_exactly(self) -> None:
        """A key from before the catalog (an old link) still filters literally."""
        repo = _StubSessionListRepo(missing_tables=("telemetry_session_repos",))

        await repo.list_for_user(user_id="u1", repo_name="workspace", limit=5)

        scalar_sql, scalar_args = repo.calls[-1]
        assert "s.repo_name = %s" in scalar_sql
        assert scalar_args == ("u1", "memory:%", "workspace", 5)

    async def test_scalar_fallback_still_applies_has_errors(self) -> None:
        """``telemetry_session_repos`` missing says nothing about the fact table.

        The scalar path gives up the extras UNION and nothing else — a
        filter the caller explicitly asked for is honoured, not dropped.
        """
        repo = _StubSessionListRepo(missing_tables=("telemetry_session_repos",))

        await repo.list_for_user(user_id="u1", repo_name="neura", has_errors=True)

        scalar_sql = repo.calls[-1][0]
        assert "LEFT JOIN telemetry_fact_sessions f ON f.session_id = s.id" in scalar_sql
        assert "COALESCE(f.hook_block_count, 0)" in scalar_sql

    async def test_both_derived_tables_missing_with_has_errors_returns_nothing(
        self,
    ) -> None:
        repo = _StubSessionListRepo(
            missing_tables=("telemetry_session_repos", "telemetry_fact_sessions")
        )

        rows = await repo.list_for_user(user_id="u1", repo_name="neura", has_errors=True)

        assert rows == []


class TestRepoRollupCounts:
    """``list_repos_for_user`` must count the population its list renders."""

    async def test_rollup_counts_family_roots_and_skips_memory(self) -> None:
        repo = _StubSessionListRepo()

        await repo.list_repos_for_user(user_id="u1")

        sql, args = repo.calls[0]
        # No walk: each session's materialized root, joined by primary key.
        assert "RECURSIVE" not in sql
        assert "COALESCE(ss.lineage_root_id, ss.id) AS root_id" in sql
        assert "JOIN telemetry_sessions rt ON rt.id = m.root_id" in sql
        assert (
            "COUNT(DISTINCT h.root_id) FILTER (WHERE h.root_listed AND NOT h.root_orphan)"
            "::int AS root_session_count"
        ) in sql
        assert (
            "COUNT(DISTINCT h.root_id) FILTER (WHERE h.root_listed AND h.root_orphan)"
            "::int AS orphan_root_count"
        ) in sql
        # Only roots the top-level predicate accepts, judged by the orphans
        # view's own predicates.
        assert f"{is_top_level_sql('rt')} AS root_listed" in sql
        assert f"{launched_sql('rt')} AS root_orphan" in sql
        # ``memory:`` rows are excluded from both halves of the UNION.
        assert sql.count("ss.external_session_id NOT LIKE %s") == 2
        assert args == ("u1", "memory:%", "u1", "memory:%")

    async def test_each_repo_counts_the_families_with_a_member_in_it(self) -> None:
        """A family counts under every repo one of its sessions worked in.

        That is what ``GET /sessions?repo_key=X`` lists: the root of any
        family with a member in ``X`` (a subagent in a sibling worktree
        surfaces its parent there). Mapping the per-session halves to their
        family root and counting distinct roots per key is the same thing.
        """
        repo = _StubSessionListRepo()

        await repo.list_repos_for_user(user_id="u1")

        sql = repo.calls[0][0]
        # Primary half keys by the session's own repository, the extras
        # half by the fan-out row's — both as catalog names (NULL for the
        # ``__none__`` bucket).
        assert f"{canonical_name_sql('ss.repo_name')} AS repo_key" in sql
        assert f"{canonical_name_sql('r.repo_name')} AS repo_key" in sql
        # A fan-out row naming no catalog repository counts nowhere.
        assert f"AND {is_canonical_sql('r.repo_name')}" in sql

    async def test_rollup_fallback_also_carries_the_root_counts(self) -> None:
        repo = _StubSessionListRepo(missing_tables=("telemetry_session_repos",))

        await repo.list_repos_for_user(user_id="u1")

        sql, args = repo.calls[-1]
        assert "telemetry_session_repos" not in sql
        assert "AS root_session_count" in sql
        assert "AS orphan_root_count" in sql
        assert args == ("u1", "memory:%")

    async def test_team_rollup_binds_no_owner(self) -> None:
        repo = _StubSessionListRepo()

        await repo.list_repos_for_user(user_id=None)

        assert repo.calls[0][1] == ("memory:%", "memory:%")

    async def test_count_uses_the_list_where(self) -> None:
        """The rail's orphan count is the orphans list's own WHERE, uncapped."""
        repo = _StubSessionListRepo()
        since = datetime(2026, 5, 1, tzinfo=UTC)

        await repo.count_for_user(
            user_id="u1", orphans=True, since=since, tool="codex", has_issue_ref=True
        )
        await repo.list_for_user(
            user_id="u1",
            roll_up_children=True,
            orphans=True,
            since=since,
            tool="codex",
            has_issue_ref=True,
        )

        (count_sql, count_args), (list_sql, list_args) = repo.calls
        assert count_sql.startswith("SELECT COUNT(*)::int AS n FROM telemetry_sessions s")
        list_where = _where_of(list_sql)
        assert count_sql.split(" WHERE ", 1)[1] == list_where
        assert count_args == list_args[:-1]

    async def test_list_children_carries_the_same_rollup(self) -> None:
        repo = _StubSessionListRepo()

        await repo.list_children(user_id="u1", tool="claude", parent_external_id="p1")

        sql, args = repo.calls[0]
        assert "LEFT JOIN telemetry_fact_sessions f ON f.session_id = s.id" in sql
        assert "AS child_count" in sql
        assert "ORDER BY s.started_at ASC NULLS LAST, s.created_at ASC" in sql
        assert args == ("u1", "claude", "p1")


@requires_db
class TestLineageRootsAgainstPostgres:
    """Lineage links, the materialized root, its incremental refresh and sweep.

    Seeds with ``upsert`` and refreshes explicitly, the way ingest does
    (``refresh_lineage_roots`` for each uploaded batch's sessions).
    """

    T0 = datetime(2026, 10, 1, 10, 0, tzinfo=UTC)

    @staticmethod
    async def _ext(rows: list[dict]) -> list[str]:
        return sorted(r["external_session_id"] for r in rows)

    async def _seed(
        self,
        sessions: TelemetrySessionRepository,
        user_id: str,
        ext: str,
        *,
        tool: str = "claude",
        minutes: int = 0,
        **identity: Any,
    ) -> str:
        row = await sessions.upsert(
            user_id=user_id,
            tool=tool,
            external_session_id=ext,
            last_event_at=self.T0 + timedelta(minutes=minutes),
            identity=identity or None,
        )
        return str(row["id"])

    async def _views(
        self, sessions: TelemetrySessionRepository, user_id: str, **facets: Any
    ) -> tuple[list[str], list[str]]:
        roots = await sessions.list_for_user(user_id=user_id, roll_up_children=True, **facets)
        orphans = await sessions.list_for_user(
            user_id=user_id, roll_up_children=True, orphans=True, **facets
        )
        return await self._ext(roots), await self._ext(orphans)

    async def test_a_quoted_thread_id_never_moves_a_person_s_session(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """F1: a ``<source_thread_id>`` read from text is not a parent."""
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        t1 = await self._seed(sessions, uid, "t1")
        main = await self._seed(
            sessions,
            uid,
            "6f1c2b9e-1d2a-4c55-9a77-0c1f6c0b2e11",
            minutes=1,
            parent_external_id="t1",
            parent_via="source_thread_id",
            kind="human_root",
        )
        await sessions.refresh_lineage_roots([t1, main])

        roots, orphans = await self._views(sessions, uid)
        assert roots == ["6f1c2b9e-1d2a-4c55-9a77-0c1f6c0b2e11", "t1"]
        assert orphans == []
        # Nor is it a child on t1's page.
        assert (
            await sessions.list_children(user_id=uid, tool="claude", parent_external_id="t1") == []
        )

    async def test_a_codex_fork_is_a_sibling_root_listed_by_its_own_activity(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """F2: today's fork is a row of its own, not the 40-day-old original's."""
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        orig = await self._seed(sessions, uid, "orig", tool="codex", minutes=-40 * 24 * 60)
        fork = await self._seed(
            sessions,
            uid,
            "fork",
            tool="codex",
            parent_external_id="orig",
            parent_via="session_meta.forked_from_id",
        )
        await sessions.refresh_lineage_roots([orig, fork])

        recent = await sessions.list_for_user(
            user_id=uid, roll_up_children=True, since=self.T0 - timedelta(days=30)
        )
        assert [r["external_session_id"] for r in recent] == ["fork"]
        roots, orphans = await self._views(sessions, uid)
        assert roots == ["fork", "orig"]
        assert orphans == []

    async def test_a_structural_parent_replaces_a_text_one_but_never_the_reverse(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        await self._seed(sessions, uid, "a", parent_external_id="t", parent_via="source_thread_id")
        row = await sessions.upsert(
            user_id=uid,
            tool="claude",
            external_session_id="a",
            identity={"parent_external_id": "p", "parent_via": "claude.isSidechain"},
        )
        assert (row["parent_external_id"], row["parent_via"]) == ("p", "claude.isSidechain")
        row = await sessions.upsert(
            user_id=uid,
            tool="claude",
            external_session_id="a",
            identity={"parent_external_id": "q", "parent_via": "source_thread_id"},
        )
        assert (row["parent_external_id"], row["parent_via"]) == ("p", "claude.isSidechain")

    async def test_a_cycle_is_one_orphan_counted_and_listed(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """F5: a link cycle has a deterministic representative, its least id."""
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        a = await self._seed(sessions, uid, "A", tool="codex", parent_external_id="B")
        b = await self._seed(sessions, uid, "B", tool="codex", parent_external_id="A")
        tail = await self._seed(sessions, uid, "T", tool="codex", parent_external_id="A")
        await sessions.refresh_lineage_roots([a, b, tail])

        roots, orphans = await self._views(sessions, uid)
        rep = "A" if a < b else "B"
        assert roots == []
        assert orphans == [rep]
        assert await sessions.count_for_user(user_id=uid, orphans=True) == 1
        (rollup,) = await sessions.list_repos_for_user(user_id=uid)
        assert (rollup["session_count"], rollup["orphan_root_count"]) == (3, 1)
        tops = await sessions.resolve_family_tops([a, b, tail])
        assert set(tops.values()) == {min(a, b)}

    async def test_a_chain_deeper_than_any_walk_cap_keeps_its_root(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """F5: twelve hops still fold under the one root, nothing vanishes."""
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        ids = [await self._seed(sessions, uid, "R")]
        prev = "R"
        for i in range(1, 13):
            ids.append(await self._seed(sessions, uid, f"C{i}", parent_external_id=prev))
            prev = f"C{i}"
        await sessions.refresh_lineage_roots(ids)

        roots, orphans = await self._views(sessions, uid)
        assert (roots, orphans) == (["R"], [])
        (rollup,) = await sessions.list_repos_for_user(user_id=uid)
        assert (rollup["root_session_count"], rollup["orphan_root_count"]) == (1, 0)

    async def test_a_parent_arriving_after_its_children_gathers_them(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """The incremental refresh: seeds plus their lineage descendants."""
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        child = await self._seed(sessions, uid, "child", parent_external_id="parent")
        grandchild = await self._seed(sessions, uid, "gc", parent_external_id="child")
        await sessions.refresh_lineage_roots([child, grandchild])
        assert await self._views(sessions, uid) == ([], ["child"])

        parent = await self._seed(sessions, uid, "parent")
        # Only the new session is seeded, as ingest would for its batch.
        changed = await sessions.refresh_lineage_roots([parent])
        assert changed == 3
        assert await self._views(sessions, uid) == (["parent"], [])

        # The root itself gaining a parent re-roots the whole subtree.
        top = await self._seed(sessions, uid, "top")
        await sessions.upsert(
            user_id=uid,
            tool="claude",
            external_session_id="parent",
            identity={"parent_external_id": "top", "parent_via": "claude.isSidechain"},
        )
        await sessions.refresh_lineage_roots([top, parent])
        tops = await sessions.resolve_family_tops([child, grandchild, parent])
        assert set(tops.values()) == {top}

    @staticmethod
    async def _old_release_row(pool: asyncpg.Pool, session_id: str) -> None:
        """Make a row look as the previous release stored it: no provenance, no root."""
        await pool.execute(
            "UPDATE telemetry_sessions SET parent_via = NULL, lineage_root_id = NULL "
            "WHERE id = $1::uuid",
            session_id,
        )

    @staticmethod
    async def _first_event(pool: asyncpg.Pool, session_id: str, payload: dict[str, Any]) -> None:
        await pool.execute(
            "INSERT INTO telemetry_events (session_id, seq, idempotency_key, type, payload, "
            " occurred_at) VALUES ($1::uuid, 0, $2, 'session_meta', $3::jsonb, now())",
            session_id,
            f"meta-{session_id}",
            json.dumps(payload),
        )

    @staticmethod
    async def _sweep(pool: asyncpg.Pool) -> dict[str, Any]:
        from neura.queue.jobs.lineage_roots import process_lineage_roots

        return await process_lineage_roots(
            {"telemetry_db_pool": _DatabasePoolAdapter(pool)}, batch=500, force=True
        )

    async def test_the_sweep_backfills_what_migration_031_does_not(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """031 only adds columns; one sweep pass fills provenance, kinds and roots."""
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        # A quoted thread id stored as the parent, provenance only on the edge.
        t1 = await self._seed(sessions, uid, "t1")
        human = await self._seed(sessions, uid, "human", minutes=1, parent_external_id="t1")
        await sessions.upsert_edge(
            user_id=uid,
            tool="claude",
            src_external_id="t1",
            dst_external_id="human",
            rel="spawned_subagent",
            via="source_thread_id",
        )
        # A real child.
        kid = await self._seed(sessions, uid, "kid", minutes=2, parent_external_id="t1")
        await sessions.upsert_edge(
            user_id=uid,
            tool="claude",
            src_external_id="t1",
            dst_external_id="kid",
            rel="spawned_subagent",
            via="claude.isSidechain",
        )
        # Codex runs an older release stored as people's sessions.
        guardian = await self._seed(sessions, uid, "g", tool="codex", kind="human_root")
        await self._first_event(
            pool,
            guardian,
            {"type": "session_meta", "payload": {"source": {"internal": "guardian"}}},
        )
        review = await self._seed(sessions, uid, "rv", tool="codex", kind="human_root")
        await self._first_event(
            pool, review, {"type": "session_meta", "payload": {"source": '{"subagent":"review"}'}}
        )
        other = await self._seed(sessions, uid, "ot", tool="codex", kind="human_root")
        await self._first_event(
            pool, other, {"type": "session_meta", "payload": {"source": {"mcp": "x"}}}
        )
        person = await self._seed(sessions, uid, "p", tool="codex", kind="human_root")
        await self._first_event(
            pool, person, {"type": "session_meta", "payload": {"source": "cli"}}
        )
        for sid in (t1, human, kid, guardian, review, other, person):
            await self._old_release_row(pool, sid)

        result = await self._sweep(pool)

        assert result["pass_complete"] is True
        assert (result["parent_via_filled"], result["kinds_corrected"]) == (2, 2)
        kinds = {
            r["external_session_id"]: r["kind"]
            for r in await pool.fetch(
                "SELECT external_session_id, kind FROM telemetry_sessions WHERE tool = 'codex'"
            )
        }
        # Same rule as ingest: only a ``subagent`` / ``internal`` source.
        assert kinds == {
            "g": "spawned_subagent",
            "rv": "spawned_subagent",
            "ot": "human_root",
            "p": "human_root",
        }
        assert await self._views(sessions, uid) == (["human", "ot", "p", "t1"], ["g", "rv"])
        children = await sessions.list_children(user_id=uid, tool="claude", parent_external_id="t1")
        assert [r["external_session_id"] for r in children] == ["kid"]
        again = await self._sweep(pool)
        assert (again["parent_via_filled"], again["kinds_corrected"], again["rerooted"]) == (
            0,
            0,
            0,
        )

    async def test_the_first_run_after_031_finishes_the_table_unforced(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """Deploy window: the run at worker start backfills everything, budget or not."""
        from neura.queue.jobs.lineage_roots import process_lineage_roots

        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        ids = [await self._seed(sessions, uid, f"s{i}", minutes=i) for i in range(25)]
        for sid in ids:
            await self._old_release_row(pool, sid)
        assert await sessions.has_unrooted_sessions() is True
        ctx = {"telemetry_db_pool": _DatabasePoolAdapter(pool)}

        first = await process_lineage_roots(ctx, batch=10, time_budget_s=0)

        assert (first["mode"], first["pass_complete"], first["scanned"]) == ("backfill", True, 25)
        assert await sessions.has_unrooted_sessions() is False
        second = await process_lineage_roots(ctx, batch=10, time_budget_s=0)
        # Nothing unrooted: an ordinary tick, stopped by its (zero) budget.
        assert (second["mode"], second["pass_complete"], second["batches"]) == ("tick", False, 1)

    async def test_a_text_line_never_relabels_a_structural_edge(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """A thread_spawn child's later ``<codex_delegation>`` names the same parent."""
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        edge = {
            "user_id": uid,
            "tool": "codex",
            "src_external_id": "P",
            "dst_external_id": "C",
            "rel": "spawned_subagent",
        }
        await sessions.upsert_edge(**edge, via="threads.source.thread_spawn")
        row = await sessions.upsert_edge(**edge, via="source_thread_id")
        assert row["via"] == "threads.source.thread_spawn"
        # The other order: structural evidence still wins.
        edge["dst_external_id"] = "D"
        await sessions.upsert_edge(**edge, via="source_thread_id")
        row = await sessions.upsert_edge(**edge, via="session_meta.parent_thread_id")
        assert row["via"] == "session_meta.parent_thread_id"

    async def test_a_subagent_whose_edge_an_older_release_relabelled_stays_folded(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """Recovery reads the child's own session_meta (or kind) before a text edge."""
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        p = await self._seed(sessions, uid, "P", tool="codex")
        spawned = await self._seed(sessions, uid, "C", tool="codex", parent_external_id="P")
        await self._first_event(
            pool,
            spawned,
            {
                "type": "session_meta",
                "payload": {"source": {"subagent": {"thread_spawn": {"parent_thread_id": "P"}}}},
            },
        )
        typed = await self._seed(
            sessions, uid, "K", tool="codex", parent_external_id="P", kind="spawned_subagent"
        )
        for child in ("C", "K"):
            # The relabelled edge, as the old last-writer-wins upsert left it.
            await pool.execute(
                "INSERT INTO telemetry_session_edges (user_id, tool, src_external_id, "
                " dst_external_id, rel, via) VALUES ($1, 'codex', 'P', $2, 'spawned_subagent', "
                " 'source_thread_id')",
                uid,
                child,
            )
        for sid in (p, spawned, typed):
            await self._old_release_row(pool, sid)

        # The ingest path, for one new batch of each child.
        await sessions.refresh_lineage_roots([spawned, typed])

        vias = dict(
            await pool.fetch(
                "SELECT external_session_id, parent_via FROM telemetry_sessions "
                "WHERE external_session_id IN ('C', 'K')"
            )
        )
        assert vias == {"C": "threads.source.thread_spawn", "K": "kind.launched"}
        await sessions.refresh_lineage_roots([p])
        assert await self._views(sessions, uid) == (["P"], [])
        children = await sessions.list_children(user_id=uid, tool="codex", parent_external_id="P")
        assert sorted(r["external_session_id"] for r in children) == ["C", "K"]

    async def test_a_new_batch_repairs_an_old_release_s_text_parent_without_the_sweep(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """Rolling deploy: the previous release folded a person under a quoted id."""
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        main = "6f1c2b9e-1d2a-4c55-9a77-0c1f6c0b2e11"
        t1 = await self._seed(sessions, uid, "t1")
        h = await self._seed(sessions, uid, main, minutes=1, parent_external_id="t1")
        await sessions.upsert_edge(
            user_id=uid,
            tool="claude",
            src_external_id="t1",
            dst_external_id=main,
            rel="spawned_subagent",
            via="source_thread_id",
        )
        for sid in (t1, h):
            await self._old_release_row(pool, sid)
        assert await self._views(sessions, uid) == (["t1"], [])

        # The new release ingests an ordinary batch of the same session.
        lines = [
            {
                "type": "user",
                "sessionId": main,
                "userType": "external",
                "message": {"role": "user", "content": "next"},
            }
        ]
        ident = session_identity_from_payloads(lines, atomic_id=main, tool="claude")
        await sessions.upsert(
            user_id=uid,
            tool="claude",
            external_session_id=main,
            last_event_at=self.T0 + timedelta(minutes=5),
            identity=ident,
        )
        await sessions.refresh_lineage_roots([h])

        assert await self._views(sessions, uid) == ([main, "t1"], [])

    async def test_a_structural_parent_replaces_one_with_no_provenance(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        sid = await self._seed(sessions, uid, "a", parent_external_id="t")
        await self._old_release_row(pool, sid)
        # A text link does not overwrite the unknown one ...
        row = await sessions.upsert(
            user_id=uid,
            tool="claude",
            external_session_id="a",
            identity={"parent_external_id": "q", "parent_via": "source_thread_id"},
        )
        assert (row["parent_external_id"], row["parent_via"]) == ("t", None)
        # ... a structural one does.
        row = await sessions.upsert(
            user_id=uid,
            tool="claude",
            external_session_id="a",
            identity={"parent_external_id": "p", "parent_via": "claude.isSidechain"},
        )
        assert (row["parent_external_id"], row["parent_via"]) == ("p", "claude.isSidechain")

    async def test_the_ingest_refresh_is_bounded_on_deep_chains_and_hubs(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """Any uploader writes its own parent fields: one refresh stays cheap.

        A 1010-deep chain made one refresh take 35.6 s before the walk was
        capped. Now: at most ``MAX_WALK_DEPTH`` levels per walk, at most
        ``descendant_cap`` descendants, under a statement timeout. A session
        more than ``MAX_WALK_DEPTH`` below its top is its own root (an
        orphan), so nothing vanishes from both views.
        """
        import time

        from neura.telemetry.session_lineage import MAX_WALK_DEPTH

        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        depth = 1010
        await pool.execute(
            "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, "
            " parent_external_id, parent_via, last_event_at) "
            "SELECT $1, 'claude', 'n' || g, CASE WHEN g > 0 THEN 'n' || (g - 1) END, "
            " 'claude.isSidechain', $2 FROM generate_series(0, $3) g",
            uid,
            self.T0,
            depth,
        )
        top = str(
            await pool.fetchval(
                "SELECT id FROM telemetry_sessions WHERE external_session_id = 'n0'"
            )
        )
        leaf = str(
            await pool.fetchval(
                "SELECT id FROM telemetry_sessions WHERE external_session_id = $1", f"n{depth}"
            )
        )
        started = time.perf_counter()
        await sessions.refresh_lineage_roots([top, leaf])
        assert time.perf_counter() - started < 3
        roots = dict(
            await pool.fetch(
                "SELECT s.external_session_id, r.external_session_id FROM telemetry_sessions s "
                "LEFT JOIN telemetry_sessions r ON r.id = s.lineage_root_id "
                "WHERE s.external_session_id IN ('n0', $1, $2)",
                f"n{MAX_WALK_DEPTH}",
                f"n{depth}",
            )
        )
        assert roots == {"n0": "n0", f"n{MAX_WALK_DEPTH}": "n0", f"n{depth}": f"n{depth}"}

        # A hub: a parent arriving after 3000 children re-roots at most the cap.
        hub_children = 3000
        await pool.execute(
            "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, "
            " parent_external_id, parent_via, last_event_at) "
            "SELECT $1, 'codex', 'h' || g, 'hub', 'session_meta.parent_thread_id', $2 "
            "FROM generate_series(1, $3) g",
            uid,
            self.T0,
            hub_children,
        )
        hub = await self._seed(sessions, uid, "hub", tool="codex")
        started = time.perf_counter()
        changed = await sessions.refresh_lineage_roots([hub], descendant_cap=1000)
        assert time.perf_counter() - started < 3
        assert changed == 1 + 1000
        # The sweep finishes what the cap left.
        await self._sweep(pool)
        assert (
            await pool.fetchval(
                "SELECT count(*) FROM telemetry_sessions s JOIN telemetry_sessions r "
                "ON r.id = s.lineage_root_id WHERE s.parent_external_id = 'hub' "
                "AND r.external_session_id = 'hub'"
            )
            == hub_children
        )

    async def test_the_sweep_gets_past_rows_it_cannot_repair(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """6000 parents with no edge left never hold back the row behind them."""
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        await pool.execute(
            "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, "
            " parent_external_id, last_event_at) "
            "SELECT $1, 'claude', 'u' || g, 'gone' || g, $2 FROM generate_series(1, 6000) g",
            uid,
            self.T0,
        )
        main = "6f1c2b9e-1d2a-4c55-9a77-0c1f6c0b2e11"
        await self._seed(sessions, uid, "t1")
        h = await self._seed(sessions, uid, main, minutes=1, parent_external_id="t1")
        await self._old_release_row(pool, h)
        await sessions.upsert_edge(
            user_id=uid,
            tool="claude",
            src_external_id="t1",
            dst_external_id=main,
            rel="spawned_subagent",
            via="source_thread_id",
        )

        result = await self._sweep(pool)

        assert result["pass_complete"] is True
        assert result["scanned"] == 6002
        assert result["parent_via_filled"] == 1
        assert (
            await pool.fetchval("SELECT parent_via FROM telemetry_sessions WHERE id = $1::uuid", h)
            == "source_thread_id"
        )
        listed = await sessions.list_for_user(user_id=uid, roll_up_children=True, limit=10)
        assert main in [r["external_session_id"] for r in listed]

    async def test_the_orphan_count_follows_the_lists_facets(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """F7: the toggle's number is the length of the list it opens."""
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        ids = [
            await self._seed(
                sessions, uid, "old-orphan", minutes=-90 * 24 * 60, parent_external_id="gone"
            ),
            await self._seed(sessions, uid, "new-orphan", tool="codex", originator="codex_exec"),
            await self._seed(sessions, uid, "human"),
        ]
        await sessions.refresh_lineage_roots(ids)
        window = self.T0 - timedelta(days=30)

        for facets in ({}, {"since": window}, {"tool": "codex"}, {"tool": "claude"}):
            listed = await sessions.list_for_user(
                user_id=uid, roll_up_children=True, orphans=True, **facets
            )
            assert await sessions.count_for_user(user_id=uid, orphans=True, **facets) == len(
                listed
            ), facets
        assert await sessions.count_for_user(user_id=uid, orphans=True, since=window) == 1

    @pytest_asyncio.fixture
    async def _fact_table(self, pool: asyncpg.Pool) -> AsyncIterator[None]:
        """The fact table "Has errors" reads (a stand-in on a bootstrap-only DB)."""
        async with _fact_sessions_stub(pool):
            yield

    async def test_reads_never_walk(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
        _fact_table: None,
    ) -> None:
        """Perf guard: the list and the rollup plan with no recursion at all.

        The reviewer's 780k-row team landing query re-hashed the sessions
        table once per recursion level (``Hash rows=780000 loops=3``). Reads
        now use the materialized root: no ``Recursive Union``, no
        ``WorkTable Scan``, in any plan the pages issue, JIT on or off. And
        the list and the count scan the family set (alias ``ss``) once: as
        ``own OR s.id IN (family)`` the planner lifted a copy of the OR into
        the scan filter and built the set twice ("Has errors", 780k rows:
        2.9 s against main's 0.6 s). The planner only lifts that copy at
        scale, so at this size the check cannot fail on the old form; the
        SQL-shape test (no ``OR s.id IN (``) is the guard that does.
        """
        _d, sessions, _e = repos
        uid = await _seed_user(pool)
        await pool.execute(
            "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, last_event_at, "
            " parent_external_id, repo_name) "
            "SELECT $1, 'claude', 'r' || g, now() - (g % 60) * interval '1 day', "
            " CASE WHEN g % 2 = 0 THEN 'r' || (g - 1) END, 'repo-' || (g % 7) "
            "FROM generate_series(1, 2000) g",
            uid,
        )
        await pool.execute(
            "INSERT INTO telemetry_fact_sessions (session_id, user_id, provider, "
            " started_at, hook_block_count) "
            "SELECT id, user_id, 'claude', last_event_at, "
            " (substr(external_session_id, 2)::int % 10 = 0)::int "
            "FROM telemetry_sessions WHERE user_id = $1 ON CONFLICT DO NOTHING",
            uid,
        )
        await _reroot(pool, sessions)
        await pool.execute("ANALYZE telemetry_sessions")
        await pool.execute("ANALYZE telemetry_fact_sessions")
        captured: list[tuple[str, tuple]] = []
        original = sessions._execute

        async def spy(query: str, args: tuple = ()) -> list[dict]:
            captured.append((query, args))
            return await original(query, args)

        sessions._execute = spy  # type: ignore[method-assign]
        since = datetime.now(UTC) - timedelta(days=30)
        for owner in (uid, None):
            await sessions.list_for_user(user_id=owner, roll_up_children=True, since=since)
            await sessions.list_for_user(
                user_id=owner, roll_up_children=True, has_issue_ref=True, repo_name="repo-3"
            )
            await sessions.list_for_user(user_id=owner, roll_up_children=True, orphans=True)
            await sessions.list_for_user(
                user_id=owner, roll_up_children=True, since=since, has_errors=True
            )
            await sessions.count_for_user(user_id=owner, orphans=True, since=since)
            await sessions.count_for_user(user_id=owner, since=since, has_errors=True)
            await sessions.list_repos_for_user(user_id=owner)
        sessions._execute = original  # type: ignore[method-assign]
        rows_queries = [q for q, _a in captured if q.startswith(("WITH page", "SELECT COUNT"))]
        assert len(rows_queries) == 12

        from neura.db.connection import translate_placeholders

        async with pool.acquire() as conn:
            for jit in ("on", "off"):
                await conn.execute(f"SET jit = {jit}")
                for query, args in captured:
                    plan = await conn.fetchval(
                        "EXPLAIN (FORMAT JSON) " + translate_placeholders(query, len(args)),
                        *args,
                    )
                    text = json.dumps(plan) if not isinstance(plan, str) else plan
                    assert "Recursive Union" not in text, query[:120]
                    assert "WorkTable Scan" not in text, query[:120]
                    if query in rows_queries:
                        # 0 when the request has no facet (no family set).
                        assert text.count('"Alias": "ss"') == ("ss." in query), query[:120]
            await conn.execute("RESET jit")


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@requires_db
class TestPlaceholderStarts:
    """The daemon's epoch-0 placeholder never becomes a session's start.

    Production, 2026-10-11: most Claude sessions read ``started_at =
    1970-01-01`` (their first upload chunk held only untimestamped lines),
    and their rollup a ~56-year ``duration_sec``. Needs a migrated database
    (``telemetry_fact_sessions`` / ``telemetry_fact_events``).
    """

    @staticmethod
    def _preamble(sid: str) -> list[EventInput]:
        """Claude's untimestamped preamble as the daemon ships a chunk of only it."""
        return [
            _ev(sid, "p-mode", type="session_meta", occurred_at=_EPOCH, payload={"type": "mode"}),
            _ev(
                sid,
                "p-perm",
                type="permission_mode_change",
                occurred_at=_EPOCH,
                payload={"type": "permission-mode", "permissionMode": "default"},
            ),
            _ev(
                sid,
                "p-fhs",
                type="attachment",
                occurred_at=_EPOCH,
                payload={"type": "file-history-snapshot", "snapshot": {"timestamp": "x"}},
            ),
        ]

    async def test_upsert_ignores_the_placeholder(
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
        t0 = datetime(2026, 10, 7, 22, 38, 58, tzinfo=UTC)

        first = await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="s-ph",
            started_at=_EPOCH,
            last_event_at=_EPOCH,
        )
        assert first["started_at"] is None
        second = await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="s-ph",
            started_at=t0,
            last_event_at=t0,
        )
        assert second["started_at"] == t0
        third = await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="s-ph",
            started_at=_EPOCH,
            last_event_at=_EPOCH,
        )
        assert third["started_at"] == t0
        assert third["last_event_at"] == t0

    async def test_a_stored_placeholder_heals_from_the_stored_events(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """A row broken before the fix heals to its true start, not the new batch's."""
        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 10, 7, 22, 38, 58, tzinfo=UTC)
        row = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="s-heal")
        sid = str(row["id"])
        await events_repo.insert_batch(
            [*self._preamble(sid), _ev(sid, "u0", occurred_at=t0, payload={"type": "user"})]
        )
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE telemetry_sessions SET started_at = $2 WHERE id = $1::uuid", sid, _EPOCH
            )

        later = t0 + timedelta(days=2)
        healed = await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="s-heal",
            started_at=later,
            last_event_at=later,
        )

        assert healed["started_at"] == t0

    async def test_rollup_start_and_duration_from_realistic_claude_batches(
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
        t0 = datetime(2026, 10, 7, 22, 38, 58, tzinfo=UTC)

        # Batch 1: the daemon's first chunk — only the epoch preamble.
        row = await sessions.upsert(
            user_id=user_id, tool="claude", external_session_id="s-roll", started_at=_EPOCH
        )
        sid = str(row["id"])
        await events_repo.insert_batch(self._preamble(sid))

        # Batch 2: the first prompt and a reply, plus a mid-session
        # ``last-prompt`` line that came in a chunk of its own.
        await sessions.upsert(
            user_id=user_id,
            tool="claude",
            external_session_id="s-roll",
            started_at=t0,
            last_event_at=t0 + timedelta(minutes=10),
        )
        await events_repo.insert_batch(
            [
                _ev(sid, "u0", occurred_at=t0, payload={"type": "user", "uuid": "u0"}),
                _ev(
                    sid,
                    "lp",
                    type="session_meta",
                    occurred_at=_EPOCH,
                    payload={"type": "last-prompt"},
                ),
                _ev(
                    sid,
                    "a0",
                    type="assistant_message",
                    occurred_at=t0 + timedelta(minutes=10),
                    payload={"type": "assistant", "uuid": "a0"},
                ),
            ]
        )

        got = await sessions.get(sid)
        assert got is not None
        assert got["started_at"] == t0
        async with pool.acquire() as conn:
            fact = await conn.fetchrow(
                "SELECT started_at, duration_sec FROM telemetry_fact_sessions "
                "WHERE session_id = $1::uuid",
                sid,
            )
        assert fact is not None
        assert fact["started_at"] == t0
        assert fact["duration_sec"] == 600
        # ``get`` carries the rollup (the single-session read used to drop it).
        assert got["duration_sec"] == 600
        assert got["user_turn_count"] is not None
        assert got["child_count"] == 0

    async def test_repair_job_fixes_stored_rows_and_is_idempotent(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        from neura.telemetry.session_start_repair import (
            capture_preimage,
            count_placeholder_starts,
            repair,
            repaired_range,
        )

        _devices, sessions, events_repo = repos
        real_id, none_id, fine_id, t0 = await self._seed_broken(pool, sessions, events_repo)
        prefix = f"telemetry_start_repair_preimage_t{uuid.uuid4().hex[:8]}"
        async with pool.acquire() as conn:
            try:
                assert await count_placeholder_starts(conn) == {
                    "sessions": 2,
                    "fact_sessions": 2,
                    "fact_sessions_settled": 0,
                }

                pre = await capture_preimage(conn, prefix)
                assert (pre.sessions_added, pre.fact_sessions_added) == (2, 2)
                result = await repair(conn, session_batch_size=1, fact_batch_size=1)

                assert (result.sessions.updated, result.sessions.real_starts) == (2, 1)
                assert (result.fact_sessions.updated, result.fact_sessions.real_starts) == (2, 1)
                assert result.real_start_range == (
                    t0 + timedelta(minutes=1),
                    t0 + timedelta(minutes=1),
                )
                rows = {
                    str(r["id"]): r
                    for r in await conn.fetch(
                        "SELECT s.id, s.started_at, f.started_at AS f_start, f.duration_sec "
                        "FROM telemetry_sessions s LEFT JOIN telemetry_fact_sessions f "
                        "ON f.session_id = s.id"
                    )
                }
                assert rows[real_id]["started_at"] == t0 + timedelta(minutes=1)
                assert rows[real_id]["f_start"] == t0 + timedelta(minutes=1)
                assert rows[real_id]["duration_sec"] == 3540
                # No real event: an unknown start, and no duration on the rollup.
                assert rows[none_id]["started_at"] is None
                assert rows[none_id]["f_start"] == _EPOCH
                assert rows[none_id]["duration_sec"] is None
                assert rows[fine_id]["started_at"] == t0

                # A re-run finds nothing to do, and says so.
                again = await repair(conn)
                assert (again.sessions.updated, again.fact_sessions.updated) == (0, 0)
                assert again.real_start_range is None
                assert await count_placeholder_starts(conn) == {
                    "sessions": 0,
                    "fact_sessions": 0,
                    "fact_sessions_settled": 1,
                }

                # The pre-image kept the originals; a second capture adds nothing.
                pre_rows = {
                    str(r["id"]): r["started_at"]
                    for r in await conn.fetch(f"SELECT id, started_at FROM {prefix}_sessions")
                }
                assert pre_rows == {real_id: _EPOCH, none_id: _EPOCH}
                facts = await conn.fetch(
                    f"SELECT session_id, started_at, duration_sec FROM {prefix}_fact_sessions"
                )
                assert {r["duration_sec"] for r in facts} == {1791749299}
                again_pre = await capture_preimage(conn, prefix)
                # Only the settled rollup (still at the placeholder) is seen again.
                assert (again_pre.sessions_added, again_pre.fact_sessions_added) == (0, 0)
                # The re-run repaired nothing, yet the range is still known.
                assert await repaired_range(conn, prefix) == (
                    t0 + timedelta(minutes=1),
                    t0 + timedelta(minutes=1),
                )
            finally:
                await conn.execute(f"DROP TABLE IF EXISTS {prefix}_sessions")
                await conn.execute(f"DROP TABLE IF EXISTS {prefix}_fact_sessions")

    async def test_a_stopped_parallelism_refresh_can_be_finished(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A refresh that stops part way keeps the 1970-01-01 rows (they are
        dropped last), and the repaired range is read back from the pre-image,
        so a re-run whose passes repair nothing still finishes it."""
        from neura.telemetry import parallelism
        from neura.telemetry.session_start_repair import (
            capture_preimage,
            refresh_parallelism,
            repair,
            repaired_range,
        )

        _devices, sessions, events_repo = repos
        real_id, _none_id, _fine_id, t0 = await self._seed_broken(pool, sessions, events_repo)
        user_id = await pool.fetchval(
            "SELECT user_id FROM telemetry_sessions WHERE id = $1::uuid", real_id
        )
        prefix = f"telemetry_start_repair_preimage_t{uuid.uuid4().hex[:8]}"
        placeholder_rows = "SELECT count(*) FROM telemetry_fact_parallelism WHERE day = $1::date"
        async with pool.acquire() as conn:
            try:
                await conn.execute(
                    "INSERT INTO telemetry_fact_parallelism (user_id, day, "
                    "peak_concurrent_sessions, total_overlap_minutes, longest_overlap_minutes, "
                    "sessions_with_overlap, sessions_total) VALUES ($1, '1970-01-01', 2, 0, 0, "
                    "0, 2)",
                    user_id,
                )
                await capture_preimage(conn, prefix)
                await repair(conn)
                span = await repaired_range(conn, prefix)
                assert span is not None
                since, until = span[0].date(), span[1].date()

                async def broken(*_args: Any) -> None:
                    raise asyncpg.exceptions.ConnectionDoesNotExistError("closed")

                with monkeypatch.context() as m:
                    m.setattr(parallelism, "upsert_parallelism", broken)
                    with pytest.raises(asyncpg.exceptions.ConnectionDoesNotExistError):
                        await refresh_parallelism(conn, since, until)
                assert await conn.fetchval(placeholder_rows, _EPOCH.date()) == 1

                # The re-run: nothing left to repair, the range still known.
                again = await repair(conn)
                assert again.real_start_range is None
                assert await repaired_range(conn, prefix) == span
                done = await refresh_parallelism(conn, since, until)
                assert done == {"deleted": 1, "upserted": 1}  # r1 and r3: one (user, day)
                assert await conn.fetchval(placeholder_rows, _EPOCH.date()) == 0
                day = await conn.fetchrow(
                    "SELECT sessions_total FROM telemetry_fact_parallelism "
                    "WHERE user_id = $1 AND day = $2::date",
                    user_id,
                    t0.date(),
                )
                assert day is not None and day["sessions_total"] == 2
            finally:
                await conn.execute(
                    "DELETE FROM telemetry_fact_parallelism WHERE user_id = $1", user_id
                )
                await conn.execute(f"DROP TABLE IF EXISTS {prefix}_sessions")
                await conn.execute(f"DROP TABLE IF EXISTS {prefix}_fact_sessions")

    async def test_preimage_prefix_is_the_earliest_existing_one(self, pool: asyncpg.Pool) -> None:
        """A resume on a later day adds to the first capture, not a new table
        that would hold post-repair values."""
        from datetime import date

        from neura.telemetry.session_start_repair import resolve_preimage_prefix

        later, earlier = (
            "telemetry_start_repair_preimage_20000102",
            "telemetry_start_repair_preimage_20000101",
        )
        today = date(2000, 1, 3)
        async with pool.acquire() as conn:
            try:
                assert await resolve_preimage_prefix(conn, None, today) == (
                    "telemetry_start_repair_preimage_20000103",
                    False,
                )
                for prefix in (later, earlier):
                    await conn.execute(f"CREATE TABLE {prefix}_sessions (id uuid)")
                    await conn.execute(f"CREATE TABLE {prefix}_fact_sessions (session_id uuid)")
                assert await resolve_preimage_prefix(conn, None, today) == (earlier, True)
                # Named explicitly, that one is used (existing or not).
                assert await resolve_preimage_prefix(conn, later, today) == (later, True)
                assert await resolve_preimage_prefix(conn, "my_preimage", today) == (
                    "my_preimage",
                    False,
                )
                with pytest.raises(ValueError):
                    await resolve_preimage_prefix(conn, "x; DROP TABLE t", today)
            finally:
                for prefix in (later, earlier):
                    await conn.execute(f"DROP TABLE IF EXISTS {prefix}_sessions")
                    await conn.execute(f"DROP TABLE IF EXISTS {prefix}_fact_sessions")

    async def test_repair_resumes_after_a_cursor(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        from neura.telemetry.session_start_repair import repair

        _devices, sessions, events_repo = repos
        real_id, none_id, _fine_id, _t0 = await self._seed_broken(pool, sessions, events_repo)
        first, second = sorted([real_id, none_id])
        async with pool.acquire() as conn:
            resumed = await repair(conn, passes=("sessions",), start_after=first)
            assert resumed.sessions.scanned == 1
            assert resumed.sessions.cursor == second
            left = await conn.fetchval(
                "SELECT id::text FROM telemetry_sessions WHERE started_at <= $1", _EPOCH
            )
            assert left == first

    async def test_api_between_repair_pass_1_and_pass_2(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """The session row is repaired, its rollup is not yet: no 56-year duration."""
        from neura.server.api_telemetry import _row_to_session
        from neura.telemetry.session_start_repair import (
            repair_fact_session_starts,
            repair_session_starts,
        )

        _devices, sessions, events_repo = repos
        real_id, _none_id, _fine_id, t0 = await self._seed_broken(pool, sessions, events_repo)
        async with pool.acquire() as conn:
            await repair_session_starts(conn)

        row = await sessions.get(real_id)
        assert row is not None
        assert row["started_at"] == t0 + timedelta(minutes=1)
        assert row["fact_started_at"] == _EPOCH
        assert row["duration_sec"] == 1791749299
        between = _row_to_session(row)
        assert between.started_at == t0 + timedelta(minutes=1)
        assert between.duration_sec is None
        assert between.turn_count is not None

        async with pool.acquire() as conn:
            await repair_fact_session_starts(conn)
        after = _row_to_session(await sessions.get(real_id))  # type: ignore[arg-type]
        assert after.duration_sec == 3540

    async def test_a_dedup_only_resend_heals_the_session_and_its_rollup(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """The daemon re-sends a batch it already shipped: no new event, no new
        fact, yet both stored rows heal (the rollup used to keep its 1970
        start and ~56-year duration while the session row looked fine)."""
        from neura.server.api_telemetry import _row_to_session

        _devices, sessions, events_repo = repos
        real_id, _none_id, _fine_id, t0 = await self._seed_broken(pool, sessions, events_repo)
        resend = [
            *self._preamble(real_id),
            _ev(real_id, "u", occurred_at=t0 + timedelta(minutes=1)),
        ]

        # What ``upload_events`` does per batch: the session upsert, then the events.
        await sessions.upsert(
            user_id=(await sessions.get(real_id))["user_id"],  # type: ignore[index]
            tool="claude",
            external_session_id="r1",
            started_at=t0 + timedelta(minutes=1),
            last_event_at=t0 + timedelta(minutes=1),
        )
        result = await events_repo.insert_batch(resend)
        assert (result.accepted, result.deduped) == (0, len(resend))

        async with pool.acquire() as conn:
            fact = await conn.fetchrow(
                "SELECT started_at, duration_sec FROM telemetry_fact_sessions "
                "WHERE session_id = $1::uuid",
                real_id,
            )
        assert fact["started_at"] == t0 + timedelta(minutes=1)
        assert fact["duration_sec"] == 3540
        row = await sessions.get(real_id)
        assert row is not None
        assert row["started_at"] == t0 + timedelta(minutes=1)
        assert _row_to_session(row).duration_sec == 3540

    async def test_fact_sessions_backfill_never_starts_at_the_placeholder(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        """``scripts/backfill_fact_sessions.py`` takes the first *real* fact
        time when the session row has none, and no start means no duration."""
        spec = importlib.util.spec_from_file_location(
            "backfill_fact_sessions",
            Path(__file__).resolve().parents[1] / "scripts" / "backfill_fact_sessions.py",
        )
        assert spec is not None and spec.loader is not None
        backfill = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(backfill)

        _devices, sessions, events_repo = repos
        real_id, none_id, _fine_id, t0 = await self._seed_broken(pool, sessions, events_repo)
        async with pool.acquire() as conn:
            for sid in (real_id, none_id):
                row = await conn.fetchrow(
                    "SELECT id AS session_id, user_id, tool AS provider, repo_name, branch, "
                    "started_at, last_event_at FROM telemetry_sessions WHERE id = $1::uuid",
                    sid,
                )
                await backfill._backfill_session(conn, dict(row))
            facts = {
                str(r["session_id"]): r
                for r in await conn.fetch(
                    "SELECT session_id, started_at, duration_sec FROM telemetry_fact_sessions"
                )
            }
        # The session row still reads 1970: the facts' first real time wins.
        assert facts[real_id]["started_at"] == t0 + timedelta(minutes=1)
        assert facts[real_id]["duration_sec"] == 3540
        assert facts[none_id]["started_at"] == _EPOCH
        assert facts[none_id]["duration_sec"] is None

    async def _seed_broken(
        self,
        pool: asyncpg.Pool,
        sessions: TelemetrySessionRepository,
        events_repo: TelemetryEventRepository,
    ) -> tuple[str, str, str, datetime]:
        """Three sessions in the pre-fix state: ``r1`` with real events after its
        epoch preamble, ``r2`` with only the preamble, ``r3`` healthy. ``r1`` and
        ``r2`` hold placeholder starts on the session and rollup rows, the
        rollups a ~56-year duration."""
        user_id = await _seed_user(pool)
        t0 = datetime(2026, 10, 7, 22, 38, 58, tzinfo=UTC)
        real = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="r1")
        none = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="r2")
        fine = await sessions.upsert(
            user_id=user_id, tool="claude", external_session_id="r3", started_at=t0
        )
        real_id, none_id, fine_id = str(real["id"]), str(none["id"]), str(fine["id"])
        await events_repo.insert_batch(
            [
                *self._preamble(real_id),
                _ev(real_id, "u", occurred_at=t0 + timedelta(minutes=1)),
                _ev(real_id, "a", type="assistant_message", occurred_at=t0 + timedelta(hours=1)),
            ]
        )
        await events_repo.insert_batch(self._preamble(none_id))
        await events_repo.insert_batch([_ev(fine_id, "u", occurred_at=t0)])
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE telemetry_sessions SET started_at = $1 WHERE id = ANY($2::uuid[])",
                _EPOCH,
                [real_id, none_id],
            )
            await conn.execute(
                "UPDATE telemetry_fact_sessions SET started_at = $1, duration_sec = 1791749299 "
                "WHERE session_id = ANY($2::uuid[])",
                _EPOCH,
                [real_id, none_id],
            )
        return real_id, none_id, fine_id, t0


# ---------------------------------------------------------------------------
# Usage de-duplication + re-derive (project 035)
# ---------------------------------------------------------------------------


def _claude_line(msg_id: str, block: str) -> dict[str, Any]:
    return {
        "type": "assistant",
        "message": {
            "id": msg_id,
            "model": "claude-opus-4-8",
            "content": [{"type": block}],
            "usage": {
                "input_tokens": 2,
                "output_tokens": 400,
                "cache_read_input_tokens": 25_000,
                "cache_creation_input_tokens": 1_000,
            },
        },
    }


def _codex_count(total: int, info: bool = True) -> dict[str, Any]:
    body: dict[str, Any] = {"type": "token_count", "info": None}
    if info:
        body["info"] = {
            "total_token_usage": {"total_tokens": total},
            "last_token_usage": {
                "input_tokens": 1_000,
                "cached_input_tokens": 600,
                "cache_write_input_tokens": 0,
                "output_tokens": 50,
            },
        }
    return {"type": "event_msg", "payload": body}


def _at(minute: int) -> datetime:
    return datetime(2026, 10, 19, 10, minute, tzinfo=UTC)


async def _session_tokens(pool: asyncpg.Pool, sid: str) -> tuple[Any, ...]:
    row = await pool.fetchrow(
        "SELECT total_input_tokens, total_output_tokens, total_cache_read_tokens, "
        "total_cache_create_tokens, dominant_model "
        "FROM telemetry_fact_sessions WHERE session_id = $1::uuid",
        sid,
    )
    return tuple(row)


@requires_db
class TestUsageDedupeIngest:
    async def test_claude_reply_split_across_batches_counts_once(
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
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="u1")
        sid = str(session["id"])
        await events_repo.insert_batch(
            [
                _ev(
                    sid,
                    "a",
                    type="assistant_message",
                    occurred_at=_at(0),
                    payload=_claude_line("msg_1", "thinking"),
                ),
                _ev(
                    sid,
                    "b",
                    type="assistant_message",
                    occurred_at=_at(1),
                    payload=_claude_line("msg_1", "tool_use"),
                ),
            ]
        )
        await events_repo.insert_batch(
            [
                _ev(
                    sid,
                    "c",
                    type="assistant_message",
                    occurred_at=_at(2),
                    payload=_claude_line("msg_1", "tool_use"),
                ),
                _ev(
                    sid,
                    "d",
                    type="assistant_message",
                    occurred_at=_at(3),
                    payload=_claude_line("msg_2", "text"),
                ),
            ]
        )
        assert await _session_tokens(pool, sid) == (4, 800, 50_000, 2_000, "claude-opus-4-8")

    async def test_growing_output_tokens_count_at_their_maximum_across_batches(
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
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="g1")
        sid = str(session["id"])

        def grown(key: str, minute: int, output: int):
            payload = _claude_line("msg_g", "tool_use")
            payload["message"]["usage"]["output_tokens"] = output
            return _ev(sid, key, type="assistant_message", occurred_at=_at(minute), payload=payload)

        await events_repo.insert_batch([grown("g0", 0, 8)])
        await events_repo.insert_batch([grown("g1", 1, 278), grown("g2", 2, 150)])
        assert await _session_tokens(pool, sid) == (2, 278, 25_000, 1_000, "claude-opus-4-8")

    async def test_codex_usage_and_model_are_captured(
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
        session = await sessions.upsert(user_id=user_id, tool="codex", external_session_id="u2")
        sid = str(session["id"])
        await events_repo.insert_batch(
            [
                _ev(
                    sid,
                    "t",
                    type="turn_context",
                    occurred_at=_at(0),
                    payload={"type": "turn_context", "payload": {"model": "gpt-6.1-sol"}},
                ),
                _ev(sid, "u1", type="token_usage", occurred_at=_at(1), payload=_codex_count(1_050)),
                _ev(
                    sid, "u2", type="token_usage", occurred_at=_at(2), payload=_codex_count(1_050)
                ),  # repeat after a rate-limit update
                _ev(
                    sid,
                    "u3",
                    type="token_usage",
                    occurred_at=_at(3),
                    payload=_codex_count(0, info=False),
                ),
                _ev(sid, "u4", type="token_usage", occurred_at=_at(4), payload=_codex_count(2_100)),
            ]
        )
        assert await _session_tokens(pool, sid) == (2_000, 100, 1_200, 0, "gpt-6.1-sol")

    async def test_codex_usage_is_priced_at_its_turns_model_across_batches(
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
        session = await sessions.upsert(user_id=user_id, tool="codex", external_session_id="u9")
        sid = str(session["id"])
        await events_repo.insert_batch(
            [
                _ev(
                    sid,
                    "t1",
                    type="turn_context",
                    occurred_at=_at(0),
                    payload={"type": "turn_context", "payload": {"model": "gpt-6.1-sol"}},
                ),
            ]
        )
        await events_repo.insert_batch(
            [
                _ev(sid, "u1", type="token_usage", occurred_at=_at(1), payload=_codex_count(1_050)),
                _ev(
                    sid,
                    "t2",
                    type="turn_context",
                    occurred_at=_at(2),
                    payload={"type": "turn_context", "payload": {"model": "gpt-6-luna"}},
                ),
                _ev(sid, "u2", type="token_usage", occurred_at=_at(3), payload=_codex_count(2_100)),
            ]
        )
        rows = await pool.fetch(
            "SELECT gen_ai_request_model FROM telemetry_fact_events "
            "WHERE session_id = $1::uuid AND event_type = 'token_usage' ORDER BY occurred_at",
            sid,
        )
        assert [r["gen_ai_request_model"] for r in rows] == ["gpt-6.1-sol", "gpt-6-luna"]

    async def test_rederive_fixes_rows_ingested_before_the_fix(
        self,
        pool: asyncpg.Pool,
        repos: tuple[
            TelemetryDeviceRepository,
            TelemetrySessionRepository,
            TelemetryEventRepository,
        ],
    ) -> None:
        import importlib
        import sys

        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        rederive = importlib.import_module("rederive_token_usage")

        _devices, sessions, events_repo = repos
        user_id = await _seed_user(pool)
        session = await sessions.upsert(user_id=user_id, tool="claude", external_session_id="u3")
        sid = str(session["id"])
        await events_repo.insert_batch(
            [
                _ev(
                    sid,
                    f"k{i}",
                    type="assistant_message",
                    occurred_at=_at(i),
                    payload=_claude_line("msg_1", "tool_use"),
                )
                for i in range(3)
            ]
        )
        # Simulate the old ingest: every line carries the tokens, no id, 3x totals.
        await pool.execute(
            "UPDATE telemetry_fact_events SET gen_ai_response_id = NULL, input_tokens = 2, "
            "output_tokens = 400, cache_read_tokens = 25000, cache_create_tokens = 1000 "
            "WHERE session_id = $1::uuid",
            sid,
        )
        await pool.execute(
            "UPDATE telemetry_fact_sessions SET total_input_tokens = 6, "
            "total_output_tokens = 1200, total_cache_read_tokens = 75000, "
            "total_cache_create_tokens = 3000 "
            "WHERE session_id = $1::uuid",
            sid,
        )
        async with pool.acquire() as conn:
            dry = await rederive.run(conn, since=None, until=None, limit=None, dry_run=True)
            assert dry == {"sessions": 1, "failed": 0}
            assert (await _session_tokens(pool, sid))[2] == 75_000  # dry run wrote nothing
            assert await rederive.run(conn, since=None, until=None, limit=None, dry_run=False) == {
                "sessions": 1,
                "failed": 0,
            }
            # Idempotent.
            await rederive.run(conn, since=None, until=None, limit=None, dry_run=False)
        assert await _session_tokens(pool, sid) == (2, 400, 25_000, 1_000, "claude-opus-4-8")
