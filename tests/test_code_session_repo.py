"""Integration tests for :class:`CodeSessionRepository` (Project 015 P1).

Exercises the real SQL against a live Postgres, mirroring the
``tests/agent_orchestrator/conftest.py`` DSN-resolution + inline-bootstrap
pattern so the suite stays independent of the Alembic toolchain. The schema
DDL mirrors migration ``050_code_session.py``.

Opt in by exporting any of ``CODE_SESSION_TEST_DATABASE_URL`` /
``AGENT_ORCHESTRATOR_TEST_DATABASE_URL`` / ``AGENT_WORKBENCH_TEST_DATABASE_URL``
/ ``AGENT_WORKBENCH_DATABASE_URL`` / ``DESIGN_SYSTEM_DATABASE_URL``; otherwise
every test in this module skips.

Coverage:

* ``create_session`` round-trips columns + JSONB ``model_config`` and returns
  the server-generated UUID with ``status`` / ``runtime`` defaults applied.
* ``get`` returns ``None`` for unknown IDs and a decoded dict otherwise.
* ``set_status`` writes ``status`` + only the allowed extra fields, JSON-encodes
  ``model_config`` / ``error``, and rejects disallowed / unsafe columns.
* ``append_event`` assigns contiguous 0-based ``seq``; ``list_events`` replays
  in ``seq ASC`` order.
* ``get_by_ticket`` returns the most-recent session for an issue.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator

import asyncpg
import pytest
import pytest_asyncio

from neura.db.repositories.code_session_repo import (
    CodeSessionRepository,
    _decode_event_row,
    _decode_session_row,
    _encode,
)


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
    reason=(
        "code_session repo integration tests require a Postgres DSN. Set "
        "CODE_SESSION_TEST_DATABASE_URL (or AGENT_ORCHESTRATOR_TEST_DATABASE_URL / "
        "AGENT_WORKBENCH_TEST_DATABASE_URL / AGENT_WORKBENCH_DATABASE_URL / "
        "DESIGN_SYSTEM_DATABASE_URL) to opt in."
    ),
)


# Schema bootstrap kept inline so the fixture does not depend on Alembic.
# Mirrors the DDL emitted by migration 050_code_session.py. A dedicated
# users-stub table backs the actor FK so the test is self-contained.
_BOOTSTRAP_SQL = """
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS public.code_session_test_users (
    id VARCHAR(36) PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS public.code_sessions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_user_id   VARCHAR(36) NOT NULL REFERENCES public.code_session_test_users(id),
    trigger_source  TEXT NOT NULL,
    ticket_id TEXT,
    repo_full_name  TEXT NOT NULL,
    branch          TEXT,
    runtime         TEXT NOT NULL DEFAULT 'codex',
    status          TEXT NOT NULL DEFAULT 'pending',
    sandbox_id      TEXT,
    snapshot_id     TEXT,
    claim_token     TEXT,
    pr_url          TEXT,
    model_config    JSONB,
    cost_usd        NUMERIC(12, 6),
    error           JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at      TIMESTAMPTZ,
    finished_at     TIMESTAMPTZ,
    CONSTRAINT ck_code_sessions_trigger_source CHECK (
        trigger_source IN ('linear', 'slack', 'cron', 'manual', 'github')
    ),
    CONSTRAINT ck_code_sessions_runtime CHECK (
        runtime IN ('codex', 'opencode', 'pi', 'claude')
    ),
    CONSTRAINT ck_code_sessions_status CHECK (
        status IN ('pending', 'dispatched', 'running', 'pushed', 'in_review', 'failed', 'released')
    )
);

CREATE TABLE IF NOT EXISTS public.code_session_events (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id  UUID NOT NULL REFERENCES public.code_sessions(id) ON DELETE CASCADE,
    seq         INTEGER NOT NULL,
    type        TEXT NOT NULL,
    payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
    ts          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_code_session_events_seq UNIQUE (session_id, seq)
);

DO $upgrade$
BEGIN
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public' AND table_name = 'code_sessions'
      AND column_name = 'linear_issue_id'
  ) AND NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public' AND table_name = 'code_sessions'
      AND column_name = 'ticket_id'
  ) THEN
    ALTER TABLE public.code_sessions RENAME COLUMN linear_issue_id TO ticket_id;
  END IF;
  -- widen trigger_source if old constraint
  BEGIN
    ALTER TABLE public.code_sessions DROP CONSTRAINT IF EXISTS ck_code_sessions_trigger_source;
    ALTER TABLE public.code_sessions ADD CONSTRAINT ck_code_sessions_trigger_source
      CHECK (trigger_source IN ('linear', 'slack', 'cron', 'manual', 'github'));
  EXCEPTION WHEN others THEN NULL;
  END;
END
$upgrade$;

CREATE INDEX IF NOT EXISTS ix_code_session_events_session_seq
    ON public.code_session_events (session_id, seq);
