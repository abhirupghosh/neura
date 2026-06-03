"""Canonical frontend-proxy route metadata for Project 017 measurement tools."""

from __future__ import annotations

from dataclasses import dataclass

EXPECTED_FRONTEND_BASE_URL = "https://neura.abhirupghosh.com"
PUBLIC_BACKEND_URL = "https://api.neura.abhirupghosh.com"
PRIVATE_BACKEND_URL = "http://neura-api.railway.internal:8080"
REQUIRED_ID_NAMES: tuple[str, ...] = (
    "LINEAR_ISSUE_ID",
    "PR_NUMBER",
    "PROJECT_ID",
    "SESSION_ID",
    "TEAM_ID",
)
VALID_COOKIE_SOURCES: frozenset[str] = frozenset({"env", "file", "prompt"})
REQUIRED_FORBIDDEN_RESPONSE_TEXT: tuple[str, ...] = ("railway.internal",)
PROXY_BACKEND_ROUTE_HEADER = "x-neura-proxy-backend-route"
ROW_COUNT_HEADER = "x-neura-row-count"
SERIALIZED_BYTES_HEADER = "x-neura-serialized-bytes"
PROJECTION_MODE_HEADER = "x-neura-projection-mode"
EXPECTED_PROXY_BACKEND_ROUTES: dict[str, str] = {
    "public": "public",
    "private": "private",
}
TELEMETRY_SUMMARY_METRIC_HEADERS: tuple[str, ...] = (
    ROW_COUNT_HEADER,
    SERIALIZED_BYTES_HEADER,
    PROJECTION_MODE_HEADER,
)


@dataclass(frozen=True)
class RoutePair:
    name: str
    full_path: str
    summary_path: str
    required_ids: tuple[str, ...] = ()
    summary_required_headers: tuple[str, ...] = ()
    summary_min_row_count: int | None = None
    notes: str = ""


ROUTES: tuple[RoutePair, ...] = (
    RoutePair(
        name="telemetry_sessions",
        full_path="/api/proxy/telemetry/sessions?limit=50",
        summary_path="/api/proxy/telemetry/sessions?view=summary&limit=50",
        summary_required_headers=TELEMETRY_SUMMARY_METRIC_HEADERS,
        summary_min_row_count=1,
    ),
    RoutePair(
        name="telemetry_events",
        full_path="/api/proxy/telemetry/sessions/{SESSION_ID}/events?payload_mode=full&limit=50",
        summary_path="/api/proxy/telemetry/sessions/{SESSION_ID}/events?payload_mode=summary&limit=50",
        required_ids=("SESSION_ID",),
        summary_required_headers=TELEMETRY_SUMMARY_METRIC_HEADERS,
        summary_min_row_count=1,
    ),
    RoutePair(
        name="project_tasks",
        full_path="/api/proxy/projects/{PROJECT_ID}/tasks?status=pending&cursor=0&per_page=50",
        summary_path="/api/proxy/projects/{PROJECT_ID}/tasks?view=summary&status=pending&cursor=0&per_page=50",
        required_ids=("PROJECT_ID",),
    ),
    RoutePair(
        name="project_sessions",
        full_path="/api/proxy/projects/{PROJECT_ID}/sessions?cursor=0&per_page=50",
        summary_path="/api/proxy/projects/{PROJECT_ID}/sessions?view=summary&cursor=0&per_page=50",
        required_ids=("PROJECT_ID",),
    ),
    RoutePair(
        name="github_project_prs",
        full_path="/api/proxy/projects/{PROJECT_ID}/prs?limit=50",
        summary_path="/api/proxy/projects/{PROJECT_ID}/prs?view=summary&limit=50",
        required_ids=("PROJECT_ID",),
    ),
    RoutePair(
        name="github_repo_prs",
        full_path="/api/proxy/repos/prs?limit=50",
        summary_path="/api/proxy/repos/prs?view=summary&limit=50",
    ),
    RoutePair(
        name="github_pr_comments",
        full_path="/api/proxy/projects/{PROJECT_ID}/prs/{PR_NUMBER}/comments",
        summary_path="/api/proxy/projects/{PROJECT_ID}/prs/{PR_NUMBER}/comments?kind=issue_comment&limit=50",
        required_ids=("PROJECT_ID", "PR_NUMBER"),
        notes="Full comments versus active issue-comment tab page.",
    ),
    RoutePair(
        name="linear_project_issues",
        full_path="/api/proxy/linear/projects/{PROJECT_ID}/issues?limit=50",
        summary_path="/api/proxy/linear/projects/{PROJECT_ID}/issues?view=summary&limit=50",
        required_ids=("PROJECT_ID",),
    ),
    RoutePair(
        name="linear_project_board",
        full_path="/api/proxy/linear/projects/{PROJECT_ID}/board",
        summary_path="/api/proxy/linear/projects/{PROJECT_ID}/board?view=summary&per_column_limit=50",
        required_ids=("PROJECT_ID",),
    ),
    RoutePair(
        name="agent_project_board",
        full_path="/api/proxy/projects/{PROJECT_ID}/board",
        summary_path="/api/proxy/projects/{PROJECT_ID}/board?view=summary&limit=100",
        required_ids=("PROJECT_ID",),
    ),
    RoutePair(
        name="agent_team_board",
        full_path="/api/proxy/teams/{TEAM_ID}/board",
        summary_path="/api/proxy/teams/{TEAM_ID}/board?view=summary&limit=100",
        required_ids=("TEAM_ID",),
    ),
    RoutePair(
        name="agent_ticket_board",
        full_path="/api/proxy/tickets/{LINEAR_ISSUE_ID}/board",
        summary_path="/api/proxy/tickets/{LINEAR_ISSUE_ID}/board?view=summary&limit=100",
        required_ids=("LINEAR_ISSUE_ID",),
    ),
)

EXPECTED_ROUTE_NAMES: tuple[str, ...] = tuple(route.name for route in ROUTES)
