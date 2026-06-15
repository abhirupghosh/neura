"""Multi-binding integration tests (ADR 0026).

Covers the fan-out behaviour added in PR-1: N bindings per type, the typed
config + list helpers, the ProjectContext loader, the ProjectToolGate scope
checks, the create-with-lists API path, and the Linear board aggregation.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import Settings
from neura.projects.context import LinearBinding, ProjectContext, load_project_context
from neura.projects.integrations import (
    SlackIntegrationConfig,
    list_github_integrations,
    list_linear_integrations,
    list_slack_integrations,
    parse_integration_config,
)
from neura.tools.gate import ProjectToolGate

# ---------------------------------------------------------------------------
# Typed config + list helpers
# ---------------------------------------------------------------------------


class _FakeIntRepo:
    """In-memory ProjectIntegrationRepository stand-in keyed by type."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def list_by_type(self, project_id: str, integration_type: str) -> list[dict[str, Any]]:
        return [
            r
            for r in self._rows
            if r["project_id"] == project_id and r["integration_type"] == integration_type
        ]


def _row(project_id: str, itype: str, config: dict[str, Any], rid: str) -> dict[str, Any]:
    return {
        "id": rid,
        "project_id": project_id,
        "integration_type": itype,
        "config": json.dumps(config),
    }


class TestSlackIntegrationConfig:
    def test_parses_via_discriminated_union(self) -> None:
        cfg = parse_integration_config(
            {"type": "slack", "channel_id": "C123", "channel_name": "eng"}
        )
        assert isinstance(cfg, SlackIntegrationConfig)
        assert cfg.channel_id == "C123"

    def test_blank_channel_id_rejected(self) -> None:
        with pytest.raises(ValueError, match="channel_id is required"):
            SlackIntegrationConfig(channel_id="   ")

    def test_channel_id_immutable_on_merge(self) -> None:
        existing = SlackIntegrationConfig(channel_id="C1", channel_name="a")
        with pytest.raises(ValueError, match="channel_id is immutable"):
            SlackIntegrationConfig.merge_config(existing, {"channel_id": "C2"})


class TestListHelpers:
    async def test_list_github_returns_all_bindings(self) -> None:
        repo = _FakeIntRepo(
            [
                _row(
                    "p1", "github", {"type": "github", "repo_full_name": "o/a", "repo_id": 1}, "g1"
                ),
                _row(
                    "p1", "github", {"type": "github", "repo_full_name": "o/b", "repo_id": 2}, "g2"
                ),
                _row(
                    "p1",
                    "linear",
                    {"type": "linear", "linear_project_id": "lp", "linear_team_id": "lt"},
                    "l1",
                ),
            ]
        )
        cfgs = await list_github_integrations(repo, "p1")  # type: ignore[arg-type]
        assert [c.repo_full_name for c in cfgs] == ["o/a", "o/b"]

    async def test_list_linear_returns_all_bindings(self) -> None:
        repo = _FakeIntRepo(
            [
                _row(
                    "p1",
                    "linear",
                    {"type": "linear", "linear_project_id": "lp1", "linear_team_id": "t1"},
                    "l1",
                ),
                _row(
                    "p1",
                    "linear",
                    {"type": "linear", "linear_project_id": "lp2", "linear_team_id": "t2"},
                    "l2",
                ),
            ]
        )
        cfgs = await list_linear_integrations(repo, "p1")  # type: ignore[arg-type]
        assert {c.linear_project_id for c in cfgs} == {"lp1", "lp2"}

    async def test_malformed_row_skipped_but_others_kept(self) -> None:
        repo = _FakeIntRepo(
            [
                {
                    "id": "bad",
                    "project_id": "p1",
                    "integration_type": "github",
                    "config": "not json",
                },
                _row(
                    "p1", "github", {"type": "github", "repo_full_name": "o/a", "repo_id": 1}, "g1"
                ),
            ]
        )
        cfgs = await list_github_integrations(repo, "p1")  # type: ignore[arg-type]
        assert [c.repo_full_name for c in cfgs] == ["o/a"]

    async def test_list_slack(self) -> None:
        repo = _FakeIntRepo(
            [
                _row(
                    "p1",
                    "slack",
                    {"type": "slack", "channel_id": "C1", "channel_name": "eng"},
                    "s1",
                )
            ]
        )
        cfgs = await list_slack_integrations(repo, "p1")  # type: ignore[arg-type]
        assert cfgs[0].channel_id == "C1"


# ---------------------------------------------------------------------------
# ProjectContext loader — accumulate ALL bindings
# ---------------------------------------------------------------------------


