"""Unit tests for the agent-orchestrator HTTP API (project 013 PR 5).

Mocks the orchestrator pool with an in-memory ``FakePool`` that hands
out connections backed by per-table lists. The pool implements only the
narrow surface every repo uses
(``acquire() -> async context manager`` returning an object with
``fetch`` / ``fetchrow`` / ``execute``).

Tests cover:

* The 200 OK response shape for both board endpoints.
* The auth gate (no shared bearer => 401).
* Cold-ticket overlay (no orchestrator rows => sensible defaults).
* Active-claim overlay (open question + progress + linked repo).
* Timeline endpoint (progress + question + learning lists).
* Ticket-board 404 path (parent issue absent from Linear cache).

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
        # list_active_for_issues
        if "FROM agent_orchestrator.ticket_claim" in norm and "= ANY" in norm:
            ids = set(params[0])
            return [
                c
                for c in self._t.claims
                if c["linear_issue_id"] in ids and c.get("released_at") is None
            ]
        # latest_for_issues (DISTINCT ON)
        if "DISTINCT ON" in norm and "ticket_progress" in norm:
            ids = set(params[0])
            by_issue: dict[str, dict] = {}
            for p in self._t.progress:
                if p["linear_issue_id"] in ids:
                    existing = by_issue.get(p["linear_issue_id"])
                    if existing is None or p["created_at"] > existing["created_at"]:
                        by_issue[p["linear_issue_id"]] = p
            return list(by_issue.values())
        # count_open_for_issues
        if "ticket_question" in norm and "GROUP BY linear_issue_id" in norm:
            ids = set(params[0])
            counts: dict[str, int] = {}
            for q in self._t.questions:
                if (
                    q["linear_issue_id"] in ids
                    and q.get("answered_at") is None
                    and q.get("released_at") is None
                ):
                    counts[q["linear_issue_id"]] = counts.get(q["linear_issue_id"], 0) + 1
            return [{"linear_issue_id": k, "open_count": v} for k, v in counts.items()]
        # list_for_issues (repos)
        if "ticket_repos" in norm and "ORDER BY added_at ASC" in norm:
            ids = set(params[0])
            return sorted(
                [r for r in self._t.repos if r["linear_issue_id"] in ids],
                key=lambda r: r["added_at"],
            )
        # count_recent_for_issues (learnings)
        if "ticket_learning" in norm and "GROUP BY linear_issue_id" in norm:
            ids = set(params[0])
            counts2: dict[str, int] = {}
            for lr in self._t.learnings:
                if lr["linear_issue_id"] in ids:
                    counts2[lr["linear_issue_id"]] = counts2.get(lr["linear_issue_id"], 0) + 1
            return [{"linear_issue_id": k, "recent_count": v} for k, v in counts2.items()]
        # list_for_issue progress (timeline)
        if "ticket_progress" in norm and "ORDER BY created_at DESC" in norm:
            issue_id = params[0]
            return sorted(
                [p for p in self._t.progress if p["linear_issue_id"] == issue_id],
                key=lambda p: p["created_at"],
                reverse=True,
            )[: params[1] if len(params) > 1 else 50]
        # list_open_for_issue (questions)
        if "ticket_question" in norm and "ORDER BY created_at ASC" in norm:
            issue_id = params[0]
            return [
                q
                for q in self._t.questions
                if q["linear_issue_id"] == issue_id
                and q.get("answered_at") is None
                and q.get("released_at") is None
            ]
        # list_recent_for_issue (learnings timeline)
        if "ticket_learning" in norm and "ORDER BY created_at DESC" in norm:
            issue_id = params[0]
            return sorted(
                [lr for lr in self._t.learnings if lr["linear_issue_id"] == issue_id],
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
# Fake repos (project, linear-issue, project-member, user)
# ---------------------------------------------------------------------------


class _FakeProjectRepo:
    def __init__(self, projects: dict[str, dict]) -> None:
        self._p = projects

    async def get(self, project_id: str) -> dict | None:
        return self._p.get(project_id)


class _FakeLinearIssueRepo:
    TABLE = "linear_issues"

    def __init__(self, issues: list[dict]) -> None:
        self._issues = issues

    async def get(self, issue_id: str) -> dict | None:
        for i in self._issues:
            if i["id"] == issue_id:
                return i
        return None

    async def list_by_project(self, linear_project_id: str) -> list[dict]:
        return [i for i in self._issues if i.get("project_id") == linear_project_id]

    async def list_by_team(self, team_id: str) -> list[dict]:
        return [i for i in self._issues if i.get("team_id") == team_id]

    async def _execute(self, sql: str, params: tuple) -> list[dict]:
        # Used by /tickets/{id}/board to find sub-issues
        if "parent_id" in sql:
            parent_id = params[0]
            return [i for i in self._issues if i.get("parent_id") == parent_id]
        return []


class _FakeMemberRepo:
    def __init__(self, role: str = "owner") -> None:
        self._role = role

    async def get_role(self, project_id: str, user_id: str) -> str:
        return self._role


class _FakeUserRepo:
    def __init__(self, users: dict[str, User]) -> None:
        self._users = users

    async def get_by_id(self, user_id: str) -> User | None:
        return self._users.get(user_id)


@dataclass
class _Ctx:
    project_repo: Any = None
    linear_issue_repo: Any = None
    project_member_repo: Any = None
    user_repo: Any = None
    orchestrator_pool: Any = None


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------


def _make_app(
    *,
    inject_user: User | None = None,
    projects: dict[str, dict] | None = None,
    issues: list[dict] | None = None,
    tables: _Tables | None = None,
    role: str = "owner",
    skip_auth_override: bool = False,
) -> FastAPI:
    _make_settings()
    app = FastAPI()
    app.include_router(agent_orchestrator_router)

    if not skip_auth_override:
        app.dependency_overrides[api_auth_dependency] = lambda: "shared-token"

    ctx = _Ctx(
        project_repo=_FakeProjectRepo(projects or {}),
        linear_issue_repo=_FakeLinearIssueRepo(issues or []),
        project_member_repo=_FakeMemberRepo(role),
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
# Tests
# ---------------------------------------------------------------------------


def test_project_board_returns_empty_overlay_for_cold_ticket() -> None:
    """Issue with no orchestrator rows surfaces sensible defaults."""
    app = _make_app(
        inject_user=_make_user(),
        projects={
            "proj-1": {
                "project_id": "proj-1",
                "project_slug": "neura",
                "linear_project_id": "lp-1",
                "linear_team_id": "team-1",
            }
        },
        issues=[
            {
                "id": "NEU-99",
                "identifier": "NEU-99",
                "title": "Cold ticket",
                "state_id": "s-backlog",
                "state_name": "Backlog",
                "state_type": "backlog",
                "project_id": "lp-1",
                "team_id": "team-1",
                "sort_order": 1,
            }
        ],
    )
    with TestClient(app) as client:
        r = client.get("/api/projects/proj-1/board")
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["project_id"] == "proj-1"
    assert len(payload["issues"]) == 1
    row = payload["issues"][0]
    assert row["issue"]["id"] == "NEU-99"
    assert row["overlay"]["claim"]["status"] == "open"
    assert row["overlay"]["latest_progress"] is None
    assert row["overlay"]["open_questions_count"] == 0
    assert row["overlay"]["linked_repos"] == []
    assert row["overlay"]["recent_learnings_count"] == 0


def test_project_board_hydrates_full_overlay() -> None:
    """Active claim + progress + open question + repo link reflect on card."""
    now = datetime(2026, 5, 26, 12, 0, 0, tzinfo=UTC)
    user_uuid = "11111111-1111-1111-1111-111111111111"
    tables = _Tables(
        claims=[
            {
                "id": "c1",
                "tenant_id": None,
                "linear_issue_id": "NEU-100",
                "claim_token": "ct-1",
                "claimed_by_user_id": user_uuid,
                "claimed_at": now,
                "last_heartbeat_at": now,
                "released_at": None,
                "released_reason": None,
                "claim_ttl_seconds": 1800,
                "metadata": {},
            }
        ],
        progress=[
            {
                "id": "p1",
                "claim_token": "ct-1",
                "linear_issue_id": "NEU-100",
                "agent_user_id": user_uuid,
                "summary": "Drafted the schema",
                "details": None,
                "evidence_refs": [],
                "created_at": now,
                "slack_thread_ts": "1234.5678",
                "slack_channel": "C-foo",
                "linear_comment_id": "lc-1",
                "mirrored_to_linear": True,
                "mirrored_to_slack": True,
            }
        ],
        questions=[
            {
                "id": "q1",
                "question_id": "11111111-2222-3333-4444-555555555555",
                "claim_token": "ct-1",
                "linear_issue_id": "NEU-100",
                "asker_user_id": user_uuid,
                "prompt": "Use shadcn?",
                "options": None,
                "slack_message_ts": None,
                "answered_at": None,
                "answer": None,
                "answered_by_user_id": None,
                "released_at": None,
                "released_reason": None,
                "created_at": now,
            }
        ],
        repos=[
            {
                "id": "r1",
                "linear_issue_id": "NEU-100",
                "repo_full_name": "abhirupghosh/neura",
                "added_at": now,
                "added_by_user_id": user_uuid,
            }
        ],
        learnings=[
            {
                "id": "l1",
                "linear_issue_id": "NEU-100",
                "agent_user_id": user_uuid,
                "kind": "decision",
                "severity": "info",
                "title": "shadcn",
                "body": "Picked shadcn over radix raw",
                "tags": ["frontend"],
                "created_at": now,
            }
        ],
    )
    app = _make_app(
        inject_user=_make_user(user_uuid),
        projects={
            "proj-1": {
                "project_id": "proj-1",
                "project_slug": "neura",
                "linear_project_id": "lp-1",
                "linear_team_id": "team-1",
            }
        },
        issues=[
            {
                "id": "NEU-100",
                "identifier": "NEU-100",
                "title": "Hot ticket",
                "state_id": "s-progress",
                "state_name": "In Progress",
                "state_type": "started",
                "project_id": "lp-1",
                "team_id": "team-1",
                "sort_order": 1,
            }
        ],
        tables=tables,
    )
    with TestClient(app) as client:
        r = client.get("/api/projects/proj-1/board")
    assert r.status_code == 200, r.text
    overlay = r.json()["issues"][0]["overlay"]
    assert overlay["claim"]["status"] == "claimed"
    assert overlay["claim"]["claim_token"] == "ct-1"
    assert overlay["claim"]["claimed_by_user_name"] == "abhirup"
    assert overlay["latest_progress"]["summary"] == "Drafted the schema"
    assert overlay["latest_progress"]["mirrored_to_linear"] is True
    assert overlay["latest_progress"]["mirrored_to_slack"] is True
    assert overlay["open_questions_count"] == 1
    assert overlay["linked_repos"] == ["abhirupghosh/neura"]
    assert overlay["recent_learnings_count"] == 1


def test_project_board_404_when_project_missing() -> None:
    app = _make_app(inject_user=_make_user(), projects={})
    with TestClient(app) as client:
        r = client.get("/api/projects/does-not-exist/board")
    assert r.status_code == 404


def test_project_board_auth_required() -> None:
    """Without the shared-token override, the api_auth_dependency 401s."""
    app = _make_app(
        inject_user=None,
        projects={"proj-1": {"project_id": "proj-1", "linear_project_id": ""}},
        skip_auth_override=True,
    )
    with TestClient(app) as client:
        r = client.get("/api/projects/proj-1/board")
    # api_auth_dependency returns 401 when no Bearer token + no session cookie
    assert r.status_code in (401, 403)


def test_ticket_board_returns_parent_and_sub_issues() -> None:
    issues = [
        {
            "id": "NEU-1",
            "identifier": "NEU-1",
            "title": "Epic",
            "state_id": "s-progress",
            "state_name": "In Progress",
            "state_type": "started",
            "project_id": "lp-1",
            "team_id": "team-1",
            "sort_order": 1,
        },
        {
            "id": "NEU-6",
            "identifier": "NEU-6",
            "title": "Phase 5",
            "state_id": "s-todo",
            "state_name": "Todo",
            "state_type": "unstarted",
            "project_id": "lp-1",
            "team_id": "team-1",
            "parent_id": "NEU-1",
            "sort_order": 2,
        },
    ]
    app = _make_app(inject_user=_make_user(), issues=issues)
    with TestClient(app) as client:
        r = client.get("/api/tickets/NEU-1/board")
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["parent"]["issue"]["id"] == "NEU-1"
    sub_ids = {s["issue"]["id"] for s in payload["sub_issues"]}
    assert sub_ids == {"NEU-6"}
    # cold ticket overlay
    assert payload["parent"]["overlay"]["claim"]["status"] == "open"


def test_ticket_board_returns_synthetic_parent_when_cache_missing() -> None:
    """Cache miss → 200 with synthetic parent so overlay still renders.

    Orchestrator data lives in ``agent_orchestrator.*`` keyed on
    ``linear_issue_id`` and is independent of the ``linear_issues``
    webhook cache. Returning 404 here would hide claim/progress/learnings
    the agent already wrote.
    """
    app = _make_app(inject_user=_make_user(), issues=[])
    with TestClient(app) as client:
        r = client.get("/api/tickets/NEU-X/board")
    assert r.status_code == 200
    payload = r.json()
    assert payload["parent"]["issue"]["id"] == "NEU-X"
    assert payload["parent"]["issue"]["identifier"] == "NEU-X"
    assert payload["parent"]["issue"]["title"] == ""
    assert payload["sub_issues"] == []
    # Cold overlay still rendered.
    assert payload["parent"]["overlay"]["claim"]["status"] == "open"


def test_timeline_returns_progress_questions_and_learnings() -> None:
    user_uuid = "11111111-1111-1111-1111-111111111111"
    now = datetime(2026, 5, 26, 12, 0, 0, tzinfo=UTC)
    earlier = datetime(2026, 5, 26, 11, 0, 0, tzinfo=UTC)
    tables = _Tables(
        progress=[
            {
                "id": "p1",
                "claim_token": None,
                "linear_issue_id": "NEU-200",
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
                "linear_issue_id": "NEU-200",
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
                "linear_issue_id": "NEU-200",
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
                "linear_issue_id": "NEU-200",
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


def test_project_board_uses_team_fallback_when_linear_project_missing() -> None:
    """Projects without a linear_project_id still surface issues via team_id."""
    app = _make_app(
        inject_user=_make_user(),
        projects={
            "proj-1": {
                "project_id": "proj-1",
                "project_slug": "neura",
                "linear_project_id": "",
                "linear_team_id": "team-1",
            }
        },
        issues=[
            {
                "id": "TEAM-1",
                "identifier": "TEAM-1",
                "title": "Team-scoped issue",
                "state_id": "s",
                "state_name": "Todo",
                "state_type": "unstarted",
                "project_id": "",
                "team_id": "team-1",
                "sort_order": 1,
            }
        ],
    )
    with TestClient(app) as client:
        r = client.get("/api/projects/proj-1/board")
    assert r.status_code == 200, r.text
    assert len(r.json()["issues"]) == 1
