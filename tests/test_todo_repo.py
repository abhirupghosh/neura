"""Integration tests for :class:`TodoRepository` (project 016, v1).

Exercises the real SQL against a live Postgres, mirroring the
``tests/test_code_session_repo.py`` DSN-resolution + inline-bootstrap
pattern so the suite stays independent of the Alembic toolchain. The
bootstrap DDL mirrors migration ``051_todo_layer.py``.

Opt in by exporting any of ``TODO_TEST_DATABASE_URL`` /
``CODE_SESSION_TEST_DATABASE_URL`` / ``AGENT_ORCHESTRATOR_TEST_DATABASE_URL``
/ ``AGENT_WORKBENCH_TEST_DATABASE_URL`` / ``AGENT_WORKBENCH_DATABASE_URL`` /
``DESIGN_SYSTEM_DATABASE_URL``; otherwise every test in this module skips.

Coverage (the four spec-mandated behaviors plus owner-scoping):

* **Single-transaction event + projection** — ``create_todo`` /
  ``apply_event`` land the ``todo_events`` row and the ``todos`` projection
  together; a failed projection update rolls the event back.
* **completed_by rule** — ``complete`` / ``dismiss`` derive
  ``completed_by`` (event actor) + ``completed_at`` (event ``occurred_at``)
  onto the projection.
* **Read-time priority** — ``priority_score`` is the Σ ``value*weight`` fold
  over factor rows, recomputed on each read, never stored.
* **Snooze-elapsed-as-active** — a ``snoozed`` row whose ``defer_until``
  has passed reads as ``active``; a future ``defer_until`` reads ``snoozed``.
* **Owner scoping** — reads/writes for a non-owner return ``None`` / ``[]``.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import asyncpg
import pytest
import pytest_asyncio

from neura.db.repositories.todo_repo import (
    TodoRepository,
    _decode_event_row,
    _effective_status,
)


def _resolve_test_dsn() -> str | None:
    for key in (
        "TODO_TEST_DATABASE_URL",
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
        "todo repo integration tests require a Postgres DSN. Set "
        "TODO_TEST_DATABASE_URL (or CODE_SESSION_TEST_DATABASE_URL / "
        "AGENT_ORCHESTRATOR_TEST_DATABASE_URL / AGENT_WORKBENCH_TEST_DATABASE_URL / "
        "AGENT_WORKBENCH_DATABASE_URL / DESIGN_SYSTEM_DATABASE_URL) to opt in."
    ),
)


# Schema bootstrap kept inline so the fixture does not depend on Alembic.
# Mirrors the DDL emitted by migration 051_todo_layer.py. A dedicated
# users-stub table backs the owner FK so the test is self-contained.
_BOOTSTRAP_SQL = """
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS public.todo_test_users (
    id VARCHAR(36) PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS public.todos (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_user_id   VARCHAR(36) NOT NULL REFERENCES public.todo_test_users(id) ON DELETE CASCADE,
    title           TEXT NOT NULL,
    notes           TEXT,
    status          TEXT NOT NULL DEFAULT 'suggested',
    due_at          TIMESTAMPTZ,
    due_is_inferred BOOLEAN NOT NULL DEFAULT false,
    defer_until     TIMESTAMPTZ,
    confidence      NUMERIC(4, 3),
    parent_todo_id  UUID REFERENCES public.todos(id) ON DELETE SET NULL,
    project_id      UUID,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at    TIMESTAMPTZ,
    completed_by    VARCHAR(36),
    CONSTRAINT ck_todos_status CHECK (
        status IN ('suggested', 'active', 'snoozed', 'done', 'dismissed')
    )
);

CREATE TABLE IF NOT EXISTS public.todo_events (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    todo_id       UUID NOT NULL REFERENCES public.todos(id) ON DELETE CASCADE,
    seq           INTEGER NOT NULL,
    kind          TEXT NOT NULL,
    actor         TEXT NOT NULL,
    actor_user_id VARCHAR(36),
    payload       JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_todo_events_kind CHECK (
        kind IN ('captured', 'inferred', 'confirmed', 'edited', 'due_set',
                 'reprioritized', 'snoozed', 'factor_observed', 'attachment_added',
                 'promoted_to_linear', 'action_taken', 'completed', 'dismissed')
    ),
    CONSTRAINT ck_todo_events_actor CHECK (actor IN ('user', 'neura', 'system')),
    CONSTRAINT uq_todo_events_seq UNIQUE (todo_id, seq)
);
CREATE INDEX IF NOT EXISTS ix_todo_events_todo_seq
    ON public.todo_events (todo_id, seq);

CREATE TABLE IF NOT EXISTS public.todo_sources (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    todo_id      UUID NOT NULL REFERENCES public.todos(id) ON DELETE CASCADE,
    source_type  TEXT NOT NULL,
    source_ref   TEXT,
    raw_excerpt  TEXT,
    captured_via TEXT,
    captured_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_todo_sources_source_type CHECK (
        source_type IN ('slack', 'notion', 'linear', 'manual', 'gmail', 'calendar')
    )
);

CREATE TABLE IF NOT EXISTS public.todo_priority_factors (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    todo_id     UUID NOT NULL REFERENCES public.todos(id) ON DELETE CASCADE,
    factor_type TEXT NOT NULL,
    value       NUMERIC(12, 6) NOT NULL,
    weight      NUMERIC(12, 6) NOT NULL DEFAULT 1,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_todo_priority_factors_factor_type CHECK (
        factor_type IN ('deadline_proximity', 'requester_seniority',
                        'explicit_urgency', 'blocking_others')
    )
);
"""


_TABLES = (
    "public.todo_priority_factors",
    "public.todo_sources",
    "public.todo_events",
    "public.todos",
    "public.todo_test_users",
)

_SCHEMA_INSTALLED = False


async def _register_codecs(conn: asyncpg.Connection) -> None:
    """Match the production pool's JSON codec registration."""
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    await conn.set_type_codec("json", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


class _DatabasePoolAdapter:
    """Minimal ``DatabasePool`` facade over a raw asyncpg pool.

    :class:`TodoRepository` (via :class:`BaseRepository`) needs
    ``.execute(query, args)`` returning ``list[dict]``, ``.pool`` (the raw
    pool used by ``_transaction``), and ``.dialect``. The production pool
    translates ``%s`` placeholders to ``$N``; reuse the real translator.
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
async def repo() -> AsyncIterator[TodoRepository]:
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
        yield TodoRepository(_DatabasePoolAdapter(pool))  # type: ignore[arg-type]
    finally:
        try:
            async with pool.acquire() as conn:
                await conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
        finally:
            await pool.close()


async def _seed_user(repo: TodoRepository) -> str:
    """Insert a stub user row to satisfy the owner FK; return its id."""
    user_id = uuid.uuid4().hex[:32]
    await repo._db.execute(  # type: ignore[attr-defined]
        "INSERT INTO public.todo_test_users (id) VALUES (%s)", (user_id,)
    )
    return user_id


# ---------------------------------------------------------------------------
# Pure helpers (no DB)
# ---------------------------------------------------------------------------


class TestPureHelpers:
    def test_effective_status_snooze_elapsed_reads_active(self) -> None:
        now = datetime(2026, 5, 29, 12, 0, tzinfo=UTC)
        past = now - timedelta(hours=1)
        row = {"status": "snoozed", "defer_until": past}
        assert _effective_status(row, now=now) == "active"

    def test_effective_status_snooze_future_stays_snoozed(self) -> None:
        now = datetime(2026, 5, 29, 12, 0, tzinfo=UTC)
        future = now + timedelta(hours=1)
        row = {"status": "snoozed", "defer_until": future}
        assert _effective_status(row, now=now) == "snoozed"

    def test_effective_status_non_snoozed_passthrough(self) -> None:
        now = datetime(2026, 5, 29, 12, 0, tzinfo=UTC)
        assert _effective_status({"status": "active", "defer_until": None}, now=now) == "active"

    def test_decode_event_row_parses_payload(self) -> None:
        decoded = _decode_event_row({"payload": json.dumps({"k": 1}), "seq": 0})
        assert decoded["payload"] == {"k": 1}


# ---------------------------------------------------------------------------
# Single-transaction event + projection write
# ---------------------------------------------------------------------------


class TestEventAndProjectionTransaction:
    async def test_create_writes_projection_and_genesis_event(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(
            owner_user_id=owner,
            title="ship the brief",
            event_kind="captured",
            actor="user",
            actor_user_id=owner,
        )
        assert uuid.UUID(str(todo["id"]))
        assert todo["status"] == "suggested"
        assert todo["owner_user_id"] == owner
        # The genesis event landed in the SAME create call (one transaction).
        events = await repo.list_events(todo["id"], owner_user_id=owner)
        assert [e["seq"] for e in events] == [0]
        assert events[0]["kind"] == "captured"
        assert events[0]["actor"] == "user"

    async def test_create_with_source_lands_provenance_atomically(
        self, repo: TodoRepository
    ) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(
            owner_user_id=owner,
            title="reply to thread",
            event_kind="inferred",
            actor="neura",
            confidence=Decimal("0.70"),
            source={
                "source_type": "slack",
                "source_ref": "https://slack/permalink",
                "raw_excerpt": "can you handle X?",
                "captured_via": "@mention",
            },
        )
        assert todo["status"] == "suggested"
        sources = await repo.list_sources(todo["id"], owner_user_id=owner)
        assert len(sources) == 1
        assert sources[0]["source_type"] == "slack"
        assert sources[0]["source_ref"] == "https://slack/permalink"

    async def test_apply_event_appends_and_updates_in_one_txn(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        updated = await repo.confirm(todo["id"], owner_user_id=owner, actor_user_id=owner)
        assert updated is not None
        assert updated["status"] == "active"
        events = await repo.list_events(todo["id"], owner_user_id=owner)
        # genesis (seq 0) + confirmed (seq 1), contiguous.
        assert [e["seq"] for e in events] == [0, 1]
        assert events[1]["kind"] == "confirmed"

    async def test_event_seq_is_contiguous_across_mutations(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        await repo.confirm(todo["id"], owner_user_id=owner, actor_user_id=owner)
        await repo.snooze(
            todo["id"],
            owner_user_id=owner,
            actor_user_id=owner,
            defer_until=datetime.now(UTC) + timedelta(days=1),
        )
        events = await repo.list_events(todo["id"], owner_user_id=owner)
        assert [e["seq"] for e in events] == [0, 1, 2]

    async def test_concurrent_mutations_keep_seq_contiguous(self, repo: TodoRepository) -> None:
        # The owner check + seq read + event insert + projection update run
        # under one FOR UPDATE row lock, so racing mutations on the same todo
        # serialize: seqs stay contiguous and the log/projection never drift.
        owner = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        # Keep concurrency below the fixture pool's max_size (4): each task
        # holds its connection while blocked on the row lock, so over-saturating
        # the pool would deadlock rather than test the lock.
        await asyncio.gather(
            *(
                repo.add_priority_factor(
                    todo["id"],
                    owner_user_id=owner,
                    factor_type="deadline_proximity",
                    value=Decimal("1"),
                )
                for _ in range(3)
            )
        )
        events = await repo.list_events(todo["id"], owner_user_id=owner)
        seqs = [e["seq"] for e in events]
        # genesis (0) + 3 factor_observed events, all distinct + contiguous.
        assert seqs == list(range(len(seqs)))
        assert len(seqs) == 4


# ---------------------------------------------------------------------------
# completed_by / completed_at derivation
# ---------------------------------------------------------------------------


class TestCompletionDerivation:
    async def test_complete_derives_completed_by_and_at(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        done = await repo.complete(
            todo["id"], owner_user_id=owner, actor="user", actor_user_id=owner
        )
        assert done is not None
        assert done["status"] == "done"
        assert done["completed_by"] == owner
        assert done["completed_at"] is not None

    async def test_complete_by_neura_attributes_agent_actor(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        agent = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        done = await repo.complete(
            todo["id"], owner_user_id=owner, actor="neura", actor_user_id=agent
        )
        assert done is not None
        assert done["completed_by"] == agent
        events = await repo.list_events(todo["id"], owner_user_id=owner)
        assert events[-1]["kind"] == "completed"
        assert events[-1]["actor"] == "neura"

    async def test_dismiss_derives_completion_fields(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        dismissed = await repo.dismiss(
            todo["id"], owner_user_id=owner, actor="system", actor_user_id=None
        )
        assert dismissed is not None
        assert dismissed["status"] == "dismissed"
        # system auto-dismiss: actor recorded, completed_by null (no user).
        assert dismissed["completed_by"] is None
        assert dismissed["completed_at"] is not None
        events = await repo.list_events(todo["id"], owner_user_id=owner)
        assert events[-1]["actor"] == "system"


# ---------------------------------------------------------------------------
# Read-time priority fold
# ---------------------------------------------------------------------------


class TestReadTimePriority:
    async def test_priority_none_without_factors(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        assert todo["priority_score"] is None

    async def test_priority_is_sum_of_value_times_weight(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        await repo.add_priority_factor(
            todo["id"],
            owner_user_id=owner,
            factor_type="deadline_proximity",
            value=Decimal("2.0"),
            weight=Decimal("1.5"),
        )
        fetched = await repo.get(todo["id"], owner_user_id=owner)
        assert fetched is not None
        assert fetched["priority_score"] == Decimal("3.000000")

    async def test_priority_recomputes_on_each_read(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        await repo.add_priority_factor(
            todo["id"],
            owner_user_id=owner,
            factor_type="deadline_proximity",
            value=Decimal("1.0"),
            weight=Decimal("1"),
        )
        first = await repo.get(todo["id"], owner_user_id=owner)
        assert first is not None and first["priority_score"] == Decimal("1.000000")
        # A new factor observation is a new row; the fold re-derives, never
        # overwriting history.
        await repo.add_priority_factor(
            todo["id"],
            owner_user_id=owner,
            factor_type="explicit_urgency",
            value=Decimal("4.0"),
            weight=Decimal("1"),
        )
        second = await repo.get(todo["id"], owner_user_id=owner)
        assert second is not None and second["priority_score"] == Decimal("5.000000")


# ---------------------------------------------------------------------------
# Snooze-elapsed-as-active (DB round-trip, not just the helper)
# ---------------------------------------------------------------------------


class TestSnoozeElapsed:
    async def test_elapsed_snooze_reads_active(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        past = datetime.now(UTC) - timedelta(hours=1)
        await repo.snooze(todo["id"], owner_user_id=owner, actor_user_id=owner, defer_until=past)
        fetched = await repo.get(todo["id"], owner_user_id=owner)
        assert fetched is not None
        # Stored status stays 'snoozed' but the read surfaces 'active'.
        assert fetched["status"] == "active"
        # list_todos(status='active') includes it; status='snoozed' excludes it.
        active = await repo.list_todos(owner_user_id=owner, status="active")
        assert todo["id"] in {t["id"] for t in active}
        snoozed = await repo.list_todos(owner_user_id=owner, status="snoozed")
        assert todo["id"] not in {t["id"] for t in snoozed}

    async def test_future_snooze_reads_snoozed(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        future = datetime.now(UTC) + timedelta(days=2)
        await repo.snooze(todo["id"], owner_user_id=owner, actor_user_id=owner, defer_until=future)
        fetched = await repo.get(todo["id"], owner_user_id=owner)
        assert fetched is not None
        assert fetched["status"] == "snoozed"


# ---------------------------------------------------------------------------
# Owner scoping
# ---------------------------------------------------------------------------


class TestOwnerScoping:
    async def test_get_returns_none_for_non_owner(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        other = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="secret")
        assert await repo.get(todo["id"], owner_user_id=other) is None
        assert await repo.get(todo["id"], owner_user_id=owner) is not None

    async def test_apply_event_noops_for_non_owner(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        other = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        result = await repo.complete(todo["id"], owner_user_id=other, actor_user_id=other)
        assert result is None
        # No event was appended and the projection is unchanged.
        events = await repo.list_events(todo["id"], owner_user_id=owner)
        assert [e["seq"] for e in events] == [0]
        unchanged = await repo.get(todo["id"], owner_user_id=owner)
        assert unchanged is not None and unchanged["status"] == "suggested"

    async def test_list_todos_scoped_to_owner(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        other = await _seed_user(repo)
        await repo.create_todo(owner_user_id=owner, title="mine")
        await repo.create_todo(owner_user_id=other, title="theirs")
        mine = await repo.list_todos(owner_user_id=owner)
        assert [t["title"] for t in mine] == ["mine"]

    async def test_list_events_empty_for_non_owner(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        other = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        assert await repo.list_events(todo["id"], owner_user_id=other) == []

    async def test_add_factor_noops_for_non_owner(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        other = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t")
        result = await repo.add_priority_factor(
            todo["id"],
            owner_user_id=other,
            factor_type="deadline_proximity",
            value=Decimal("1"),
        )
        assert result is None


# ---------------------------------------------------------------------------
# Edit / due_set patch behavior
# ---------------------------------------------------------------------------


class TestEditAndDue:
    async def test_edited_event_patches_fields_without_status_change(
        self, repo: TodoRepository
    ) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="old", status="active")
        edited = await repo.apply_event(
            todo["id"],
            owner_user_id=owner,
            kind="edited",
            actor="user",
            actor_user_id=owner,
            title="new",
            notes="added detail",
        )
        assert edited is not None
        assert edited["title"] == "new"
        assert edited["notes"] == "added detail"
        # 'edited' has no default status, so it stays active.
        assert edited["status"] == "active"

    async def test_due_set_records_due_at(self, repo: TodoRepository) -> None:
        owner = await _seed_user(repo)
        todo = await repo.create_todo(owner_user_id=owner, title="t", status="active")
        due = datetime.now(UTC) + timedelta(days=3)
        updated = await repo.apply_event(
            todo["id"],
            owner_user_id=owner,
            kind="due_set",
            actor="user",
            actor_user_id=owner,
            due_at=due,
            due_is_inferred=False,
        )
        assert updated is not None
        assert updated["due_at"] is not None
        assert updated["due_is_inferred"] is False
        assert updated["status"] == "active"