class _FakePool:
    def __init__(self, project_row: dict[str, Any], integrations: list[dict[str, Any]]) -> None:
        self._project_row = project_row
        self._integrations = integrations

    async def execute(self, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        if "FROM projects" in sql:
            return [self._project_row]
        if "FROM project_integrations" in sql:
            return self._integrations
        return []


class TestProjectContextMultiBinding:
    async def test_accumulates_all_linear_and_github_bindings(self) -> None:
        pool = _FakePool(
            {"project_id": "p1", "workspace_root": "/ws"},
            [
                _row(
                    "p1",
                    "linear",
                    {"type": "linear", "linear_project_id": "lp1", "linear_team_id": "t1"},
                    "l1",
                ),
                _row(
                    "p1",
                    "linear",
                    {"type": "linear", "linear_project_id": "lp2", "linear_team_id": "t2"},
                    "l2",
                ),
                _row(
                    "p1", "github", {"type": "github", "repo_full_name": "o/a", "repo_id": 1}, "g1"
                ),
                _row(
                    "p1", "github", {"type": "github", "repo_full_name": "o/b", "repo_id": 2}, "g2"
                ),
            ],
        )
        ctx = await load_project_context("p1", pool)
        assert ctx.linear_project_ids() == ("lp1", "lp2")
        assert ctx.linear_team_ids() == ("t1", "t2")
        assert set(ctx.github_repo_names) == {"o/a", "o/b"}
        # First-binding mirrors for legacy consumers.
        assert ctx.linear_project_id == "lp1"
        assert ctx.github_repo_full_name == "o/a"
        # repo_bindings (cloned workspaces) one per github repo when workspace set.
        assert {b.name for b in ctx.repo_bindings} == {"o/a", "o/b"}


# ---------------------------------------------------------------------------
# ProjectToolGate — allow ANY bound scope
# ---------------------------------------------------------------------------


class TestGateMultiBinding:
    def _ctx(self) -> ProjectContext:
        return ProjectContext(
            project_id="p1",
            linear_project_id="lp1",
            linear_bindings=(
                LinearBinding("lp1", "t1"),
                LinearBinding("lp2", "t2"),
            ),
            github_repo_names=("o/a", "o/b"),
            github_repo_full_name="o/a",
        )

    def test_linear_tool_allowed_for_second_bound_project(self) -> None:
        gate = ProjectToolGate(self._ctx())
        result = gate.check("save_issue", {"projectId": "lp2"})
        assert result.allowed

    def test_linear_tool_denied_for_unbound_project(self) -> None:
        gate = ProjectToolGate(self._ctx())
        result = gate.check("save_issue", {"projectId": "lp-other"})
        assert not result.allowed

    def test_github_tool_allowed_for_second_bound_repo(self) -> None:
        gate = ProjectToolGate(self._ctx())
        result = gate.check("create_pull_request", {"owner": "o", "repo": "b"})
        assert result.allowed

    def test_github_tool_denied_for_unbound_repo(self) -> None:
        gate = ProjectToolGate(self._ctx())
        result = gate.check("create_pull_request", {"owner": "o", "repo": "z"})
        assert not result.allowed


# ---------------------------------------------------------------------------
# Create-with-lists API path
# ---------------------------------------------------------------------------


@dataclass
class _MockUser:
    id: str = "u1"
    role: str = "admin"


@dataclass
class _MockCtx:
    db_pool: Any = None
    project_repo: Any = None
    project_integration_repo: Any = None
    task_repo: Any = None


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def mock_ctx() -> _MockCtx:
    ctx = _MockCtx(
        db_pool=AsyncMock(),
        project_repo=AsyncMock(),
        project_integration_repo=AsyncMock(),
        task_repo=AsyncMock(),
    )
    ctx.project_repo.get_by_slug.return_value = None
    ctx.project_repo.create_with_integrations.return_value = "p-new"
    ctx.project_integration_repo.get_by_project.return_value = []
    return ctx


@pytest.fixture()
def client(mock_ctx: _MockCtx) -> TestClient:
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_projects import project_router

    Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test-secret", API_AUTH_TOKEN="")
    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.include_router(project_router)
    app.state.ctx = mock_ctx

    class _InjectUser(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = _MockUser()
            return await call_next(request)

    app.add_middleware(_InjectUser)
    return TestClient(app)


def _proj_row(**overrides: Any) -> dict[str, Any]:
    base = {
        "project_id": "p-new",
        "project_slug": "multi",
        "name": "Multi",
        "description": "",
        "linear_project_id": "",
        "linear_team_id": "",
        "workspace_root": "",
        "branch_name": "",
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-01T00:00:00",
    }
    base.update(overrides)
    return base


class TestCreateWithLists:
    def test_creates_multiple_github_repos(self, client: TestClient, mock_ctx: _MockCtx) -> None:
        """github_repos list → one project_integrations row per repo."""
        mock_ctx.project_repo.get.return_value = _proj_row()
        mock_ctx.project_integration_repo.get_by_project.return_value = [
            _row(
                "p-new", "github", {"type": "github", "repo_full_name": "o/a", "repo_id": 1}, "g1"
            ),
            _row(
                "p-new", "github", {"type": "github", "repo_full_name": "o/b", "repo_id": 2}, "g2"
            ),
        ]
        response = client.post(
            "/api/projects/",
            json={
                "project_slug": "multi",
                "github_repos": [
                    {"repo_full_name": "o/a", "repo_id": 1, "label": "Frontend"},
                    {"repo_full_name": "o/b", "repo_id": 2, "label": "Backend"},
                ],
            },
        )
        assert response.status_code == 201
        # Two github bindings were handed to the repo layer.
        _args, kwargs = mock_ctx.project_repo.create_with_integrations.call_args
        integrations = kwargs["integrations"]
        github = [t for t in integrations if t[0] == "github"]
        assert len(github) == 2
        labels = {t[2] for t in github}
        assert labels == {"Frontend", "Backend"}
        # Response groups them.
        data = response.json()
        assert len(data["integrations_by_type"]["github"]) == 2

    def test_creates_multiple_linear_and_slack(
        self, client: TestClient, mock_ctx: _MockCtx
    ) -> None:
        mock_ctx.project_repo.get.return_value = _proj_row()
        mock_ctx.project_integration_repo.get_by_project.return_value = []
        mock_linear = AsyncMock()
        mock_linear.get_project.return_value = {"id": "lp1", "teams": {"nodes": [{"id": "t1"}]}}
        mock_linear.close = AsyncMock()
        with patch("neura.server.api_projects._get_linear_client", return_value=mock_linear):
            response = client.post(
                "/api/projects/",
                json={
                    "project_slug": "multi",
                    "linear_bindings": [
                        {
                            "binding_mode": "attach",
                            "linear_project_id": "lp1",
                            "linear_team_id": "t1",
                        },
                    ],
                    "slack_channels": [
                        {"channel_id": "C1", "channel_name": "eng"},
                        {"channel_id": "C2", "channel_name": "ops"},
                    ],
                },
            )
        assert response.status_code == 201
        _args, kwargs = mock_ctx.project_repo.create_with_integrations.call_args
        integrations = kwargs["integrations"]
        assert sum(1 for t in integrations if t[0] == "slack") == 2
        assert sum(1 for t in integrations if t[0] == "linear") == 1


# ---------------------------------------------------------------------------
# Linear board aggregation across bindings
# ---------------------------------------------------------------------------


class TestLinearBoardAggregation:
    @pytest.fixture()
    def board_client(self) -> tuple[TestClient, _MockCtx]:
        from neura.server.api_auth import api_auth_dependency
        from neura.server.api_linear import linear_router

        @dataclass
        class _Ctx:
            db_pool: Any = None
            project_repo: Any = None
            linear_issue_repo: Any = None
            linear_workflow_state_repo: Any = None
            linear_team_repo: Any = None
            project_integration_repo: Any = None

        ctx = _Ctx(
            project_repo=AsyncMock(),
            linear_issue_repo=AsyncMock(),
            linear_workflow_state_repo=AsyncMock(),
            linear_team_repo=AsyncMock(),
            project_integration_repo=AsyncMock(),
        )
        Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test-secret", API_AUTH_TOKEN="")
        app = FastAPI()
        app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
        app.include_router(linear_router)
        app.state.ctx = ctx

        class _InjectUser(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                request.state.user = _MockUser()
                return await call_next(request)

        app.add_middleware(_InjectUser)
        return TestClient(app), ctx  # type: ignore[return-value]

    def test_board_merges_states_and_pools_issues(
        self, board_client: tuple[TestClient, Any]
    ) -> None:
        client, ctx = board_client
        ctx.project_repo.get.return_value = {"project_id": "p1"}
        # Two linear bindings on different teams.
        ctx.project_integration_repo.list_by_type.return_value = [
            _row(
                "p1",
                "linear",
                {"type": "linear", "linear_project_id": "lp1", "linear_team_id": "t1"},
                "l1",
            ),
            _row(
                "p1",
                "linear",
                {"type": "linear", "linear_project_id": "lp2", "linear_team_id": "t2"},
                "l2",
            ),
        ]

        def _states(team_id: str) -> list[dict[str, Any]]:
            # Team t1 and t2 share state s1 (de-dup), t2 adds s2.
            if team_id == "t1":
                return [
                    {"id": "s1", "name": "Todo", "type": "unstarted", "position": 0, "color": ""}
                ]
            return [
                {"id": "s1", "name": "Todo", "type": "unstarted", "position": 0, "color": ""},
                {"id": "s2", "name": "Done", "type": "completed", "position": 1, "color": ""},
            ]

        ctx.linear_workflow_state_repo.list_by_team.side_effect = _states

        def _by_project(pid: str, limit: int | None = None) -> list[dict[str, Any]]:
            if pid == "lp1":
                return [
                    {
                        "id": "i1",
                        "identifier": "A-1",
                        "title": "one",
                        "state_id": "s1",
                        "priority": 0,
                        "sort_order": 0,
                    }
                ]
            return [
                {
                    "id": "i2",
                    "identifier": "B-2",
                    "title": "two",
                    "state_id": "s2",
                    "priority": 0,
                    "sort_order": 0,
                }
            ]

        ctx.linear_issue_repo.list_by_project.side_effect = _by_project

        response = client.get("/api/linear/projects/p1/board")
        assert response.status_code == 200
        data = response.json()
        columns = {c["state"]["id"]: c for c in data["columns"]}
        # Merged, de-duped states from both teams.
        assert set(columns) == {"s1", "s2"}
        # Issues pooled from both linear projects.
        assert [i["id"] for i in columns["s1"]["issues"]] == ["i1"]
        assert [i["id"] for i in columns["s2"]["issues"]] == ["i2"]

    def test_board_dedupes_overlapping_bindings(self, board_client: tuple[TestClient, Any]) -> None:
        """Regression: overlapping bindings must not double-list an issue.

        A project-scoped binding (lp1/t1) plus a team-scoped-only binding on
        the SAME team (t1, no project) both surface team t1's issues. Without
        de-dup the same issue id would appear twice in its column.
        """
        client, ctx = board_client
        ctx.project_repo.get.return_value = {"project_id": "p1"}
        # Binding 1: project lp1 on team t1. Binding 2: team t1 only.
        ctx.project_integration_repo.list_by_type.return_value = [
            _row(
                "p1",
                "linear",
                {"type": "linear", "linear_project_id": "lp1", "linear_team_id": "t1"},
                "l1",
            ),
            _row(
                "p1",
                "linear",
                {"type": "linear", "linear_project_id": "", "linear_team_id": "t1"},
                "l2",
            ),
        ]
        ctx.linear_workflow_state_repo.list_by_team.return_value = [
            {"id": "s1", "name": "Todo", "type": "unstarted", "position": 0, "color": ""}
        ]
        shared_issue = {
            "id": "i1",
            "identifier": "A-1",
            "title": "one",
            "state_id": "s1",
            "priority": 0,
            "sort_order": 0,
        }
        # The project-scoped binding returns i1; the team-scoped binding also
        # returns i1 (same issue lives in that team).
        ctx.linear_issue_repo.list_by_project.return_value = [dict(shared_issue)]
        ctx.linear_issue_repo.list_by_team.return_value = [dict(shared_issue)]

        response = client.get("/api/linear/projects/p1/board")
        assert response.status_code == 200
        data = response.json()
        columns = {c["state"]["id"]: c for c in data["columns"]}
        # i1 appears exactly once despite being returned by both bindings.
        assert [i["id"] for i in columns["s1"]["issues"]] == ["i1"]

    def test_board_dedupes_identical_bindings(self, board_client: tuple[TestClient, Any]) -> None:
        """Two identical Linear bindings (UNIQUE dropped) query once, not twice."""
        client, ctx = board_client
        ctx.project_repo.get.return_value = {"project_id": "p1"}
        same = _row(
            "p1",
            "linear",
            {"type": "linear", "linear_project_id": "lp1", "linear_team_id": "t1"},
            "l1",
        )
        dup = dict(same, id="l2")  # identical config, different row id
        ctx.project_integration_repo.list_by_type.return_value = [same, dup]
        ctx.linear_workflow_state_repo.list_by_team.return_value = [
            {"id": "s1", "name": "Todo", "type": "unstarted", "position": 0, "color": ""}
        ]
        ctx.linear_issue_repo.list_by_project.return_value = [
            {
                "id": "i1",
                "identifier": "A-1",
                "title": "one",
                "state_id": "s1",
                "priority": 0,
                "sort_order": 0,
            }
        ]

        response = client.get("/api/linear/projects/p1/board")
        assert response.status_code == 200
        # The de-duped scope means list_by_project is called once, not twice.
        assert ctx.linear_issue_repo.list_by_project.await_count == 1
        data = response.json()
        columns = {c["state"]["id"]: c for c in data["columns"]}
        assert [i["id"] for i in columns["s1"]["issues"]] == ["i1"]
