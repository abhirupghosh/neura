"""Tests for the to-do confirm loop (project 016 §Capture flow step 6).

Two layers:

* **Route / trust-boundary** (no DB): a bare FastAPI app with
  ``register_todo_confirm`` mounted, exercised through ``httpx.AsyncClient``.
  Asserts the Slack signature gate rejects unsigned / mis-signed requests
  BEFORE any dispatch, and that a valid Add / Edit-due / Dismiss callback
  routes to the owner-scoped repo method with the resolved owner. The repo is
  faked so these run without Postgres.

* **Projection + event + TTL** (DSN-gated): the real :class:`TodoRepository`
  against a live Postgres (skips when no DSN is set, mirroring
  ``tests/test_todo_repo.py``). Asserts each confirm action appends the right
  ``todo_events`` row AND folds the projection in one transaction, and that
  :meth:`TodoRepository.sweep_stale_suggestions` auto-dismisses a 7-day-stale
  suggestion as ``todo_events(dismissed, actor='system')``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from neura.server.todo_confirm import TODO_INTERACTIVITY_PATH, register_todo_confirm
from neura.slack.todo_confirm import (
    ACTION_CONFIRM,
    ACTION_DISMISS,
    ACTION_EDIT_DUE,
    EDIT_DUE_CALLBACK_ID,
    TODO_CONFIRM_ACTION_IDS,
    build_confirm_blocks,
    build_edit_due_modal,
)

_SIGNING_SECRET = "test-slack-signing-secret"
_OWNER_EMAIL = "owner@abhirupghosh.com"
_OWNER_ID = str(uuid.UUID("11111111-1111-1111-1111-111111111111"))
_SLACK_USER = "U_OWNER"


def _sign(secret: str, *, body: str, timestamp: str) -> str:
    base = f"v0:{timestamp}:{body}".encode()
    digest = hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return f"v0={digest}"


# ---------------------------------------------------------------------------
# Block Kit renderer (pure)
# ---------------------------------------------------------------------------


class TestRenderer:
    def test_confirm_blocks_embed_todo_id_in_every_button(self) -> None:
        blocks = build_confirm_blocks(todo_id="todo-42", title="Ship the thing")
        actions = next(b for b in blocks if b["type"] == "actions")
        action_ids = {el["action_id"] for el in actions["elements"]}
        assert action_ids == TODO_CONFIRM_ACTION_IDS
        for el in actions["elements"]:
            assert el["value"] == "todo-42"
        assert actions["block_id"] == "todo_confirm:todo-42"

    def test_confirm_blocks_escape_title_mrkdwn(self) -> None:
        blocks = build_confirm_blocks(todo_id="t1", title="a & b <c>")
        section = blocks[0]
        assert "&amp;" in section["text"]["text"]
        assert "&lt;c&gt;" in section["text"]["text"]

    def test_due_hint_surfaced_in_context(self) -> None:
        blocks = build_confirm_blocks(todo_id="t1", title="x", due_hint="by Friday")
        ctx = next(b for b in blocks if b["type"] == "context")
        assert "by Friday" in ctx["elements"][0]["text"]

    def test_edit_due_modal_carries_todo_id_in_private_metadata(self) -> None:
        modal = build_edit_due_modal(todo_id="todo-9", title="x")
        assert modal["callback_id"] == EDIT_DUE_CALLBACK_ID
        meta = json.loads(modal["private_metadata"])
        assert meta["todo_id"] == "todo-9"


# ---------------------------------------------------------------------------
# Route / trust-boundary layer (faked repo, no DB)
# ---------------------------------------------------------------------------


class _FakeDbPool:
    """Owner-resolution facade: maps the seeded email → the owner user id."""

    def __init__(self, *, email_to_id: dict[str, str]) -> None:
        self._email_to_id = email_to_id

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        # The only query this layer issues is the users-by-email lookup.
        assert "FROM users" in query
        email = args[0]
        for known_email, uid in self._email_to_id.items():
            if known_email.lower() == str(email).lower():
                return [{"id": uid}]
        return []


class _FakeTodoRepo:
    """Records owner-scoped calls; returns a row unless the owner mismatches."""

    def __init__(self, *, owned_ids: set[str]) -> None:
        self._owned = owned_ids
        self.calls: list[dict[str, Any]] = []

    async def confirm(self, todo_id: str, *, owner_user_id: str, actor_user_id: str) -> dict | None:
        self.calls.append(
            {"op": "confirm", "todo_id": todo_id, "owner": owner_user_id, "actor": actor_user_id}
        )
        return self._row(todo_id, owner_user_id, "active")

    async def dismiss(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        actor: str = "user",
        actor_user_id: str | None = None,
    ) -> dict | None:
        self.calls.append(
            {"op": "dismiss", "todo_id": todo_id, "owner": owner_user_id, "actor": actor}
        )
        return self._row(todo_id, owner_user_id, "dismissed")

    async def edit_due(
        self, todo_id: str, *, owner_user_id: str, actor_user_id: str, due_at: datetime
    ) -> dict | None:
        self.calls.append(
            {"op": "edit_due", "todo_id": todo_id, "owner": owner_user_id, "due_at": due_at}
        )
        return self._row(todo_id, owner_user_id, "suggested")

    def _row(self, todo_id: str, owner: str, status: str) -> dict | None:
        # Owner scoping: an id the owner does not own returns None (the repo's
        # real owner gate behavior — no cross-owner write path).
        if todo_id not in self._owned:
            return None
        return {"id": todo_id, "owner_user_id": owner, "status": status}


@pytest_asyncio.fixture()
async def route_ctx(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[dict[str, Any]]:
    """Bare app with the confirm route mounted + faked owner-resolution / repo."""

    async def _fake_resolve(slack_user_id: str) -> str | None:
        return _OWNER_EMAIL if slack_user_id == _SLACK_USER else None

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", _fake_resolve)

    repo = _FakeTodoRepo(owned_ids={"todo-1"})
    db_pool = _FakeDbPool(email_to_id={_OWNER_EMAIL: _OWNER_ID})

    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.db_pool = db_pool  # type: ignore[attr-defined]
    ctx.todo_repo = repo  # type: ignore[attr-defined]

    app = FastAPI()
    app.state.ctx = ctx
    register_todo_confirm(app, _SIGNING_SECRET)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield {"client": client, "repo": repo}


def _button_payload(*, action_id: str, todo_id: str, slack_user: str = _SLACK_USER) -> dict:
    return {
        "type": "block_actions",
        "user": {"id": slack_user},
        "actions": [
            {
                "type": "button",
                "action_id": action_id,
                "block_id": f"todo_confirm:{todo_id}",
                "value": todo_id,
            }
        ],
    }


def _modal_payload(
    *, todo_id: str, selected_date: str | None, slack_user: str = _SLACK_USER
) -> dict:
    element: dict[str, Any] = {"type": "datepicker"}
    if selected_date is not None:
        element["selected_date"] = selected_date
    return {
        "type": "view_submission",
        "user": {"id": slack_user},
        "view": {
            "callback_id": EDIT_DUE_CALLBACK_ID,
            "private_metadata": json.dumps({"todo_id": todo_id}),
            "state": {"values": {"due_date": {"due_date_value": element}}},
        },
    }


async def _post(client: AsyncClient, payload: dict, *, sign: bool = True) -> Any:
    body = "payload=" + json.dumps(payload)
    ts = str(int(time.time()))
    headers = {"content-type": "application/x-www-form-urlencoded"}
    if sign:
        headers["x-slack-request-timestamp"] = ts
        headers["x-slack-signature"] = _sign(_SIGNING_SECRET, body=body, timestamp=ts)
    return await client.post(TODO_INTERACTIVITY_PATH, content=body, headers=headers)


@pytest.mark.asyncio
class TestTrustBoundary:
    async def test_unsigned_request_rejected_before_dispatch(self, route_ctx: dict) -> None:
        client, repo = route_ctx["client"], route_ctx["repo"]
        resp = await _post(
            client, _button_payload(action_id=ACTION_CONFIRM, todo_id="todo-1"), sign=False
        )
        assert resp.status_code == 401
        # Trust boundary: nothing dispatched.
        assert repo.calls == []

    async def test_bad_signature_rejected(self, route_ctx: dict) -> None:
        client, repo = route_ctx["client"], route_ctx["repo"]
        body = "payload=" + json.dumps(_button_payload(action_id=ACTION_CONFIRM, todo_id="todo-1"))
        ts = str(int(time.time()))
        headers = {
            "content-type": "application/x-www-form-urlencoded",
            "x-slack-request-timestamp": ts,
            "x-slack-signature": _sign("WRONG-SECRET", body=body, timestamp=ts),
        }
        resp = await client.post(TODO_INTERACTIVITY_PATH, content=body, headers=headers)
        assert resp.status_code == 401
        assert repo.calls == []

    async def test_disabled_without_signing_secret(self) -> None:
        app = FastAPI()
        register_todo_confirm(app, "")
        routes = {getattr(r, "path", None) for r in app.routes}
        assert TODO_INTERACTIVITY_PATH not in routes


@pytest.mark.asyncio
class TestDispatch:
    async def test_add_button_confirms_owned_todo(self, route_ctx: dict) -> None:
        client, repo = route_ctx["client"], route_ctx["repo"]
        resp = await _post(client, _button_payload(action_id=ACTION_CONFIRM, todo_id="todo-1"))
        assert resp.status_code == 200
        assert repo.calls == [
            {"op": "confirm", "todo_id": "todo-1", "owner": _OWNER_ID, "actor": _OWNER_ID}
        ]

    async def test_dismiss_button(self, route_ctx: dict) -> None:
        client, repo = route_ctx["client"], route_ctx["repo"]
        resp = await _post(client, _button_payload(action_id=ACTION_DISMISS, todo_id="todo-1"))
        assert resp.status_code == 200
        assert repo.calls[0]["op"] == "dismiss"
        assert repo.calls[0]["actor"] == "user"

    async def test_edit_due_button_acks_without_writing(self, route_ctx: dict) -> None:
        # The button only signals intent; the date arrives via the modal.
        client, repo = route_ctx["client"], route_ctx["repo"]
        resp = await _post(client, _button_payload(action_id=ACTION_EDIT_DUE, todo_id="todo-1"))
        assert resp.status_code == 200
        assert repo.calls == []

    async def test_edit_due_modal_sets_due_at(self, route_ctx: dict) -> None:
        client, repo = route_ctx["client"], route_ctx["repo"]
        resp = await _post(client, _modal_payload(todo_id="todo-1", selected_date="2026-06-15"))
        assert resp.status_code == 200
        assert resp.json() == {"response_action": "clear"}
        assert repo.calls[0]["op"] == "edit_due"
        assert repo.calls[0]["due_at"] == datetime(2026, 6, 15, tzinfo=UTC)

    async def test_edit_due_modal_missing_date_returns_error(self, route_ctx: dict) -> None:
        client, repo = route_ctx["client"], route_ctx["repo"]
        resp = await _post(client, _modal_payload(todo_id="todo-1", selected_date=None))
        assert resp.status_code == 200
        assert resp.json()["response_action"] == "errors"
        assert repo.calls == []

    async def test_non_owner_todo_reported_not_found(self, route_ctx: dict) -> None:
        # Owner resolves fine, but the todo id is not one they own → repo
        # returns None → surfaced as 404, never a cross-owner write.
        client, repo = route_ctx["client"], route_ctx["repo"]
        resp = await _post(client, _button_payload(action_id=ACTION_CONFIRM, todo_id="not-mine"))
        assert resp.status_code == 404
        assert repo.calls[0]["todo_id"] == "not-mine"

    async def test_unresolved_slack_user_rejected(self, route_ctx: dict) -> None:
        client, repo = route_ctx["client"], route_ctx["repo"]
        resp = await _post(
            client,
            _button_payload(action_id=ACTION_CONFIRM, todo_id="todo-1", slack_user="U_STRANGER"),
        )
        assert resp.status_code == 403
        assert repo.calls == []

    async def test_foreign_action_id_is_noop_ack(self, route_ctx: dict) -> None:
        client, repo = route_ctx["client"], route_ctx["repo"]
        payload = _button_payload(action_id="some_other_surface", todo_id="todo-1")
        resp = await _post(client, payload)
        assert resp.status_code == 200
        assert repo.calls == []


# ---------------------------------------------------------------------------
# Projection + event + TTL (DSN-gated real Postgres)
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

_pg = pytest.mark.skipif(
    _DSN is None,
    reason="confirm-flow projection/TTL tests require a Postgres DSN (TODO_TEST_DATABASE_URL).",
)

_BOOTSTRAP_SQL = """
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE TABLE IF NOT EXISTS public.todo_test_users (id VARCHAR(36) PRIMARY KEY);
CREATE TABLE IF NOT EXISTS public.todos (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_user_id VARCHAR(36) NOT NULL REFERENCES public.todo_test_users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    notes TEXT,
    status TEXT NOT NULL DEFAULT 'suggested',
    due_at TIMESTAMPTZ,
    due_is_inferred BOOLEAN NOT NULL DEFAULT false,
    defer_until TIMESTAMPTZ,
    confidence NUMERIC(4, 3),
    parent_todo_id UUID REFERENCES public.todos(id) ON DELETE SET NULL,
    project_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    completed_by VARCHAR(36),
    CONSTRAINT ck_todos_status CHECK (
        status IN ('suggested', 'active', 'snoozed', 'done', 'dismissed'))
);
CREATE TABLE IF NOT EXISTS public.todo_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    todo_id UUID NOT NULL REFERENCES public.todos(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL,
    actor TEXT NOT NULL,
    actor_user_id VARCHAR(36),
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_todo_events_kind CHECK (
        kind IN ('captured', 'inferred', 'confirmed', 'edited', 'due_set',
                 'reprioritized', 'snoozed', 'factor_observed', 'attachment_added',
                 'promoted_to_linear', 'action_taken', 'completed', 'dismissed')),
    CONSTRAINT ck_todo_events_actor CHECK (actor IN ('user', 'neura', 'system')),
    CONSTRAINT uq_todo_events_seq UNIQUE (todo_id, seq)
);
CREATE TABLE IF NOT EXISTS public.todo_sources (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    todo_id UUID NOT NULL REFERENCES public.todos(id) ON DELETE CASCADE,
    source_type TEXT NOT NULL,
    source_ref TEXT,
    raw_excerpt TEXT,
    captured_via TEXT,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_todo_sources_source_type CHECK (
        source_type IN ('slack', 'notion', 'linear', 'manual', 'gmail', 'calendar'))
);
CREATE TABLE IF NOT EXISTS public.todo_priority_factors (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    todo_id UUID NOT NULL REFERENCES public.todos(id) ON DELETE CASCADE,
    factor_type TEXT NOT NULL,
    value NUMERIC(12, 6) NOT NULL,
    weight NUMERIC(12, 6) NOT NULL DEFAULT 1,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_todo_priority_factors_factor_type CHECK (
        factor_type IN ('deadline_proximity', 'requester_seniority',
                        'explicit_urgency', 'blocking_others'))
);
"""

_TABLES = (
    "public.todo_priority_factors",
    "public.todo_sources",
    "public.todo_events",
    "public.todos",
    "public.todo_test_users",
)


async def _register_codecs(conn: Any) -> None:
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    await conn.set_type_codec("json", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


class _DatabasePoolAdapter:
    dialect = "postgres"

    def __init__(self, raw_pool: Any) -> None:
        self._raw = raw_pool

    @property
    def pool(self) -> Any:
        return self._raw

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        from neura.db.connection import translate_placeholders

        pg_query = translate_placeholders(query, len(args))
        async with self._raw.acquire() as conn:
            rows = await conn.fetch(pg_query, *args)
            return [dict(r) for r in rows]


_SCHEMA_INSTALLED = False


@pytest_asyncio.fixture()
async def repo() -> AsyncIterator[Any]:
    import asyncpg

    from neura.db.repositories.todo_repo import TodoRepository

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
        yield TodoRepository(_DatabasePoolAdapter(pool))
    finally:
        try:
            async with pool.acquire() as conn:
                await conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
        finally:
            await pool.close()


async def _seed_user(repo: Any) -> str:
    user_id = uuid.uuid4().hex[:32]
    await repo._db.execute("INSERT INTO public.todo_test_users (id) VALUES (%s)", (user_id,))
    return user_id


@_pg
@pytest.mark.asyncio
class TestProjectionAndEvents:
    async def test_confirm_folds_suggested_to_active_with_event(self, repo: Any) -> None:
        owner = await _seed_user(repo)
        created = await repo.create_todo(
            owner_user_id=owner, title="x", event_kind="inferred", actor="neura"
        )
        assert created["status"] == "suggested"
        out = await repo.confirm(created["id"], owner_user_id=owner, actor_user_id=owner)
        assert out is not None and out["status"] == "active"
        events = await repo.list_events(created["id"], owner_user_id=owner)
        assert [e["kind"] for e in events] == ["inferred", "confirmed"]
        assert events[-1]["actor"] == "user"
        assert events[-1]["actor_user_id"] == owner

    async def test_edit_due_sets_due_at_without_confirming(self, repo: Any) -> None:
        owner = await _seed_user(repo)
        created = await repo.create_todo(
            owner_user_id=owner, title="x", event_kind="inferred", actor="neura"
        )
        due = datetime(2026, 6, 15, tzinfo=UTC)
        out = await repo.edit_due(
            created["id"], owner_user_id=owner, actor_user_id=owner, due_at=due
        )
        assert out is not None
        # edited does NOT activate — status stays suggested.
        assert out["status"] == "suggested"
        assert out["due_at"] == due
        assert out["due_is_inferred"] is False
        events = await repo.list_events(created["id"], owner_user_id=owner)
        assert events[-1]["kind"] == "edited"

    async def test_dismiss_sets_status_dismissed_with_event(self, repo: Any) -> None:
        owner = await _seed_user(repo)
        created = await repo.create_todo(
            owner_user_id=owner, title="x", event_kind="inferred", actor="neura"
        )
        out = await repo.dismiss(
            created["id"], owner_user_id=owner, actor="user", actor_user_id=owner
        )
        assert out is not None and out["status"] == "dismissed"
        assert out["completed_by"] == owner
        assert out["completed_at"] is not None
        events = await repo.list_events(created["id"], owner_user_id=owner)
        assert events[-1]["kind"] == "dismissed"
        assert events[-1]["actor"] == "user"

    async def test_confirm_on_non_owner_is_noop(self, repo: Any) -> None:
        owner = await _seed_user(repo)
        stranger = await _seed_user(repo)
        created = await repo.create_todo(
            owner_user_id=owner, title="x", event_kind="inferred", actor="neura"
        )
        out = await repo.confirm(created["id"], owner_user_id=stranger, actor_user_id=stranger)
        assert out is None
        # No event written for the stranger; the owner's row is untouched.
        owner_view = await repo.get(created["id"], owner_user_id=owner)
        assert owner_view["status"] == "suggested"
        events = await repo.list_events(created["id"], owner_user_id=owner)
        assert [e["kind"] for e in events] == ["inferred"]


@_pg
@pytest.mark.asyncio
class TestStaleSweep:
    async def test_seven_day_stale_suggestion_auto_dismissed_by_system(self, repo: Any) -> None:
        owner = await _seed_user(repo)
        fresh = await repo.create_todo(
            owner_user_id=owner, title="fresh", event_kind="inferred", actor="neura"
        )
        stale = await repo.create_todo(
            owner_user_id=owner, title="stale", event_kind="inferred", actor="neura"
        )
        # Backdate the stale row's created_at to 8 days ago.
        await repo._db.execute(
            "UPDATE public.todos SET created_at = %s WHERE id = %s",
            (datetime.now(UTC) - timedelta(days=8), stale["id"]),
        )

        dismissed = await repo.sweep_stale_suggestions(older_than=timedelta(days=7))
        assert dismissed == [str(stale["id"])]

        stale_view = await repo.get(stale["id"], owner_user_id=owner)
        assert stale_view["status"] == "dismissed"
        assert stale_view["completed_by"] is None  # system actor, no user id
        events = await repo.list_events(stale["id"], owner_user_id=owner)
        assert events[-1]["kind"] == "dismissed"
        assert events[-1]["actor"] == "system"
        assert events[-1]["actor_user_id"] is None
        assert events[-1]["payload"].get("reason") == "stale_suggestion_ttl"

        # The fresh suggestion is left alone.
        fresh_view = await repo.get(fresh["id"], owner_user_id=owner)
        assert fresh_view["status"] == "suggested"

    async def test_sweep_skips_already_confirmed_rows(self, repo: Any) -> None:
        owner = await _seed_user(repo)
        confirmed = await repo.create_todo(
            owner_user_id=owner, title="confirmed", event_kind="inferred", actor="neura"
        )
        await repo.confirm(confirmed["id"], owner_user_id=owner, actor_user_id=owner)
        await repo._db.execute(
            "UPDATE public.todos SET created_at = %s WHERE id = %s",
            (datetime.now(UTC) - timedelta(days=30), confirmed["id"]),
        )
        dismissed = await repo.sweep_stale_suggestions(older_than=timedelta(days=7))
        assert dismissed == []
        view = await repo.get(confirmed["id"], owner_user_id=owner)
        assert view["status"] == "active"

    async def test_sweep_is_owner_agnostic_but_per_row_owner_stamped(self, repo: Any) -> None:
        owner_a = await _seed_user(repo)
        owner_b = await _seed_user(repo)
        a = await repo.create_todo(
            owner_user_id=owner_a, title="a", event_kind="inferred", actor="neura"
        )
        b = await repo.create_todo(
            owner_user_id=owner_b, title="b", event_kind="inferred", actor="neura"
        )
        old = datetime.now(UTC) - timedelta(days=10)
        for tid in (a["id"], b["id"]):
            await repo._db.execute(
                "UPDATE public.todos SET created_at = %s WHERE id = %s", (old, tid)
            )
        dismissed = await repo.sweep_stale_suggestions(older_than=timedelta(days=7))
        assert set(dismissed) == {str(a["id"]), str(b["id"])}
        assert (await repo.get(a["id"], owner_user_id=owner_a))["status"] == "dismissed"
        assert (await repo.get(b["id"], owner_user_id=owner_b))["status"] == "dismissed"
