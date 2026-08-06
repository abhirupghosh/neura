"""Unit tests for the agent-orchestrator HTTP API (project 013).

Mocks the orchestrator pool with an in-memory ``FakePool`` that hands
out connections backed by per-table lists. The pool implements only the
narrow surface every repo uses
(``acquire() -> async context manager`` returning an object with
``fetch`` / ``fetchrow`` / ``execute``).

Tests cover:

* The auth gate (no shared bearer => 401).
* Timeline endpoint (progress + question + learning lists).
* Claim-history endpoint (active + released claims, newest-first).

The fake pool lets us assert end-to-end without spinning up Postgres in
CI. Repository SQL is exercised in the existing
``tests/agent_orchestrator/test_repositories.py`` against a real
database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import Settings
from neura.db.models.user import User
from neura.server.api_agent_orchestrator import agent_orchestrator_router
from neura.server.api_auth import api_auth_dependency


def _row_ticket_id(row: dict) -> str | None:
    return row.get("ticket_id") or row.get("linear_issue_id")


# ---------------------------------------------------------------------------
# Settings fixture
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "GITHUB_WEBHOOK_SECRET": "test-secret",
        "API_AUTH_TOKEN": "shared-token",
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


# ---------------------------------------------------------------------------
# Fake asyncpg pool
# ---------------------------------------------------------------------------


@dataclass
class _Tables:
    """Mutable in-memory mirror of the agent_orchestrator schema."""

    claims: list[dict] = field(default_factory=list)
    progress: list[dict] = field(default_factory=list)
    questions: list[dict] = field(default_factory=list)
    repos: list[dict] = field(default_factory=list)
    learnings: list[dict] = field(default_factory=list)


class _FakeConn:
    """Hand-rolled minimal asyncpg connection shim.

    Each repo only invokes the SQL patterns enumerated below; we match
    on stable substrings rather than full string equality so trivial
    formatting changes don't break tests.
    """

    def __init__(self, tables: _Tables) -> None:
        self._t = tables

    async def fetch(self, sql: str, *params: Any) -> list[dict]:
        norm = re.sub(r"\s+", " ", sql).strip()
        # list_all_for_issue (claim history) — single id, ORDER BY claimed_at DESC
        if (
            "FROM agent_orchestrator.ticket_claim" in norm
            and "ticket_id = $1" in norm
            and "ORDER BY claimed_at DESC" in norm
        ):
            issue_id = params[0]
            limit = params[1] if len(params) > 1 else 50
            return sorted(
                [c for c in self._t.claims if _row_ticket_id(c) == issue_id],
                key=lambda c: c["claimed_at"],
                reverse=True,
            )[:limit]
        # list_for_issue progress (timeline)
        if "ticket_progress" in norm and "ORDER BY created_at DESC" in norm:
            issue_id = params[0]
            return sorted(
                [p for p in self._t.progress if _row_ticket_id(p) == issue_id],
                key=lambda p: p["created_at"],
                reverse=True,
            )[: params[1] if len(params) > 1 else 50]
        # list_open_for_issue (questions)
        if "ticket_question" in norm and "ORDER BY created_at ASC" in norm:
            issue_id = params[0]
            return [
                q
                for q in self._t.questions
                if _row_ticket_id(q) == issue_id
                and q.get("answered_at") is None
                and q.get("released_at") is None
            ]
        # list_recent_for_issue (learnings timeline)
        if "ticket_learning" in norm and "ORDER BY created_at DESC" in norm:
            issue_id = params[0]
            return sorted(
                [lr for lr in self._t.learnings if _row_ticket_id(lr) == issue_id],
                key=lambda lr: lr["created_at"],
                reverse=True,
            )[: params[1] if len(params) > 1 else 10]
        return []

    async def fetchrow(self, sql: str, *params: Any) -> dict | None:
        rows = await self.fetch(sql, *params)
        return rows[0] if rows else None

    async def execute(self, sql: str, *params: Any) -> str:
        return "OK"


class _FakePool:
    def __init__(self, tables: _Tables) -> None:
        self._t = tables

    def acquire(self) -> Any:
        pool = self

        class _Ctx:
            async def __aenter__(self) -> _FakeConn:  # noqa: D401
                return _FakeConn(pool._t)

            async def __aexit__(self, *_exc: Any) -> None:  # noqa: D401
                return None

        return _Ctx()


# ---------------------------------------------------------------------------
# Fake repos (user)
# ---------------------------------------------------------------------------


class _FakeUserRepo:
    def __init__(self, users: dict[str, User]) -> None:
        self._users = users

    async def get_by_id(self, user_id: str) -> User | None:
        return self._users.get(user_id)


@dataclass
class _Ctx:
    user_repo: Any = None
    orchestrator_pool: Any = None


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------


def _make_app(
    *,
    inject_user: User | None = None,
    tables: _Tables | None = None,
    skip_auth_override: bool = False,
) -> FastAPI:
    _make_settings()
    app = FastAPI()
    app.include_router(agent_orchestrator_router)

    if not skip_auth_override:
        app.dependency_overrides[api_auth_dependency] = lambda: "shared-token"

    ctx = _Ctx(
        user_repo=_FakeUserRepo(
            {
                "11111111-1111-1111-1111-111111111111": User(
                    id="11111111-1111-1111-1111-111111111111",
                    email="abhirup@abhirupghosh.com",
                    name="abhirup",
                    password_hash="x",
                    api_token=None,
                    role="admin",
                    agent_slot=None,
                    is_active=True,
                    created_at=datetime(2026, 1, 1, tzinfo=UTC),
                    updated_at=datetime(2026, 1, 1, tzinfo=UTC),
                )
            }
        ),
        orchestrator_pool=_FakePool(tables or _Tables()),
    )
    app.state.ctx = ctx

    class _InjectUser(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):  # type: ignore[override]
            if inject_user is not None:
                request.state.user = inject_user
            return await call_next(request)

    app.add_middleware(_InjectUser)
    return app


def _make_user(user_id: str = "11111111-1111-1111-1111-111111111111") -> User:
    return User(
        id=user_id,
        email="abhirup@abhirupghosh.com",
        name="abhirup",
        password_hash="x",
        api_token=None,
        role="admin",
        agent_slot=None,
        is_active=True,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        updated_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


# ---------------------------------------------------------------------------
# Timeline
# ---------------------------------------------------------------------------


def test_timeline_returns_progress_questions_and_learnings() -> None:
    user_uuid = "11111111-1111-1111-1111-111111111111"
    now = datetime(2026, 5, 26, 12, 0, 0, tzinfo=UTC)
    earlier = datetime(2026, 5, 26, 11, 0, 0, tzinfo=UTC)
    tables = _Tables(
        progress=[
            {
                "id": "p1",
                "claim_token": None,
                "ticket_id": "NEU-200",
                "agent_user_id": user_uuid,
                "summary": "Older entry",
                "details": None,
                "evidence_refs": [],
                "created_at": earlier,
                "slack_thread_ts": None,
                "slack_channel": None,
                "linear_comment_id": None,
                "mirrored_to_linear": False,
                "mirrored_to_slack": False,
            },
            {
                "id": "p2",
                "claim_token": None,
                "ticket_id": "NEU-200",
                "agent_user_id": user_uuid,
                "summary": "Newer entry",
                "details": "more",
                "evidence_refs": [],
                "created_at": now,
                "slack_thread_ts": None,
                "slack_channel": None,
                "linear_comment_id": None,
                "mirrored_to_linear": True,
                "mirrored_to_slack": True,
            },
        ],
        questions=[
            {
                "id": "q1",
                "question_id": "11111111-2222-3333-4444-555555555555",
                "claim_token": None,
                "ticket_id": "NEU-200",
                "asker_user_id": user_uuid,
                "prompt": "Is frontend in scope?",
                "options": None,
                "slack_message_ts": "12.34",
                "answered_at": None,
                "answer": None,
                "answered_by_user_id": None,
                "released_at": None,
                "released_reason": None,
                "created_at": now,
            }
        ],
        learnings=[
            {
                "id": "l1",
                "ticket_id": "NEU-200",
                "agent_user_id": user_uuid,
                "kind": "decision",
                "severity": "info",
                "title": "shadcn",
                "body": "Picked shadcn",
                "tags": ["frontend"],
                "created_at": now,
            }
        ],
    )
    app = _make_app(inject_user=_make_user(), tables=tables)
    with TestClient(app) as client:
        r = client.get("/api/tickets/NEU-200/timeline")
    assert r.status_code == 200, r.text
    payload = r.json()
    # Progress sorted DESC — newer first.
    summaries = [p["summary"] for p in payload["progress"]]
    assert summaries == ["Newer entry", "Older entry"]
    assert payload["progress"][0]["mirrored_to_linear"] is True
    assert len(payload["open_questions"]) == 1
    assert payload["open_questions"][0]["prompt"] == "Is frontend in scope?"
    assert len(payload["learnings"]) == 1
    assert payload["learnings"][0]["kind"] == "decision"


def test_timeline_returns_empty_lists_for_cold_ticket() -> None:
    app = _make_app(inject_user=_make_user())
    with TestClient(app) as client:
        r = client.get("/api/tickets/NEU-COLD/timeline")
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["progress"] == []
    assert payload["open_questions"] == []
    assert payload["learnings"] == []


def test_timeline_auth_required() -> None:
    """Without the shared-token override, the api_auth_dependency 401s."""
    app = _make_app(inject_user=None, skip_auth_override=True)
    with TestClient(app) as client:
        r = client.get("/api/tickets/NEU-1/timeline")
    assert r.status_code in (401, 403)


# ---------------------------------------------------------------------------
# Claim-history endpoint (NEURA-618)
# ---------------------------------------------------------------------------


class TestClaimHistoryEndpoint:
    """Coverage for ``GET /api/tickets/{linear_issue_id}/claim-history``.

    The endpoint sources directly from ``agent_orchestrator.ticket_claim``
    — the canonical state of "who holds this ticket". Released rows live
    forever; new claims insert fresh rows because the partial unique
    index ``uq_ticket_claim_active`` only covers ``released_at IS NULL``.
    The table is therefore the natural per-ticket audit log.
    """

    def test_returns_empty_history_for_cold_ticket(self) -> None:
        app = _make_app(inject_user=_make_user())
        with TestClient(app) as client:
            r = client.get("/api/tickets/NEU-COLD/claim-history")
        assert r.status_code == 200, r.text
        payload = r.json()
        assert payload["linear_issue_id"] == "NEU-COLD"
        assert payload["entries"] == []
        # Provenance footer fields are always populated so the UI can
        # render "source: Postgres @ <ts>" unconditionally.
        assert payload["source"] == "agent_orchestrator.ticket_claim"
        assert payload["fetched_at"]  # non-empty isoformat string

    def test_returns_active_and_released_claims_newest_first(self) -> None:
        """Active claim + two released claims surface in newest-first order."""
        user_uuid = "11111111-1111-1111-1111-111111111111"
        first_claim_at = datetime(2026, 5, 25, 12, 0, 0, tzinfo=UTC)
        second_claim_at = datetime(2026, 5, 26, 12, 0, 0, tzinfo=UTC)
        third_claim_at = datetime(2026, 5, 27, 12, 0, 0, tzinfo=UTC)
        tables = _Tables(
            claims=[
                {
                    "id": "c1",
                    "tenant_id": None,
                    "ticket_id": "NEU-300",
                    "claim_token": "ct-1",
                    "claimed_by_user_id": user_uuid,
                    "claimed_at": first_claim_at,
                    "last_heartbeat_at": first_claim_at,
                    "released_at": datetime(2026, 5, 25, 13, 0, 0, tzinfo=UTC),
                    "released_reason": "manual_release",
                    "claim_ttl_seconds": 1800,
                    "metadata": {},
                },
                {
                    "id": "c2",
                    "tenant_id": None,
                    "ticket_id": "NEU-300",
                    "claim_token": "ct-2",
                    "claimed_by_user_id": user_uuid,
                    "claimed_at": second_claim_at,
                    "last_heartbeat_at": second_claim_at,
                    "released_at": datetime(2026, 5, 26, 13, 0, 0, tzinfo=UTC),
                    "released_reason": "heartbeat_timeout",
                    "claim_ttl_seconds": 1800,
                    "metadata": {},
                },
                {
                    "id": "c3",
                    "tenant_id": None,
                    "ticket_id": "NEU-300",
                    "claim_token": "ct-3",
                    "claimed_by_user_id": user_uuid,
                    "claimed_at": third_claim_at,
                    "last_heartbeat_at": third_claim_at,
                    "released_at": None,
                    "released_reason": None,
                    "claim_ttl_seconds": 1800,
                    "metadata": {},
                },
            ]
        )
        app = _make_app(
            inject_user=_make_user(user_uuid),
            tables=tables,
        )
        with TestClient(app) as client:
            r = client.get("/api/tickets/NEU-300/claim-history")
        assert r.status_code == 200, r.text
        payload = r.json()
        # Newest first.
        tokens = [e["claim_token"] for e in payload["entries"]]
        assert tokens == ["ct-3", "ct-2", "ct-1"]
        # Active row carries no released_at.
        assert payload["entries"][0]["released_at"] is None
        assert payload["entries"][0]["released_reason"] is None
        # Released rows preserve their reason.
        assert payload["entries"][1]["released_reason"] == "heartbeat_timeout"
        assert payload["entries"][2]["released_reason"] == "manual_release"
        # Names are resolved best-effort from the user_repo.
        assert payload["entries"][0]["claimed_by_user_name"] == "abhirup"

    def test_ignores_claims_for_other_tickets(self) -> None:
        """A claim row scoped to a different ticket must not leak."""
        user_uuid = "11111111-1111-1111-1111-111111111111"
        now = datetime(2026, 5, 27, 12, 0, 0, tzinfo=UTC)
        tables = _Tables(
            claims=[
                {
                    "id": "c1",
                    "tenant_id": None,
                    "ticket_id": "NEU-400",
                    "claim_token": "ct-1",
                    "claimed_by_user_id": user_uuid,
                    "claimed_at": now,
                    "last_heartbeat_at": now,
                    "released_at": None,
                    "released_reason": None,
                    "claim_ttl_seconds": 1800,
                    "metadata": {},
                },
                {
                    "id": "c2",
                    "tenant_id": None,
                    "ticket_id": "NEU-401",
                    "claim_token": "ct-2",
                    "claimed_by_user_id": user_uuid,
                    "claimed_at": now,
                    "last_heartbeat_at": now,
                    "released_at": None,
                    "released_reason": None,
                    "claim_ttl_seconds": 1800,
                    "metadata": {},
                },
            ]
        )
        app = _make_app(inject_user=_make_user(user_uuid), tables=tables)
        with TestClient(app) as client:
            r = client.get("/api/tickets/NEU-400/claim-history")
        assert r.status_code == 200, r.text
        payload = r.json()
        assert len(payload["entries"]) == 1
        assert payload["entries"][0]["claim_token"] == "ct-1"

    def test_auth_gate(self) -> None:
        app = _make_app(inject_user=None, skip_auth_override=True)
        with TestClient(app) as client:
            r = client.get("/api/tickets/NEU-500/claim-history")
        assert r.status_code in (401, 403)
