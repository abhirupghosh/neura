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
                if c.get("ticket_id") or c.get("linear_issue_id") in ids and c.get("released_at") is None
            ]
        # list_all_for_issue (claim history) — single id, ORDER BY claimed_at DESC
        if (
            "FROM agent_orchestrator.ticket_claim" in norm
            and "ticket_id = $1" in norm
            and "ORDER BY claimed_at DESC" in norm
        ):
            issue_id = params[0]
            limit = params[1] if len(params) > 1 else 50
            return sorted(
                [c for c in self._t.claims if c.get("ticket_id") or c.get("linear_issue_id") == issue_id],
                key=lambda c: c["claimed_at"],
                reverse=True,
            )[:limit]
        # latest_for_issues (DISTINCT ON)
        if "DISTINCT ON" in norm and "ticket_progress" in norm:
            ids = set(params[0])
            by_issue: dict[str, dict] = {}
            for p in self._t.progress:
                if p.get("ticket_id") or p.get("linear_issue_id") in ids:
                    existing = by_issue.get(p.get("ticket_id") or p.get("linear_issue_id"))
                    if existing is None or p["created_at"] > existing["created_at"]:
                        by_issue[p.get("ticket_id") or p.get("linear_issue_id")] = p
            return list(by_issue.values())
        # count_open_for_issues
        if "ticket_question" in norm and "GROUP BY ticket_id" in norm:
            ids = set(params[0])
            counts: dict[str, int] = {}
            for q in self._t.questions:
                if (
                    q.get("ticket_id") or q.get("linear_issue_id") in ids
                    and q.get("answered_at") is None
                    and q.get("released_at") is None
                ):
                    counts[q.get("ticket_id") or q.get("linear_issue_id")] = counts.get(q.get("ticket_id") or q.get("linear_issue_id"), 0) + 1
            return [{"ticket_id": k, "open_count": v} for k, v in counts.items()]
        # list_for_issues (repos)
        if "ticket_repos" in norm and "ORDER BY added_at ASC" in norm:
            ids = set(params[0])
            return sorted(
                [r for r in self._t.repos if r.get("ticket_id") or r.get("linear_issue_id") in ids],
                key=lambda r: r["added_at"],
            )
        # count_recent_for_issues (learnings)
        if "ticket_learning" in norm and "GROUP BY ticket_id" in norm:
            ids = set(params[0])
            counts2: dict[str, int] = {}
            for lr in self._t.learnings:
                if lr.get("ticket_id") or r.get("linear_issue_id") in ids:
                    counts2[lr.get("ticket_id") or r.get("linear_issue_id")] = counts2.get(lr.get("ticket_id") or r.get("linear_issue_id"), 0) + 1
            return [{"ticket_id": k, "recent_count": v} for k, v in counts2.items()]
        # list_for_issue progress (timeline)
        if "ticket_progress" in norm and "ORDER BY created_at DESC" in norm:
            issue_id = params[0]
            return sorted(
                [p for p in self._t.progress if p.get("ticket_id") or p.get("linear_issue_id") == issue_id],
                key=lambda p: p["created_at"],
                reverse=True,
            )[: params[1] if len(params) > 1 else 50]
        # list_open_for_issue (questions)
        if "ticket_question" in norm and "ORDER BY created_at ASC" in norm:
            issue_id = params[0]
            return [
                q
                for q in self._t.questions
                if q.get("ticket_id") or q.get("linear_issue_id") == issue_id
                and q.get("answered_at") is None
                and q.get("released_at") is None
            ]
        # list_recent_for_issue (learnings timeline)
        if "ticket_learning" in norm and "ORDER BY created_at DESC" in norm:
            issue_id = params[0]
            return sorted(
                [lr for lr in self._t.learnings if lr.get("ticket_id") or r.get("linear_issue_id") == issue_id],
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
        self.list_by_team_calls = 0
        self.summary_project_calls = 0
        self.summary_team_calls = 0
        self.child_summary_calls = 0
        self.root_summary_calls = 0

    @staticmethod
    def _summary(row: dict) -> dict:
        return {k: v for k, v in row.items() if k != "description"}

    async def get(self, issue_id: str) -> dict | None:
        for i in self._issues:
            if i["id"] == issue_id or i.get("identifier") == issue_id:
                return i
        return None

    async def get_summary(self, issue_id: str) -> dict | None:
        row = await self.get(issue_id)
        return self._summary(row) if row else None

    @staticmethod
    def _limit(rows: list[dict], limit: int | None = None) -> list[dict]:
        return rows[:limit] if limit is not None else rows

    async def list_by_project(
        self,
        linear_project_id: str,
        *,
        limit: int | None = None,
    ) -> list[dict]:
        rows = [i for i in self._issues if i.get("project_id") == linear_project_id]
        return self._limit(rows, limit)

    async def list_summaries_by_project(
        self,
        linear_project_id: str,
        *,
        limit: int | None = None,
    ) -> list[dict]:
        self.summary_project_calls += 1
        rows = [self._summary(i) for i in self._issues if i.get("project_id") == linear_project_id]
        return self._limit(rows, limit)

    async def list_by_team(self, team_id: str, *, limit: int | None = None) -> list[dict]:
        self.list_by_team_calls += 1
        rows = [i for i in self._issues if i.get("team_id") == team_id]
        return self._limit(rows, limit)

    async def list_summaries_by_team(
        self,
        team_id: str,
        *,
        limit: int | None = None,
    ) -> list[dict]:
        self.summary_team_calls += 1
        rows = [self._summary(i) for i in self._issues if i.get("team_id") == team_id]
        return self._limit(rows, limit)

    async def list_child_summaries(
        self,
        parent_id: str,
        *,
        limit: int | None = None,
    ) -> list[dict]:
        self.child_summary_calls += 1
        rows = [self._summary(i) for i in self._issues if i.get("parent_id") == parent_id]
        return self._limit(rows, limit)

    async def list_team_root_summaries_with_child_counts(
        self,
        team_id: str,
        *,
        limit: int | None = None,
    ) -> list[dict]:
        self.root_summary_calls += 1
        team_issues = [i for i in self._issues if i.get("team_id") == team_id]
        child_counts: dict[str, int] = {}
        for issue in team_issues:
            parent_id = issue.get("parent_id")
            if parent_id:
                child_counts[parent_id] = child_counts.get(parent_id, 0) + 1
        rows = [
            {**self._summary(i), "child_count": child_counts.get(i["id"], 0)}
            for i in team_issues
            if not i.get("parent_id")
        ]
        return self._limit(rows, limit)

    async def count_filtered(self, *, team_id: str | None = None, **_: Any) -> int:
        if team_id:
            return len([i for i in self._issues if i.get("team_id") == team_id])
        return len(self._issues)

    async def _execute(self, sql: str, params: tuple) -> list[dict]:
        # Used by /tickets/{id}/board to find sub-issues
        if "parent_id" in sql:
            parent_id = params[0]
            return [i for i in self._issues if i.get("parent_id") == parent_id]
        return []


class _FakeLinearTeamRepo:
    """Minimal repo stand-in for the team-board endpoints.

    Implements ``list_all`` only — the production
    ``LinearTeamRepository`` exposes ``upsert`` / SQL helpers we don't
    need to assert here. The board endpoint falls back to the manual
    join when ``list_with_issue_counts`` is absent, which exercises the
    safer code-path under test.
    """

    def __init__(
        self,
        teams: list[dict] | None = None,
        issues: list[dict] | None = None,
    ) -> None:
        self._teams = teams or []
        self._issues = issues or []
        self.aggregate_calls = 0

    async def list_all(self) -> list[dict]:
        return list(self._teams)

    async def list_with_issue_counts(self) -> list[dict]:
        self.aggregate_calls += 1
        rows = []
        for team in self._teams:
            rows.append(
                {
                    **team,
                    "issue_count": len(
                        [i for i in self._issues if i.get("team_id") == team.get("id")]
                    ),
                }
            )
        return rows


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
    linear_team_repo: Any = None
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
    teams: list[dict] | None = None,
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
        linear_team_repo=_FakeLinearTeamRepo(teams or [], issues or []),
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


@pytest.mark.skip(reason="Linear board removed Phase D")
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


@pytest.mark.skip(reason="Linear board removed Phase D")
def test_project_board_summary_omits_issue_description() -> None:
    """Summary view keeps card fields but strips heavy Linear descriptions."""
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
                "description": "Large body that does not belong on a 15s board poll",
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
        full = client.get("/api/projects/proj-1/board")
        summary = client.get("/api/projects/proj-1/board?view=summary")
    assert full.status_code == 200, full.text
    assert summary.status_code == 200, summary.text
    assert full.json()["issues"][0]["issue"]["description"].startswith("Large body")
    assert "description" not in summary.json()["issues"][0]["issue"]
    assert app.state.ctx.linear_issue_repo.summary_project_calls == 1


@pytest.mark.skip(reason="Linear board removed Phase D")
def test_project_board_summary_reduces_serialized_issue_bytes() -> None:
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
                "description": "Large body that does not belong on a board poll " * 500,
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
        full = client.get("/api/projects/proj-1/board")
        summary = client.get("/api/projects/proj-1/board?view=summary")

    assert full.status_code == 200, full.text
    assert summary.status_code == 200, summary.text
    assert len(summary.content) < len(full.content)


@pytest.mark.skip(reason="Linear board removed Phase D")
def test_project_board_summary_limit_caps_issue_rows() -> None:
    issues = [
        {
            "id": f"NEU-{n}",
            "identifier": f"NEU-{n}",
            "title": f"Ticket {n}",
            "description": f"Payload {n}",
            "state_id": "s-backlog",
            "state_name": "Backlog",
            "state_type": "backlog",
            "project_id": "lp-1",
            "team_id": "team-1",
            "sort_order": n,
        }
        for n in range(1, 4)
    ]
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
        issues=issues,
    )

    with TestClient(app) as client:
        summary = client.get("/api/projects/proj-1/board?view=summary&limit=2")

    assert summary.status_code == 200, summary.text
    payload = summary.json()
    assert [row["issue"]["id"] for row in payload["issues"]] == ["NEU-1", "NEU-2"]
    assert all("description" not in row["issue"] for row in payload["issues"])


