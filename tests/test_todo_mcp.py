"""Tool-level tests for ``/mcp/todo`` (5 owner-scoped tools, project 016).

Pulls each tool off the FastMCP instance and invokes its ``fn`` directly
against a live test Postgres, mirroring
``tests/agent_orchestrator/test_orchestrator_mcp.py`` — no HTTP transport,
no MCP client; the tool body runs against real SQL with a controlled
per-user auth-context + ``app.state.ctx`` shim stashed on the in-flight
ASGI scope contextvar.

Coverage per the per-component contract:

* **Happy path** for every tool (``create_todo`` / ``complete_todo`` /
  ``snooze_todo`` / ``set_due`` / ``list_todos``).
* **Owner-scoping** — user B cannot complete / snooze / set-due / see
  user A's to-do; the foreign id surfaces as ``error.code=not_found``.
* **Event side-effect** — each write appends the expected
  ``todo_events`` row(s) AND moves the projection, verified by reading
  the log back through the repo.
* **Auth** — the shared service token is rejected on every tool
  (``write_requires_user_token``); a missing auth context is rejected
  too.
"""

from __future__ import annotations

import contextlib
import json
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
import pytest_asyncio

from neura.db.repositories.todo_repo import TodoRepository
from neura.server import mcp_auth
from neura.todo import todo_mcp

# ---------------------------------------------------------------------------
# DSN resolution (shared with the todo_repo integration suite)
# ---------------------------------------------------------------------------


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
        "todo MCP integration tests require a Postgres DSN. Set "
        "TODO_TEST_DATABASE_URL (or CODE_SESSION_TEST_DATABASE_URL / "
        "AGENT_ORCHESTRATOR_TEST_DATABASE_URL / AGENT_WORKBENCH_TEST_DATABASE_URL / "
        "AGENT_WORKBENCH_DATABASE_URL / DESIGN_SYSTEM_DATABASE_URL) to opt in."
    ),
)


