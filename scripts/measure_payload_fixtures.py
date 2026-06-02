"""Measure representative full-vs-summary payload sizes with route fixtures.

This script exercises the FastAPI routes through ``TestClient`` using the same
mocked repositories as the focused API tests. It is not a replacement for
production latency sampling, but it gives deterministic byte-count evidence for
the payload-shaping work without requiring Better Auth cookies or production
IDs.

Usage:
    GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_payload_fixtures.py
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.frontend_proxy_route_metadata import (  # noqa: E402
    PROJECTION_MODE_HEADER,
    ROUTES,
    ROW_COUNT_HEADER,
    SERIALIZED_BYTES_HEADER,
)
from tests import test_api_github as gh  # noqa: E402
from tests import test_api_linear as lin  # noqa: E402
from tests import test_api_projects as proj  # noqa: E402
from tests import test_api_repos as repos  # noqa: E402
from tests import test_api_telemetry as tel  # noqa: E402
from tests.server import test_api_agent_orchestrator as ao  # noqa: E402


@dataclass
class Measurement:
    name: str
    full_path: str
    summary_path: str
    full_bytes: int
    summary_bytes: int
    reduction_bytes: int
    reduction_pct: float
    full_status: int
    summary_status: int
    full_elapsed_ms: float
    summary_elapsed_ms: float
    full_rows: str = ""
    summary_rows: str = ""
    summary_backend_bytes: str = ""
    full_projection_mode: str = ""
    summary_projection_mode: str = ""
    notes: str = ""


def _round_ms(value: float) -> float:
    return round(value * 1000, 3)


def _request(client: TestClient, path: str) -> tuple[Any, float]:
    start = perf_counter()
    response = client.get(path)
    return response, _round_ms(perf_counter() - start)


def _response_header(response: Any, name: str) -> str:
    value = response.headers.get(name)
    return value if isinstance(value, str) else ""


def _json_body(response: Any) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _count_rows(body: Any) -> str:
    if isinstance(body, list):
        return str(len(body))
    if not isinstance(body, dict):
        return ""

    for key in ("items", "prs", "issues"):
        value = body.get(key)
        if isinstance(value, list):
            return str(len(value))

    comments_keys = ("issue_comments", "review_comments", "reviews")
    if any(isinstance(body.get(key), list) for key in comments_keys):
        return str(sum(len(body[key]) for key in comments_keys if isinstance(body.get(key), list)))

    columns = body.get("columns")
    if isinstance(columns, list):
        count = 0
        for column in columns:
            if isinstance(column, dict) and isinstance(column.get("issues"), list):
                count += len(column["issues"])
        return str(count)

    sub_issues = body.get("sub_issues")
    if "parent" in body or isinstance(sub_issues, list):
        count = 1 if isinstance(body.get("parent"), dict) else 0
        if isinstance(sub_issues, list):
            count += len(sub_issues)
        return str(count)

    return ""


def _projection_mode(name: str, path: str) -> str:
    if "payload_mode=summary" in path:
        return f"{name}:summary"
    if "view=summary" in path or "kind=" in path:
        return f"{name}:summary"
    return f"{name}:full"


def _measure(
    *,
    name: str,
    client: TestClient,
    full_path: str,
    summary_path: str,
    notes: str = "",
) -> Measurement:
    full, full_elapsed = _request(client, full_path)
    summary, summary_elapsed = _request(client, summary_path)
    full_bytes = len(full.content)
    summary_bytes = len(summary.content)
    reduction = full_bytes - summary_bytes
    reduction_pct = round((reduction / full_bytes) * 100, 2) if full_bytes else 0.0
    full_body = _json_body(full)
    summary_body = _json_body(summary)
    full_rows = _response_header(full, ROW_COUNT_HEADER) or _count_rows(full_body)
    summary_rows = _response_header(summary, ROW_COUNT_HEADER) or _count_rows(summary_body)
    summary_projection_mode = _response_header(summary, PROJECTION_MODE_HEADER)
    if not summary_projection_mode:
        summary_projection_mode = _projection_mode(name, summary_path)
    return Measurement(
        name=name,
        full_path=full_path,
        summary_path=summary_path,
        full_bytes=full_bytes,
        summary_bytes=summary_bytes,
        reduction_bytes=reduction,
        reduction_pct=reduction_pct,
        full_status=full.status_code,
        summary_status=summary.status_code,
        full_elapsed_ms=full_elapsed,
        summary_elapsed_ms=summary_elapsed,
        full_rows=full_rows,
        summary_rows=summary_rows,
        summary_backend_bytes=_response_header(summary, SERIALIZED_BYTES_HEADER)
        or str(summary_bytes),
        full_projection_mode=_response_header(full, PROJECTION_MODE_HEADER)
        or _projection_mode(name, full_path),
        summary_projection_mode=summary_projection_mode,
        notes=notes,
    )


def _github_project_client() -> TestClient:
    gh._make_settings()
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_github import github_project_router, github_router

    ctx = gh.MockCtx(
        github_pr_repo=AsyncMock(),
        github_pr_comment_repo=AsyncMock(),
        project_integration_repo=AsyncMock(),
        project_repo=AsyncMock(),
    )
    ctx.project_repo.get.return_value = {"project_id": "p1"}
    row = gh._pr_row(
        1,
        body="large body " * 500,
        labels_json='["payload","efficiency","backend","frontend"]',
    )
    ctx.github_pr_repo.list_by_project.side_effect = [[row], [row]]

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.include_router(github_project_router)
    app.include_router(github_router)
    app.state.ctx = ctx
    return TestClient(app)


def _github_comments_client() -> TestClient:
    gh._make_settings()
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_github import github_project_router

    ctx = gh.MockCtx(
        github_pr_repo=AsyncMock(),
        github_pr_comment_repo=AsyncMock(),
        project_integration_repo=AsyncMock(),
        project_repo=AsyncMock(),
    )
    ctx.github_pr_repo.get.return_value = gh._pr_row(
        1,
        comment_count=2,
        review_comment_count=1,
        review_count=1,
    )
    all_comments = [
        gh._comment_row(100, "issue_comment", body="Project-level discussion " * 50),
        gh._comment_row(101, "issue_comment", body="Follow-up discussion " * 50),
        gh._comment_row(
            200,
            "review_comment",
            path="src/neura/server/api_github.py",
            diff_hunk="@@ " + ("review hunk payload " * 500),
            body="Review comment " * 100,
        ),
        gh._comment_row(300, "review", state="commented", body="Review summary " * 100),
    ]
    issue_comments = [row for row in all_comments if row["kind"] == "issue_comment"]
    ctx.github_pr_comment_repo.list_by_pr.side_effect = [all_comments, issue_comments]

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.include_router(github_project_router)
    app.state.ctx = ctx
    return TestClient(app)


def _github_repo_prs_client() -> TestClient:
    repos._make_settings()
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_repos import repos_router

    ctx = repos.MockCtx(github_pr_repo=AsyncMock())
    row = repos._pr_row(
        1,
        body="large body " * 500,
        labels_json='["payload","efficiency","backend","frontend"]',
    )
    ctx.github_pr_repo.list_all.side_effect = [[row], [row]]

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.include_router(repos_router)
    app.state.ctx = ctx
    return TestClient(app)


def _linear_client() -> TestClient:
    lin._make_settings()
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_linear import linear_router
    from neura.server.api_projects import project_router

    ctx = lin.MockContext(
        db_pool=AsyncMock(),
        linear_issue_repo=AsyncMock(),
        linear_workflow_state_repo=AsyncMock(),
        linear_team_repo=AsyncMock(),
        project_repo=AsyncMock(),
    )
    ctx.project_repo.get.return_value = {
        "project_id": "p1",
        "linear_team_id": "t1",
        "linear_project_id": "lp1",
    }
    ctx.project_repo.get_by_slug.return_value = None
    ctx.linear_workflow_state_repo.list_by_team.return_value = [
        {"id": "s1", "name": "Todo", "type": "unstarted", "position": 0, "color": "#ccc"}
    ]
    full_row = {
        "id": "i1",
        "identifier": "ENG-1",
        "title": "Auth bug",
        "description": "Heavy auth description " * 500,
        "state_id": "s1",
        "sort_order": 1,
        "priority": 0,
    }
    summary_row = {key: value for key, value in full_row.items() if key != "description"}
    ctx.linear_issue_repo.list_filtered.side_effect = [[full_row], [full_row]]
    ctx.linear_issue_repo.list_filtered_summaries.side_effect = [[summary_row], [summary_row]]
    ctx.linear_issue_repo.list_by_project.return_value = [full_row]
    ctx.linear_issue_repo.list_summaries_by_project.return_value = [summary_row]
    ctx.linear_issue_repo.count_filtered.return_value = 1

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-api-token"
    app.include_router(linear_router)
    app.include_router(project_router)
    app.state.ctx = ctx
    app.state.mock_user = lin.MockUser()

    class InjectUserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):  # type: ignore[override]
            request.state.user = app.state.mock_user
            return await call_next(request)

    app.add_middleware(InjectUserMiddleware)
    return TestClient(app)


def _project_client_for_sessions() -> TestClient:
    proj._make_settings()
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_projects import project_router

    ctx = proj.MockContext(
        db_pool=AsyncMock(),
        project_repo=AsyncMock(),
        project_integration_repo=AsyncMock(),
        task_repo=AsyncMock(),
    )
    ctx.project_repo.get.return_value = proj._project_row()
    ctx.project_repo.get_by_slug.return_value = None
    tx_cm, _conn, _cur = proj._make_transaction_cm()
    ctx.project_repo._transaction = MagicMock(return_value=tx_cm)
    ctx.project_integration_repo.get_by_project.return_value = []
    ctx.db_pool.execute.side_effect = [
        [{"total": 1}],
        [
            {
                "id": "s-1",
                "project_id": "p-1",
                "session_id": "s-1",
                "tool": "codex",
                "agent_name": "Triage",
                "status": "completed",
                "branch_name": "main",
                "raw_transcript": "x" * 5000,
                "created_at": "2026-01-01T00:00:00Z",
            }
        ],
        [{"total": 1}],
        [
            {
                "session_id": "s-1",
                "tool": "codex",
                "name": "Triage",
                "status": "completed",
                "branch": "main",
                "created_at": 1780380000,
            }
        ],
    ]

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-api-token"
    app.include_router(project_router)
    app.state.ctx = ctx

    class InjectUserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):  # type: ignore[override]
            request.state.user = proj.MockUser()
            return await call_next(request)

    app.add_middleware(InjectUserMiddleware)
    return TestClient(app)


def _project_client_for_tasks() -> TestClient:
    proj._make_settings()
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_projects import project_router

    ctx = proj.MockContext(
        db_pool=AsyncMock(),
        project_repo=AsyncMock(),
        project_integration_repo=AsyncMock(),
        task_repo=AsyncMock(),
    )
    ctx.project_repo.get.return_value = proj._project_row()
    ctx.project_repo.get_by_slug.return_value = None
    tx_cm, _conn, _cur = proj._make_transaction_cm()
    ctx.project_repo._transaction = MagicMock(return_value=tx_cm)
    ctx.project_integration_repo.get_by_project.return_value = []
    ctx.task_repo.list_by_project.return_value = (
        [
            {
                "id": "t-1",
                "project_id": "p-1",
                "title": "Task one",
                "description": "Short card text",
                "status": "pending",
                "status_detail": "Detailed task status",
                "assignee": "Ada",
                "assignee_email": "ada@example.com",
                "assignee_linear_user_id": "lin-ada",
                "priority": 1,
                "labels_json": json.dumps(["payload", "efficiency", "backend"]),
                "linear_issue_id": "li-1",
                "linear_issue_identifier": "ENG-1",
                "linear_url": "https://linear.app/platform/issue/ENG-1",
                "linear_workflow_state_id": "state-1",
                "linear_workflow_state_type": "unstarted",
                "sync_status": "synced",
                "sync_error_message": None,
                "linear_synced_at": "2026-06-02T08:00:00Z",
                "created_at": "2026-06-01T08:00:00Z",
                "updated_at": "2026-06-02T08:00:00Z",
                "source": "linear",
                "source_id": "li-1",
                "repo_owner": "abhirupghosh",
                "repo_name": "neura",
            }
        ],
        1,
    )
    ctx.task_repo.list_summaries_by_project.return_value = (
        [
            {
                "id": "t-1",
                "title": "Task one",
                "description": "Short card text",
                "status": "pending",
                "assignee": "Ada",
                "updated_at": "2026-06-02T08:00:00Z",
            }
        ],
        1,
    )

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-api-token"
    app.include_router(project_router)
    app.state.ctx = ctx

    class InjectUserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):  # type: ignore[override]
            request.state.user = proj.MockUser()
            return await call_next(request)

    app.add_middleware(InjectUserMiddleware)
    return TestClient(app)


def _agent_board_client() -> TestClient:
    issues = [
        {
            "id": "NEU-1",
            "identifier": "NEU-1",
            "title": "Epic",
            "description": "Parent payload that does not belong on board polling " * 500,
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
            "description": "Child payload that does not belong on board polling " * 500,
            "state_id": "s-todo",
            "state_name": "Todo",
            "state_type": "unstarted",
            "project_id": "lp-1",
            "team_id": "team-1",
            "parent_id": "NEU-1",
            "sort_order": 2,
        },
    ]
    return TestClient(
        ao._make_app(
            inject_user=ao._make_user(),
            projects={
                "proj-1": {
                    "project_id": "proj-1",
                    "project_slug": "neura",
                    "linear_project_id": "lp-1",
                    "linear_team_id": "team-1",
                }
            },
            teams=[{"id": "team-1", "name": "Engineering", "key": "ENG"}],
            issues=issues,
        )
    )


def _measurements() -> list[Measurement]:
    t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)

    telemetry_sessions = AsyncMock()
    telemetry_sessions.list_for_user.side_effect = [
        [
            tel._session_row(id="s1", ext_id="ext", tool="codex", last_event_at=t0)
            | {"device_id": "device-1", "base_commit": "a" * 40, "created_at": t0}
        ],
        [
            {
                "id": "s1",
                "tool": "codex",
                "external_session_id": "ext",
                "started_at": t0,
                "last_event_at": t0,
                "cwd": "/repo",
                "repo_owner": "abhirupghosh",
                "repo_name": "neura",
                "branch": "main",
            }
        ],
    ]
    telemetry_session_client = tel._client(sessions=telemetry_sessions)

    telemetry_event_sessions = AsyncMock()
    telemetry_event_sessions.get_for_user.return_value = tel._session_row(id="s1", last_event_at=t0)
    telemetry_events = AsyncMock()
    heavy_event = {
        "id": "evt-0",
        "session_id": "s1",
        "seq": 0,
        "idempotency_key": "k0",
        "type": "tool_call",
        "payload": {
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "input": {"cmd": "printf hello", "huge": "x" * 5000},
                    }
                ]
            }
        },
        "occurred_at": t0,
        "ingested_at": t0,
    }
    telemetry_events.list_for_session.side_effect = [[heavy_event], [heavy_event]]
    telemetry_event_client = tel._client(
        sessions=telemetry_event_sessions,
        events=telemetry_events,
    )

    linear_issues_client = _linear_client()
    linear_board_client = _linear_client()
    agent_board_client = _agent_board_client()

    measurements = [
        _measure(
            name="telemetry_sessions",
            client=telemetry_session_client,
            full_path="/api/telemetry/sessions?limit=10",
            summary_path="/api/telemetry/sessions?limit=10&view=summary",
            notes="Uses X-Neura-* route metrics in production paths.",
        ),
        _measure(
            name="telemetry_events",
            client=telemetry_event_client,
            full_path="/api/telemetry/sessions/s1/events?payload_mode=full",
            summary_path="/api/telemetry/sessions/s1/events?payload_mode=summary",
        ),
        _measure(
            name="project_tasks",
            client=_project_client_for_tasks(),
            full_path="/api/projects/p-1/tasks?status=pending&cursor=0&per_page=25",
            summary_path="/api/projects/p-1/tasks?view=summary&status=pending&cursor=0&per_page=25",
        ),
        _measure(
            name="project_sessions",
            client=_project_client_for_sessions(),
            full_path="/api/projects/p-1/sessions?per_page=25",
            summary_path="/api/projects/p-1/sessions?view=summary&per_page=25",
        ),
        _measure(
            name="github_project_prs",
            client=_github_project_client(),
            full_path="/api/projects/p1/prs",
            summary_path="/api/projects/p1/prs?view=summary",
        ),
        _measure(
            name="github_repo_prs",
            client=_github_repo_prs_client(),
            full_path="/api/repos/prs",
            summary_path="/api/repos/prs?view=summary",
        ),
        _measure(
            name="github_pr_comments",
            client=_github_comments_client(),
            full_path="/api/projects/p1/prs/1/comments",
            summary_path="/api/projects/p1/prs/1/comments?kind=issue_comment&limit=50",
            notes="Full comments versus active issue-comment tab page.",
        ),
        _measure(
            name="linear_project_issues",
            client=linear_issues_client,
            full_path="/api/linear/projects/p1/issues?state_id=s1&limit=2&q=auth",
            summary_path="/api/linear/projects/p1/issues?state_id=s1&limit=2&q=auth&view=summary",
        ),
        _measure(
            name="linear_project_board",
            client=linear_board_client,
            full_path="/api/linear/projects/p1/board",
            summary_path="/api/linear/projects/p1/board?view=summary&per_column_limit=50",
        ),
        _measure(
            name="agent_project_board",
            client=agent_board_client,
            full_path="/api/projects/proj-1/board",
            summary_path="/api/projects/proj-1/board?view=summary&limit=100",
        ),
        _measure(
            name="agent_team_board",
            client=agent_board_client,
            full_path="/api/teams/team-1/board",
            summary_path="/api/teams/team-1/board?view=summary&limit=100",
        ),
        _measure(
            name="agent_ticket_board",
            client=agent_board_client,
            full_path="/api/tickets/NEU-1/board",
            summary_path="/api/tickets/NEU-1/board?view=summary&limit=100",
        ),
    ]
    return measurements


def _print_table(rows: list[Measurement]) -> None:
    print(
        "| Route family | Full bytes | Summary bytes | Reduction | Full ms | Summary ms | "
        "Full rows | Summary rows | Summary backend bytes | Projection |"
    )
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for row in rows:
        print(
            f"| {row.name} | {row.full_bytes} | {row.summary_bytes} | "
            f"{row.reduction_pct:.2f}% | {row.full_elapsed_ms:.3f} | "
            f"{row.summary_elapsed_ms:.3f} | {row.full_rows} | {row.summary_rows} | "
            f"{row.summary_backend_bytes} | {row.summary_projection_mode} |"
        )


def _requires_summary_metric_headers(name: str) -> bool:
    route = next((route for route in ROUTES if route.name == name), None)
    return bool(route and route.summary_required_headers)


def _missing_required_summary_metrics(row: Measurement) -> bool:
    if not _requires_summary_metric_headers(row.name):
        return False
    return not (row.summary_rows and row.summary_backend_bytes and row.summary_projection_mode)


def _missing_fixture_metrics(row: Measurement) -> bool:
    return not (
        row.full_rows
        and row.summary_rows
        and row.summary_backend_bytes
        and row.summary_projection_mode
    )


def _failures(rows: list[Measurement]) -> list[Measurement]:
    return [
        row
        for row in rows
        if row.full_status >= 400
        or row.summary_status >= 400
        or row.summary_bytes >= row.full_bytes
        or _missing_required_summary_metrics(row)
        or _missing_fixture_metrics(row)
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("/tmp/neura-payload-measurements/fixture-measurements.json"),
    )
    args = parser.parse_args()

    rows = _measurements()
    failures = _failures(rows)
    payload = {
        "measurement_kind": "route_fixture",
        "generated_at": datetime.now(UTC).isoformat(),
        "rows": [asdict(row) for row in rows],
        "failures": [row.name for row in failures],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    _print_table(rows)
    print(f"\nwrote {args.output}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