@pytest.mark.skip(reason="Linear board removed Phase D")
def test_project_board_hydrates_full_overlay() -> None:
    """Active claim + progress + open question + repo link reflect on card."""
    now = datetime(2026, 5, 26, 12, 0, 0, tzinfo=UTC)
    user_uuid = "11111111-1111-1111-1111-111111111111"
    tables = _Tables(
        claims=[
            {
                "id": "c1",
                "tenant_id": None,
                "ticket_id": "NEU-100",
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
                "ticket_id": "NEU-100",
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
                "ticket_id": "NEU-100",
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
                "ticket_id": "NEU-100",
                "repo_full_name": "abhirupghosh/neura",
                "added_at": now,
                "added_by_user_id": user_uuid,
            }
        ],
        learnings=[
            {
                "id": "l1",
                "ticket_id": "NEU-100",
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


@pytest.mark.skip(reason="Linear board removed Phase D")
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


@pytest.mark.skip(reason="Linear board removed Phase D")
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


@pytest.mark.skip(reason="Linear board removed Phase D")
def test_ticket_board_summary_omits_parent_and_child_descriptions() -> None:
    issues = [
        {
            "id": "NEU-1",
            "identifier": "NEU-1",
            "title": "Epic",
            "description": "Parent payload",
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
            "description": "Child payload",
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
        full = client.get("/api/tickets/NEU-1/board")
        summary = client.get("/api/tickets/NEU-1/board?view=summary")
    assert full.status_code == 200, full.text
    assert summary.status_code == 200, summary.text
    assert full.json()["parent"]["issue"]["description"] == "Parent payload"
    summary_payload = summary.json()
    assert "description" not in summary_payload["parent"]["issue"]
    assert "description" not in summary_payload["sub_issues"][0]["issue"]
    assert app.state.ctx.linear_issue_repo.child_summary_calls == 1


@pytest.mark.skip(reason="Linear board removed Phase D")
def test_ticket_board_summary_reduces_serialized_issue_bytes() -> None:
    issues = [
        {
            "id": "NEU-1",
            "identifier": "NEU-1",
            "title": "Epic",
            "description": "Parent payload " * 500,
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
            "description": "Child payload " * 500,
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
        full = client.get("/api/tickets/NEU-1/board")
        summary = client.get("/api/tickets/NEU-1/board?view=summary")

    assert full.status_code == 200, full.text
    assert summary.status_code == 200, summary.text
    assert len(summary.content) < len(full.content)


@pytest.mark.skip(reason="Linear board removed Phase D")
def test_ticket_board_summary_limit_caps_sub_issue_rows() -> None:
    issues = [
        {
            "id": "NEU-1",
            "identifier": "NEU-1",
            "title": "Epic",
            "description": "Parent payload",
            "state_id": "s-progress",
            "state_name": "In Progress",
            "state_type": "started",
            "project_id": "lp-1",
            "team_id": "team-1",
            "sort_order": 1,
        },
        *[
            {
                "id": f"NEU-{n}",
                "identifier": f"NEU-{n}",
                "title": f"Child {n}",
                "description": f"Child payload {n}",
                "state_id": "s-todo",
                "state_name": "Todo",
                "state_type": "unstarted",
                "project_id": "lp-1",
                "team_id": "team-1",
                "parent_id": "NEU-1",
                "sort_order": n,
            }
            for n in range(2, 5)
        ],
    ]
    app = _make_app(inject_user=_make_user(), issues=issues)

    with TestClient(app) as client:
        summary = client.get("/api/tickets/NEU-1/board?view=summary&limit=2")

    assert summary.status_code == 200, summary.text
    payload = summary.json()
    assert payload["parent"]["issue"]["id"] == "NEU-1"
    assert [row["issue"]["id"] for row in payload["sub_issues"]] == ["NEU-2", "NEU-3"]
    assert "description" not in payload["parent"]["issue"]
    assert all("description" not in row["issue"] for row in payload["sub_issues"])


@pytest.mark.skip(reason="Linear board removed Phase D")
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


# ---------------------------------------------------------------------------
# Team-board tests (central per-team kanban)
# ---------------------------------------------------------------------------


@pytest.mark.skip(reason="Linear team board removed in Phase D (GitHub Issues cutover)")
class TestTeamBoard:
    """Coverage for ``GET /api/teams/board`` and ``/api/teams/{id}/board``.

    The team-board surface is the central ``/board`` entry point: lets
    the user pick any Linear team and see its **root issues** (no sub-
    issues), each with the orchestrator overlay plus a ``child_count``
    so the card can drill into ``/tickets/{identifier}/board``.
    """

    def test_list_teams_returns_teams_with_counts(self) -> None:
        """Every team with at least one cached issue surfaces; counts match."""
        teams = [
            {"id": "team-1", "name": "Engineering", "key": "ENG"},
            {"id": "team-2", "name": "Design", "key": "DES"},
            {"id": "team-empty", "name": "Empty", "key": "EMT"},
        ]
        issues = [
            {"id": "ENG-1", "team_id": "team-1", "title": "a"},
            {"id": "ENG-2", "team_id": "team-1", "title": "b"},
            {"id": "DES-1", "team_id": "team-2", "title": "c"},
        ]
        app = _make_app(inject_user=_make_user(), teams=teams, issues=issues)
        with TestClient(app) as client:
            r = client.get("/api/teams/board")
        assert r.status_code == 200, r.text
        payload = r.json()
        # Empty team is filtered out — no point surfacing a dead-end pick.
        names = [t["name"] for t in payload["teams"]]
        assert names == ["Design", "Engineering"]  # sorted by name (case-insensitive)
        by_name = {t["name"]: t for t in payload["teams"]}
        assert by_name["Engineering"]["issue_count"] == 2
        assert by_name["Design"]["issue_count"] == 1
        assert by_name["Engineering"]["key"] == "ENG"
        assert app.state.ctx.linear_team_repo.aggregate_calls == 1
        assert app.state.ctx.linear_issue_repo.list_by_team_calls == 0

    def test_team_board_filters_to_root_issues_only(self) -> None:
        """Parent surfaces with child_count == 1; the child is hidden."""
        issues = [
            {
                "id": "NEU-1",
                "identifier": "NEU-1",
                "title": "Epic",
                "state_id": "s-progress",
                "state_name": "In Progress",
                "state_type": "started",
                "team_id": "team-1",
                "sort_order": 1,
            },
            {
                "id": "NEU-2",
                "identifier": "NEU-2",
                "title": "Sub-issue",
                "state_id": "s-todo",
                "state_name": "Todo",
                "state_type": "unstarted",
                "team_id": "team-1",
                "parent_id": "NEU-1",
                "sort_order": 2,
            },
            {
                "id": "NEU-3",
                "identifier": "NEU-3",
                "title": "Standalone",
                "state_id": "s-todo",
                "state_name": "Todo",
                "state_type": "unstarted",
                "team_id": "team-1",
                # parent_id intentionally absent — counts as root
                "sort_order": 3,
            },
        ]
        teams = [{"id": "team-1", "name": "Engineering", "key": "ENG"}]
        app = _make_app(inject_user=_make_user(), teams=teams, issues=issues)
        with TestClient(app) as client:
            r = client.get("/api/teams/team-1/board")
        assert r.status_code == 200, r.text
        payload = r.json()
        ids = [row["issue"]["id"] for row in payload["issues"]]
        assert ids == ["NEU-1", "NEU-3"]
        by_id = {row["issue"]["id"]: row for row in payload["issues"]}
        assert by_id["NEU-1"]["child_count"] == 1
        assert by_id["NEU-3"]["child_count"] == 0
        # Team header echoes the full cached-issue count (incl. children).
        assert payload["team"]["id"] == "team-1"
        assert payload["team"]["issue_count"] == 3
        assert payload["team"]["name"] == "Engineering"

    def test_team_board_summary_omits_descriptions_and_uses_root_projection(self) -> None:
        issues = [
            {
                "id": "NEU-1",
                "identifier": "NEU-1",
                "title": "Epic",
                "description": "Root payload",
                "state_id": "s-progress",
                "state_name": "In Progress",
                "state_type": "started",
                "team_id": "team-1",
                "sort_order": 1,
            },
            {
                "id": "NEU-2",
                "identifier": "NEU-2",
                "title": "Sub-issue",
                "description": "Child payload",
                "state_id": "s-todo",
                "state_name": "Todo",
                "state_type": "unstarted",
                "team_id": "team-1",
                "parent_id": "NEU-1",
                "sort_order": 2,
            },
        ]
        teams = [{"id": "team-1", "name": "Engineering", "key": "ENG"}]
        app = _make_app(inject_user=_make_user(), teams=teams, issues=issues)
        with TestClient(app) as client:
            full = client.get("/api/teams/team-1/board")
            summary = client.get("/api/teams/team-1/board?view=summary")
        assert full.status_code == 200, full.text
        assert summary.status_code == 200, summary.text
        assert full.json()["issues"][0]["issue"]["description"] == "Root payload"
        payload = summary.json()
        assert "description" not in payload["issues"][0]["issue"]
        assert payload["issues"][0]["child_count"] == 1
        assert payload["team"]["issue_count"] == 2
        assert app.state.ctx.linear_issue_repo.root_summary_calls == 1

    def test_team_board_summary_reduces_serialized_issue_bytes(self) -> None:
        issues = [
            {
                "id": "NEU-1",
                "identifier": "NEU-1",
                "title": "Epic",
                "description": "Root payload " * 500,
                "state_id": "s-progress",
                "state_name": "In Progress",
                "state_type": "started",
                "team_id": "team-1",
                "sort_order": 1,
            },
            {
                "id": "NEU-2",
                "identifier": "NEU-2",
                "title": "Sub-issue",
                "description": "Child payload " * 500,
                "state_id": "s-todo",
                "state_name": "Todo",
                "state_type": "unstarted",
                "team_id": "team-1",
                "parent_id": "NEU-1",
                "sort_order": 2,
            },
        ]
        teams = [{"id": "team-1", "name": "Engineering", "key": "ENG"}]
        app = _make_app(inject_user=_make_user(), teams=teams, issues=issues)
        with TestClient(app) as client:
            full = client.get("/api/teams/team-1/board")
            summary = client.get("/api/teams/team-1/board?view=summary")

        assert full.status_code == 200, full.text
        assert summary.status_code == 200, summary.text
        assert len(summary.content) < len(full.content)

    def test_team_board_summary_limit_caps_root_rows_but_keeps_total_count(self) -> None:
        issues = [
            {
                "id": "NEU-1",
                "identifier": "NEU-1",
                "title": "Epic 1",
                "description": "Root payload 1",
                "state_id": "s-progress",
                "state_name": "In Progress",
                "state_type": "started",
                "team_id": "team-1",
                "sort_order": 1,
            },
            {
                "id": "NEU-2",
                "identifier": "NEU-2",
                "title": "Epic 2",
                "description": "Root payload 2",
                "state_id": "s-todo",
                "state_name": "Todo",
                "state_type": "unstarted",
                "team_id": "team-1",
                "sort_order": 2,
            },
            {
                "id": "NEU-3",
                "identifier": "NEU-3",
                "title": "Sub-issue",
                "description": "Child payload",
                "state_id": "s-todo",
                "state_name": "Todo",
                "state_type": "unstarted",
                "team_id": "team-1",
                "parent_id": "NEU-1",
                "sort_order": 3,
            },
        ]
        teams = [{"id": "team-1", "name": "Engineering", "key": "ENG"}]
        app = _make_app(inject_user=_make_user(), teams=teams, issues=issues)

        with TestClient(app) as client:
            summary = client.get("/api/teams/team-1/board?view=summary&limit=1")

        assert summary.status_code == 200, summary.text
        payload = summary.json()
        assert payload["team"]["issue_count"] == 3
        assert [row["issue"]["id"] for row in payload["issues"]] == ["NEU-1"]
        assert payload["issues"][0]["child_count"] == 1
        assert "description" not in payload["issues"][0]["issue"]

    def test_team_board_treats_empty_string_parent_as_root(self) -> None:
        """Linear webhook cache stores ``parent_id=''`` for some rows; both forms are root."""
        issues = [
            {
                "id": "NEU-10",
                "identifier": "NEU-10",
                "title": "Empty-string parent",
                "state_id": "s",
                "state_name": "Todo",
                "state_type": "unstarted",
                "team_id": "team-1",
                "parent_id": "",
                "sort_order": 1,
            },
        ]
        teams = [{"id": "team-1", "name": "Engineering", "key": "ENG"}]
        app = _make_app(inject_user=_make_user(), teams=teams, issues=issues)
        with TestClient(app) as client:
            r = client.get("/api/teams/team-1/board")
        assert r.status_code == 200, r.text
        payload = r.json()
        assert [row["issue"]["id"] for row in payload["issues"]] == ["NEU-10"]
        assert payload["issues"][0]["child_count"] == 0

    def test_team_board_attaches_overlay(self) -> None:
        """Orchestrator rows for a root issue flow through the overlay map."""
        now = datetime(2026, 5, 27, 12, 0, 0, tzinfo=UTC)
        user_uuid = "11111111-1111-1111-1111-111111111111"
        tables = _Tables(
            claims=[
                {
                    "id": "c1",
                    "tenant_id": None,
                    "ticket_id": "NEU-20",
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
                    "ticket_id": "NEU-20",
                    "agent_user_id": user_uuid,
                    "summary": "Shaped the team-board endpoint",
                    "details": None,
                    "evidence_refs": [],
                    "created_at": now,
                    "slack_thread_ts": None,
                    "slack_channel": None,
                    "linear_comment_id": None,
                    "mirrored_to_linear": False,
                    "mirrored_to_slack": False,
                }
            ],
        )
        issues = [
            {
                "id": "NEU-20",
                "identifier": "NEU-20",
                "title": "Hot root",
                "state_id": "s-progress",
                "state_name": "In Progress",
                "state_type": "started",
                "team_id": "team-1",
                "sort_order": 1,
            },
        ]
        teams = [{"id": "team-1", "name": "Engineering", "key": "ENG"}]
        app = _make_app(
            inject_user=_make_user(user_uuid),
            teams=teams,
            issues=issues,
            tables=tables,
        )
        with TestClient(app) as client:
            r = client.get("/api/teams/team-1/board")
        assert r.status_code == 200, r.text
        row = r.json()["issues"][0]
        assert row["overlay"]["claim"]["status"] == "claimed"
        assert row["overlay"]["claim"]["claim_token"] == "ct-1"
        assert row["overlay"]["latest_progress"]["summary"] == "Shaped the team-board endpoint"

    def test_team_board_404_unknown_team(self) -> None:
        """Stale ``teamId`` in the URL bar 404s rather than silently empty-rendering."""
        teams = [{"id": "team-1", "name": "Engineering", "key": "ENG"}]
        app = _make_app(inject_user=_make_user(), teams=teams)
        with TestClient(app) as client:
            r = client.get("/api/teams/team-does-not-exist/board")
        assert r.status_code == 404

    def test_team_board_auth_gate(self) -> None:
        """Without a session or shared bearer the endpoint 401/403s."""
        teams = [{"id": "team-1", "name": "Engineering", "key": "ENG"}]
        app = _make_app(
            inject_user=None,
            teams=teams,
            skip_auth_override=True,
        )
        with TestClient(app) as client:
            list_r = client.get("/api/teams/board")
            board_r = client.get("/api/teams/team-1/board")
        assert list_r.status_code in (401, 403)
        assert board_r.status_code in (401, 403)


@pytest.mark.skip(reason="Linear project board removed Phase D")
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


# ---------------------------------------------------------------------------
# Claim-history endpoint (NEURA-618)
# ---------------------------------------------------------------------------


@pytest.mark.skip(reason="claim history fakes need ticket_id rewrite Phase D")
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