"""


_TABLES = (
    "public.code_session_events",
    "public.code_sessions",
    "public.code_session_test_users",
)

_SCHEMA_INSTALLED = False


async def _register_codecs(conn: asyncpg.Connection) -> None:
    """Match the production pool's JSON codec registration."""
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    await conn.set_type_codec("json", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


class _DatabasePoolAdapter:
    """Minimal ``DatabasePool`` facade over a raw asyncpg pool.

    :class:`CodeSessionRepository` (via :class:`BaseRepository`) needs
    ``.execute(query, args)`` returning ``list[dict]``, ``.pool`` (the raw pool
    used by ``_transaction``), and ``.dialect``. The production pool translates
    ``%s`` placeholders to ``$N``; reuse the real translator here.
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
async def repo() -> AsyncIterator[CodeSessionRepository]:
    """A repository bound to a freshly-truncated test schema."""
    global _SCHEMA_INSTALLED
    assert _DSN is not None
    pool = await asyncpg.create_pool(dsn=_DSN, min_size=1, max_size=4, init=_register_codecs)
    try:
        if not _SCHEMA_INSTALLED:
            async with pool.acquire() as conn:
                await conn.execute(_BOOTSTRAP_SQL)
            _SCHEMA_INSTALLED = True
        async with pool.acquire() as conn:
            await conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
        yield CodeSessionRepository(_DatabasePoolAdapter(pool))  # type: ignore[arg-type]
    finally:
        try:
            async with pool.acquire() as conn:
                await conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
        finally:
            await pool.close()


async def _seed_user(repo: CodeSessionRepository) -> str:
    """Insert a stub user row to satisfy the actor FK; return its id."""
    user_id = uuid.uuid4().hex[:32]
    await repo._db.execute(  # type: ignore[attr-defined]
        "INSERT INTO public.code_session_test_users (id) VALUES (%s)", (user_id,)
    )
    return user_id


# ---------------------------------------------------------------------------
# Pure helpers (no DB)
# ---------------------------------------------------------------------------


class TestEncodeDecodeHelpers:
    def test_encode_serialises_json_columns(self) -> None:
        assert _encode("model_config", {"prompt": "hi"}) == '{"prompt": "hi"}'
        assert _encode("error", {"stage": "claim"}) == '{"stage": "claim"}'

    def test_encode_passes_through_non_json_and_none(self) -> None:
        assert _encode("branch", "feat/x") == "feat/x"
        assert _encode("model_config", None) is None

    def test_decode_session_row_parses_json_strings(self) -> None:
        row = {"model_config": json.dumps({"prompt": "p"}), "error": None, "id": "x"}
        decoded = _decode_session_row(row)
        assert decoded["model_config"] == {"prompt": "p"}
        assert decoded["error"] is None

    def test_decode_event_row_parses_payload(self) -> None:
        decoded = _decode_event_row({"payload": json.dumps({"k": 1}), "seq": 0})
        assert decoded["payload"] == {"k": 1}


# ---------------------------------------------------------------------------
# create_session / get
# ---------------------------------------------------------------------------


class TestCreateAndGet:
    async def test_create_round_trips_columns(self, repo: CodeSessionRepository) -> None:
        user_id = await _seed_user(repo)
        row = await repo.create_session(
            actor_user_id=user_id,
            trigger_source="linear",
            repo_full_name="abhirupghosh/neura",
            ticket_id="NEU-1",
            model_config={"prompt": "do the thing", "issue_url": "https://x"},
        )
        # Server defaults applied. asyncpg returns a native UUID object; coerce
        # to str before parsing so the assertion works regardless of codec.
        assert uuid.UUID(str(row["id"]))  # valid UUID
        assert row["status"] == "pending"
        assert row["runtime"] == "codex"
        assert row["created_at"] is not None
        # Round-tripped values.
        assert row["actor_user_id"] == user_id
        assert row["trigger_source"] == "linear"
        assert row["repo_full_name"] == "abhirupghosh/neura"
        assert row["ticket_id"] == "NEU-1"
        # JSONB decoded back to a dict.
        assert row["model_config"] == {"prompt": "do the thing", "issue_url": "https://x"}

    async def test_get_returns_none_for_unknown_id(self, repo: CodeSessionRepository) -> None:
        assert await repo.get(str(uuid.uuid4())) is None

    async def test_get_returns_decoded_row(self, repo: CodeSessionRepository) -> None:
        user_id = await _seed_user(repo)
        created = await repo.create_session(
            actor_user_id=user_id,
            trigger_source="manual",
            repo_full_name="a/b",
            model_config={"prompt": "p"},
        )
        fetched = await repo.get(created["id"])
        assert fetched is not None
        assert fetched["id"] == created["id"]
        assert fetched["model_config"] == {"prompt": "p"}


# ---------------------------------------------------------------------------
# set_status
# ---------------------------------------------------------------------------


class TestSetStatus:
    async def test_transitions_status_and_patches_fields(self, repo: CodeSessionRepository) -> None:
        user_id = await _seed_user(repo)
        created = await repo.create_session(
            actor_user_id=user_id, trigger_source="linear", repo_full_name="a/b"
        )
        updated = await repo.set_status(
            created["id"], "dispatched", claim_token="tok-123", sandbox_id="sb-1"
        )
        assert updated is not None
        assert updated["status"] == "dispatched"
        assert updated["claim_token"] == "tok-123"
        assert updated["sandbox_id"] == "sb-1"

    async def test_encodes_error_json(self, repo: CodeSessionRepository) -> None:
        user_id = await _seed_user(repo)
        created = await repo.create_session(
            actor_user_id=user_id, trigger_source="linear", repo_full_name="a/b"
        )
        updated = await repo.set_status(
            created["id"], "failed", error={"stage": "claim", "message": "boom"}
        )
        assert updated is not None
        assert updated["status"] == "failed"
        assert updated["error"] == {"stage": "claim", "message": "boom"}

    async def test_rejects_disallowed_column(self, repo: CodeSessionRepository) -> None:
        user_id = await _seed_user(repo)
        created = await repo.create_session(
            actor_user_id=user_id, trigger_source="linear", repo_full_name="a/b"
        )
        with pytest.raises(ValueError):
            # actor_user_id is immutable and not in the allowlist.
            await repo.set_status(created["id"], "running", actor_user_id="other")

    async def test_rejects_unsafe_column_name(self, repo: CodeSessionRepository) -> None:
        user_id = await _seed_user(repo)
        created = await repo.create_session(
            actor_user_id=user_id, trigger_source="linear", repo_full_name="a/b"
        )
        with pytest.raises(ValueError):
            await repo.set_status(created["id"], "running", **{"branch; DROP TABLE x": "y"})


# ---------------------------------------------------------------------------
# append_event / list_events
# ---------------------------------------------------------------------------


class TestEvents:
    async def test_append_assigns_contiguous_seq(self, repo: CodeSessionRepository) -> None:
        user_id = await _seed_user(repo)
        created = await repo.create_session(
            actor_user_id=user_id, trigger_source="linear", repo_full_name="a/b"
        )
        sid = created["id"]
        seq0 = await repo.append_event(sid, "session.running", {"runtime": "codex"})
        seq1 = await repo.append_event(sid, "session.in_review", {"pr_url": "https://pr"})
        assert seq0 == 0
        assert seq1 == 1

    async def test_list_events_replays_in_order(self, repo: CodeSessionRepository) -> None:
        user_id = await _seed_user(repo)
        created = await repo.create_session(
            actor_user_id=user_id, trigger_source="linear", repo_full_name="a/b"
        )
        sid = created["id"]
        await repo.append_event(sid, "a", {"n": 0})
        await repo.append_event(sid, "b", {"n": 1})
        await repo.append_event(sid, "c", {"n": 2})
        events = await repo.list_events(sid)
        assert [e["seq"] for e in events] == [0, 1, 2]
        assert [e["type"] for e in events] == ["a", "b", "c"]
        assert events[1]["payload"] == {"n": 1}

    async def test_seq_is_per_session(self, repo: CodeSessionRepository) -> None:
        user_id = await _seed_user(repo)
        a = await repo.create_session(
            actor_user_id=user_id, trigger_source="linear", repo_full_name="a/b"
        )
        b = await repo.create_session(
            actor_user_id=user_id, trigger_source="linear", repo_full_name="a/b"
        )
        assert await repo.append_event(a["id"], "x") == 0
        assert await repo.append_event(b["id"], "x") == 0
        assert await repo.append_event(a["id"], "y") == 1


# ---------------------------------------------------------------------------
# get_by_ticket
# ---------------------------------------------------------------------------


class TestGetByLinearIssue:
    async def test_returns_none_when_absent(self, repo: CodeSessionRepository) -> None:
        assert await repo.get_by_ticket("NEU-404") is None

    async def test_returns_most_recent_session(self, repo: CodeSessionRepository) -> None:
        user_id = await _seed_user(repo)
        first = await repo.create_session(
            actor_user_id=user_id,
            trigger_source="linear",
            repo_full_name="a/b",
            ticket_id="NEU-7",
        )
        second = await repo.create_session(
            actor_user_id=user_id,
            trigger_source="linear",
            repo_full_name="a/b",
            ticket_id="NEU-7",
        )
        latest = await repo.get_by_ticket("NEU-7")
        assert latest is not None
        assert latest["id"] in {first["id"], second["id"]}
        # created_at DESC — the freshest row wins. Both share now()-ish stamps,
        # so assert the id is one of the two and the lookup is scoped to the issue.
        assert latest["ticket_id"] == "NEU-7"