# Schema bootstrap kept inline so the fixture does not depend on Alembic.
# Mirrors migration 051_todo_layer.py, with a users-stub table backing the
# owner FK (identical to tests/test_todo_repo.py).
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
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    await conn.set_type_codec("json", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


class _DatabasePoolAdapter:
    """Minimal ``DatabasePool`` facade over a raw asyncpg pool.

    Matches the adapter in ``tests/test_todo_repo.py`` so the repo + the
    MCP tools run against the same translation path the production pool
    uses (``%s`` → ``$N``).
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


# ---------------------------------------------------------------------------
# Scope shims: a per-user (or shared) auth ctx + an app.state.ctx.db_pool
# stashed on the in-flight scope contextvar, exactly as the production
# BearerAuthASGIMiddleware + bootstrap wiring would arrange.
# ---------------------------------------------------------------------------


class _FakeCtx:
    def __init__(self, db_pool: Any) -> None:
        self.db_pool = db_pool


class _FakeState:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx


class _FakeApp:
    def __init__(self, db_pool: Any) -> None:
        self.state = _FakeState(_FakeCtx(db_pool))


@contextlib.contextmanager
def _install_scope(*, auth: dict[str, Any] | None, db_pool: Any) -> Iterator[dict[str, Any]]:
    """Install an ASGI scope with the given auth ctx + app db pool."""
    scope: dict[str, Any] = {"app": _FakeApp(db_pool)}
    if auth is not None:
        scope[mcp_auth.SCOPE_KEY_AUTH] = auth
    token = mcp_auth.current_scope_var.set(scope)
    try:
        yield scope
    finally:
        with contextlib.suppress(ValueError):
            mcp_auth.current_scope_var.reset(token)


def _user_auth(user_id: str, email: str) -> dict[str, Any]:
    return {
        "kind": "user",
        "client_id": f"user:{user_id}",
        "user_id": user_id,
        "email": email,
    }


_SHARED_AUTH = {"kind": "shared", "client_id": "tok:shared-test"}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture()
async def pool_adapter() -> AsyncIterator[_DatabasePoolAdapter]:
    """A DatabasePool adapter bound to a freshly-truncated test schema."""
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
        yield _DatabasePoolAdapter(pool)
    finally:
        try:
            async with pool.acquire() as conn:
                await conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
        finally:
            await pool.close()


@pytest.fixture()
def mcp() -> Any:
    """A freshly-built FastMCP instance with all five tools."""
    return todo_mcp._build_mcp()


def _get_tool_fn(mcp: Any, name: str) -> Any:
    for tool in mcp._tool_manager.list_tools():
        if tool.name == name:
            return tool.fn
    raise AssertionError(f"tool not registered: {name}")


def _assert_error(result: Any, *, category: str, code: str) -> dict[str, Any]:
    assert isinstance(result, dict), result
    assert "error" in result, result
    err = result["error"]
    assert err["category"] == category, err
    assert err["code"] == code, err
    return err


async def _seed_user(adapter: _DatabasePoolAdapter) -> str:
    user_id = uuid.uuid4().hex[:32]
    await adapter.execute("INSERT INTO public.todo_test_users (id) VALUES (%s)", (user_id,))
    return user_id


# ===========================================================================
# Tool surface
# ===========================================================================


class TestToolSurface:
    def test_exactly_five_tools(self, mcp: Any) -> None:
        names = {t.name for t in mcp._tool_manager.list_tools()}
        assert names == {
            "create_todo",
            "complete_todo",
            "snooze_todo",
            "set_due",
            "list_todos",
        }

    def test_instructions_mention_owner_scoping(self, mcp: Any) -> None:
        assert "owner" in (mcp.instructions or "").lower()
        assert "reply-to-act" in (mcp.instructions or "").lower()


# ===========================================================================
# create_todo
# ===========================================================================


class TestCreateTodo:
    @pytest.mark.asyncio
    async def test_happy_path_and_genesis_event(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter
    ) -> None:
        owner = await _seed_user(pool_adapter)
        fn = _get_tool_fn(mcp, "create_todo")
        with _install_scope(auth=_user_auth(owner, "a@x.ai"), db_pool=pool_adapter):
            result = await fn(title="Ship the brief")

        assert result["title"] == "Ship the brief"
        assert result["owner_user_id"] == owner
        assert result["status"] == "suggested"
        assert result["priority_score"] is None  # no factors yet

        # Event side-effect: exactly one genesis `captured` event.
        repo = TodoRepository(pool_adapter)
        events = await repo.list_events(result["id"], owner_user_id=owner)
        assert [e["kind"] for e in events] == ["captured"]
        assert events[0]["actor"] == "user"
        assert events[0]["actor_user_id"] == owner

    @pytest.mark.asyncio
    async def test_with_source_writes_provenance_row(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter
    ) -> None:
        owner = await _seed_user(pool_adapter)
        fn = _get_tool_fn(mcp, "create_todo")
        with _install_scope(auth=_user_auth(owner, "a@x.ai"), db_pool=pool_adapter):
            result = await fn(
                title="From Slack",
                source_type="slack",
                source_ref="https://slack/permalink",
                source_excerpt="can you handle X",
            )
        repo = TodoRepository(pool_adapter)
        sources = await repo.list_sources(result["id"], owner_user_id=owner)
        assert len(sources) == 1
        assert sources[0]["source_type"] == "slack"
        assert sources[0]["source_ref"] == "https://slack/permalink"
        assert sources[0]["captured_via"] == "mcp"

    @pytest.mark.asyncio
    async def test_due_at_round_trips_iso(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter
    ) -> None:
        owner = await _seed_user(pool_adapter)
        fn = _get_tool_fn(mcp, "create_todo")
        due = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
        with _install_scope(auth=_user_auth(owner, "a@x.ai"), db_pool=pool_adapter):
            result = await fn(title="Deadline", due_at=due)
        assert result["due_at"] is not None
        assert datetime.fromisoformat(result["due_at"]) == due
        assert result["due_is_inferred"] is False

    @pytest.mark.asyncio
    async def test_shared_token_rejected(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter
    ) -> None:
        fn = _get_tool_fn(mcp, "create_todo")
        with _install_scope(auth=_SHARED_AUTH, db_pool=pool_adapter):
            result = await fn(title="nope")
        _assert_error(result, category="client", code="write_requires_user_token")

    @pytest.mark.asyncio
    async def test_missing_auth_rejected(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter
    ) -> None:
        fn = _get_tool_fn(mcp, "create_todo")
        with _install_scope(auth=None, db_pool=pool_adapter):
            result = await fn(title="nope")
        _assert_error(result, category="client", code="write_requires_user_token")

    @pytest.mark.asyncio
    async def test_unknown_owner_fk_is_client_error(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter
    ) -> None:
        # A per-user token whose user row does not exist → FK violation,
        # surfaced as a client invalid_input (not a 500).
        ghost = uuid.uuid4().hex[:32]
        fn = _get_tool_fn(mcp, "create_todo")
        with _install_scope(auth=_user_auth(ghost, "ghost@x.ai"), db_pool=pool_adapter):
            result = await fn(title="orphan")
        _assert_error(result, category="client", code="invalid_input")


# ===========================================================================
# complete_todo
# ===========================================================================


class TestCompleteTodo:
    @pytest.mark.asyncio
    async def test_happy_path_and_event(self, mcp: Any, pool_adapter: _DatabasePoolAdapter) -> None:
        owner = await _seed_user(pool_adapter)
        repo = TodoRepository(pool_adapter)
        created = await repo.create_todo(owner_user_id=owner, title="x", actor_user_id=owner)

        fn = _get_tool_fn(mcp, "complete_todo")
        with _install_scope(auth=_user_auth(owner, "a@x.ai"), db_pool=pool_adapter):
            result = await fn(todo_id=created["id"])

        assert result["status"] == "done"
        assert result["completed_by"] == owner
        assert result["completed_at"] is not None

        events = await repo.list_events(created["id"], owner_user_id=owner)
        assert [e["kind"] for e in events] == ["captured", "completed"]

    @pytest.mark.asyncio
    async def test_other_owner_cannot_complete(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter
    ) -> None:
        owner_a = await _seed_user(pool_adapter)
        owner_b = await _seed_user(pool_adapter)
        repo = TodoRepository(pool_adapter)
        created = await repo.create_todo(
            owner_user_id=owner_a, title="a-owned", actor_user_id=owner_a
        )

        fn = _get_tool_fn(mcp, "complete_todo")
        with _install_scope(auth=_user_auth(owner_b, "b@x.ai"), db_pool=pool_adapter):
            result = await fn(todo_id=created["id"])
        _assert_error(result, category="client", code="not_found")

        # The to-do was NOT mutated and NO event was appended by B.
        a_view = await repo.get(created["id"], owner_user_id=owner_a)
        assert a_view["status"] == "suggested"
        events = await repo.list_events(created["id"], owner_user_id=owner_a)
        assert [e["kind"] for e in events] == ["captured"]

    @pytest.mark.asyncio
    async def test_unknown_id_not_found(self, mcp: Any, pool_adapter: _DatabasePoolAdapter) -> None:
        owner = await _seed_user(pool_adapter)
        fn = _get_tool_fn(mcp, "complete_todo")
        with _install_scope(auth=_user_auth(owner, "a@x.ai"), db_pool=pool_adapter):
            result = await fn(todo_id=str(uuid.uuid4()))
        _assert_error(result, category="client", code="not_found")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tool", ["complete_todo", "snooze_todo", "set_due"])
    async def test_malformed_id_is_client_not_found(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter, tool: str
    ) -> None:
        # An LLM/agent-supplied non-UUID id must NOT become a
        # server:internal_error (raw asyncpg DataError) — it collapses to
        # the same client:not_found a valid-but-foreign id gets. This is
        # the LLM trust-boundary guard.
        owner = await _seed_user(pool_adapter)
        fn = _get_tool_fn(mcp, tool)
        kwargs: dict[str, Any] = {"todo_id": "not-a-uuid"}
        if tool == "snooze_todo":
            kwargs["defer_until"] = datetime.now(UTC) + timedelta(days=1)
        if tool == "set_due":
            kwargs["due_at"] = datetime(2026, 7, 4, tzinfo=UTC)
        with _install_scope(auth=_user_auth(owner, "a@x.ai"), db_pool=pool_adapter):
            result = await fn(**kwargs)
        _assert_error(result, category="client", code="not_found")


# ===========================================================================
# snooze_todo
# ===========================================================================


class TestSnoozeTodo:
    @pytest.mark.asyncio
    async def test_happy_path_and_event(self, mcp: Any, pool_adapter: _DatabasePoolAdapter) -> None:
        owner = await _seed_user(pool_adapter)
        repo = TodoRepository(pool_adapter)
        created = await repo.create_todo(owner_user_id=owner, title="x", actor_user_id=owner)
        defer = datetime.now(UTC) + timedelta(days=2)

        fn = _get_tool_fn(mcp, "snooze_todo")
        with _install_scope(auth=_user_auth(owner, "a@x.ai"), db_pool=pool_adapter):
            result = await fn(todo_id=created["id"], defer_until=defer)

        # Future defer_until → still reads as snoozed.
        assert result["status"] == "snoozed"
        assert datetime.fromisoformat(result["defer_until"]) == defer

        events = await repo.list_events(created["id"], owner_user_id=owner)
        assert [e["kind"] for e in events] == ["captured", "snoozed"]

    @pytest.mark.asyncio
    async def test_elapsed_snooze_reads_active(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter
    ) -> None:
        owner = await _seed_user(pool_adapter)
        repo = TodoRepository(pool_adapter)
        created = await repo.create_todo(owner_user_id=owner, title="x", actor_user_id=owner)
        past = datetime.now(UTC) - timedelta(minutes=5)

        snooze = _get_tool_fn(mcp, "snooze_todo")
        list_fn = _get_tool_fn(mcp, "list_todos")
        with _install_scope(auth=_user_auth(owner, "a@x.ai"), db_pool=pool_adapter):
            await snooze(todo_id=created["id"], defer_until=past)
            listed = await list_fn(status="active")
        # An elapsed snooze surfaces under the active filter.
        assert [t["id"] for t in listed["items"]] == [str(created["id"])]
        assert listed["items"][0]["status"] == "active"

    @pytest.mark.asyncio
    async def test_other_owner_cannot_snooze(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter
    ) -> None:
        owner_a = await _seed_user(pool_adapter)
        owner_b = await _seed_user(pool_adapter)
        repo = TodoRepository(pool_adapter)
        created = await repo.create_todo(owner_user_id=owner_a, title="a", actor_user_id=owner_a)

        fn = _get_tool_fn(mcp, "snooze_todo")
        with _install_scope(auth=_user_auth(owner_b, "b@x.ai"), db_pool=pool_adapter):
            result = await fn(
                todo_id=created["id"], defer_until=datetime.now(UTC) + timedelta(days=1)
            )
        _assert_error(result, category="client", code="not_found")
        events = await repo.list_events(created["id"], owner_user_id=owner_a)
        assert [e["kind"] for e in events] == ["captured"]


# ===========================================================================
# set_due
# ===========================================================================


class TestSetDue:
    @pytest.mark.asyncio
    async def test_happy_path_and_event(self, mcp: Any, pool_adapter: _DatabasePoolAdapter) -> None:
        owner = await _seed_user(pool_adapter)
        repo = TodoRepository(pool_adapter)
        created = await repo.create_todo(owner_user_id=owner, title="x", actor_user_id=owner)
        due = datetime(2026, 7, 4, 12, 0, tzinfo=UTC)

        fn = _get_tool_fn(mcp, "set_due")
        with _install_scope(auth=_user_auth(owner, "a@x.ai"), db_pool=pool_adapter):
            result = await fn(todo_id=created["id"], due_at=due)

        assert datetime.fromisoformat(result["due_at"]) == due
        assert result["due_is_inferred"] is False
        # set_due is an `edited` event and leaves status untouched.
        assert result["status"] == "suggested"

        events = await repo.list_events(created["id"], owner_user_id=owner)
        assert [e["kind"] for e in events] == ["captured", "edited"]
        assert events[1]["payload"]["due_at"] == due.isoformat()

    @pytest.mark.asyncio
    async def test_other_owner_cannot_set_due(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter
    ) -> None:
        owner_a = await _seed_user(pool_adapter)
        owner_b = await _seed_user(pool_adapter)
        repo = TodoRepository(pool_adapter)
        created = await repo.create_todo(owner_user_id=owner_a, title="a", actor_user_id=owner_a)

        fn = _get_tool_fn(mcp, "set_due")
        with _install_scope(auth=_user_auth(owner_b, "b@x.ai"), db_pool=pool_adapter):
            result = await fn(todo_id=created["id"], due_at=datetime(2026, 7, 4, tzinfo=UTC))
        _assert_error(result, category="client", code="not_found")
        events = await repo.list_events(created["id"], owner_user_id=owner_a)
        assert [e["kind"] for e in events] == ["captured"]


# ===========================================================================
# list_todos
# ===========================================================================


class TestListTodos:
    @pytest.mark.asyncio
    async def test_owner_scoped_listing(self, mcp: Any, pool_adapter: _DatabasePoolAdapter) -> None:
        owner_a = await _seed_user(pool_adapter)
        owner_b = await _seed_user(pool_adapter)
        repo = TodoRepository(pool_adapter)
        a1 = await repo.create_todo(owner_user_id=owner_a, title="a-one", actor_user_id=owner_a)
        await repo.create_todo(owner_user_id=owner_b, title="b-one", actor_user_id=owner_b)

        fn = _get_tool_fn(mcp, "list_todos")
        with _install_scope(auth=_user_auth(owner_a, "a@x.ai"), db_pool=pool_adapter):
            listed = await fn()

        # Only A's to-do — B's is invisible. (The MCP layer stringifies the
        # UUID id, so compare against str(...).)
        assert listed["count"] == 1
        assert [t["id"] for t in listed["items"]] == [str(a1["id"])]
        assert all(t["owner_user_id"] == owner_a for t in listed["items"])

    @pytest.mark.asyncio
    async def test_terminal_excluded_by_default(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter
    ) -> None:
        owner = await _seed_user(pool_adapter)
        repo = TodoRepository(pool_adapter)
        open_todo = await repo.create_todo(owner_user_id=owner, title="open", actor_user_id=owner)
        done_todo = await repo.create_todo(owner_user_id=owner, title="done", actor_user_id=owner)
        await repo.complete(done_todo["id"], owner_user_id=owner, actor_user_id=owner)

        fn = _get_tool_fn(mcp, "list_todos")
        with _install_scope(auth=_user_auth(owner, "a@x.ai"), db_pool=pool_adapter):
            default_list = await fn()
            with_terminal = await fn(include_terminal=True)

        assert [t["id"] for t in default_list["items"]] == [str(open_todo["id"])]
        assert {t["id"] for t in with_terminal["items"]} == {
            str(open_todo["id"]),
            str(done_todo["id"]),
        }

    @pytest.mark.asyncio
    async def test_shared_token_rejected(
        self, mcp: Any, pool_adapter: _DatabasePoolAdapter
    ) -> None:
        # list_todos is owner-scoped too — the shared token has no owner.
        fn = _get_tool_fn(mcp, "list_todos")
        with _install_scope(auth=_SHARED_AUTH, db_pool=pool_adapter):
            result = await fn()
        _assert_error(result, category="client", code="write_requires_user_token")


# ===========================================================================
# DB-pool resolution failure
# ===========================================================================


class TestDbPoolResolution:
    @pytest.mark.asyncio
    async def test_missing_pool_is_db_unavailable(self, mcp: Any) -> None:
        owner = uuid.uuid4().hex[:32]
        fn = _get_tool_fn(mcp, "list_todos")
        # Auth present, but no app db pool on the scope.
        with _install_scope(auth=_user_auth(owner, "a@x.ai"), db_pool=None):
            result = await fn()
        _assert_error(result, category="external", code="db_unavailable")
