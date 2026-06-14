"""Linear integration API router.

Provides cached Linear reads (teams, projects, users, labels, workflow
states, issues, board view) and write-through Linear mutations (create
/ update / move issue). Every Linear API call is authenticated with
the org-wide ``LINEAR_API_KEY`` injected via Infisical; per-user
Linear OAuth was retired (see migration
``046_drop_linear_oauth_surfaces`` + ADR-046).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

logger = structlog.get_logger(__name__)

linear_router = APIRouter(
    prefix="/api/linear",
    tags=["linear"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class LinearTeamResponse(BaseModel):
    """A Linear team."""

    id: str
    name: str = ""
    key: str = ""


class LinearProjectResponse(BaseModel):
    """A Linear project."""

    id: str
    name: str = ""
    description: str | None = None
    state: str = ""
    url: str = ""
    team_ids: list[str] = []
    team_names: list[str] = []


class LinearUserResponse(BaseModel):
    """A Linear user that can be shown in assignee selectors."""

    id: str
    name: str = ""
    email: str = ""
    display_name: str = ""
    avatar_url: str | None = None
    active: bool = True
    team_ids: list[str] = []


class LinearLabelResponse(BaseModel):
    """A Linear issue label."""

    id: str
    name: str = ""
    color: str = ""


class LinearWorkflowStateResponse(BaseModel):
    """A Linear workflow state."""

    id: str
    name: str = ""
    type: str = ""
    position: float = 0
    color: str = ""


class LinearIssueResponse(BaseModel):
    """A Linear issue."""

    id: str
    identifier: str = ""
    title: str = ""
    description: str | None = None
    state_id: str = ""
    state_name: str = ""
    state_type: str = ""
    assignee_id: str = ""
    assignee_name: str = ""
    priority: int = 0
    project_id: str = ""
    team_id: str = ""
    labels_json: str = ""
    url: str = ""
    sort_order: float = 0
    created_at: str | None = None
    updated_at: str | None = None


class LinearIssueSummaryResponse(BaseModel):
    """A Linear issue summary for list and board views."""

    id: str
    identifier: str = ""
    title: str = ""
    state_id: str = ""
    state_name: str = ""
    state_type: str = ""
    assignee_id: str = ""
    assignee_name: str = ""
    priority: int = 0
    project_id: str = ""
    team_id: str = ""
    labels_json: str = ""
    url: str = ""
    sort_order: float = 0
    created_at: str | None = None
    updated_at: str | None = None


class LinearIssueListResponse(BaseModel):
    """Paginated Linear issue list response."""

    items: list[LinearIssueResponse] = []
    total: int
    limit: int
    page: int | None = None
    cursor: str | None = None
    next_cursor: str | None = None


class LinearIssueSummaryListResponse(BaseModel):
    """Paginated Linear issue summary list response."""

    items: list[LinearIssueSummaryResponse] = []
    total: int
    limit: int
    page: int | None = None
    cursor: str | None = None
    next_cursor: str | None = None


class BoardColumnResponse(BaseModel):
    """A kanban board column (workflow state with issues)."""

    state: LinearWorkflowStateResponse
    issues: list[LinearIssueResponse] = []
    total: int | None = None
    limit: int | None = None
    next_cursor: str | None = None


class BoardColumnSummaryResponse(BaseModel):
    """A kanban board column with summary issues."""

    state: LinearWorkflowStateResponse
    issues: list[LinearIssueSummaryResponse] = []
    total: int | None = None
    limit: int | None = None
    next_cursor: str | None = None


class BoardResponse(BaseModel):
    """Full kanban board data."""

    columns: list[BoardColumnResponse] = []
    syncing: bool = False


class BoardSummaryResponse(BaseModel):
    """Kanban board data without issue descriptions."""

    columns: list[BoardColumnSummaryResponse] = []
    syncing: bool = False


class IssueCreateRequest(BaseModel):
    """Request to create a new Linear issue."""

    title: str
    description: str = ""
    team_id: str
    state_id: str = ""
    assignee_id: str = ""
    priority: int = 0
    project_id: str = ""
    label_ids: list[str] = []


class IssueUpdateRequest(BaseModel):
    """Request to update a Linear issue."""

    title: str | None = None
    description: str | None = None
    state_id: str | None = None
    assignee_id: str | None = None
    priority: int | None = None
    label_ids: list[str] | None = None


class IssueMoveRequest(BaseModel):
    """Request to move an issue to a different state (kanban drag)."""

    state_id: str
    sort_order: float | None = None


# ---------------------------------------------------------------------------
# Helper: get repos from app context
# ---------------------------------------------------------------------------


def _get_repos(request: Request) -> dict[str, Any]:
    """Extract Linear-related repos from app context."""
    ctx = getattr(request.app.state, "ctx", None)
    if not ctx:
        raise HTTPException(503, "Application context not available")
    return {
        "db_pool": getattr(ctx, "db_pool", None),
        "linear_issue_repo": getattr(ctx, "linear_issue_repo", None),
        "linear_workflow_state_repo": getattr(ctx, "linear_workflow_state_repo", None),
        "linear_team_repo": getattr(ctx, "linear_team_repo", None),
        "project_repo": getattr(ctx, "project_repo", None),
        "project_integration_repo": getattr(ctx, "project_integration_repo", None),
    }


async def _resolve_linear_scopes(
    repos: dict[str, Any],
    project: dict[str, Any],
) -> list[tuple[str, str]]:
    """Resolve every (linear_project_id, linear_team_id) bound to a project.

    Multi-binding (ADR 0026): a project may link N Linear projects/teams.
    Reads the canonical ``project_integrations`` rows; falls back to the
    legacy single-value columns on the projects row when no integration repo
    is wired or no linear bindings exist (back-compat).
    """
    int_repo = repos.get("project_integration_repo")
    if int_repo is not None:
        from neura.projects.integrations import list_linear_integrations

        cfgs = await list_linear_integrations(int_repo, project.get("project_id", ""))
        scopes = _dedupe_scopes((c.linear_project_id, c.linear_team_id) for c in cfgs)
        if scopes:
            return scopes
    legacy_project = project.get("linear_project_id", "") or ""
    legacy_team = project.get("linear_team_id", "") or ""
    if legacy_project or legacy_team:
        return [(legacy_project, legacy_team)]
    return []


def _dedupe_scopes(scopes: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    """De-duplicate (linear_project_id, linear_team_id) pairs, order-preserving.

    Multi-binding (ADR 0026) dropped the one-per-type UNIQUE constraint, so a
    project can legitimately hold two identical Linear bindings. Without this
    the same binding would be queried twice and its issues pooled twice.
    """
    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []
    for pair in scopes:
        if pair not in seen:
            seen.add(pair)
            out.append(pair)
    return out


def _dedupe_issue_rows(rows: Iterable[dict]) -> list[dict]:
    """Drop issue rows with a duplicate ``id``, keeping first-seen order.

    Pooling across overlapping bindings (e.g. a project-scoped binding plus a
    team-scoped binding covering that same project) can surface the same issue
    more than once. De-dup by id so a card/row never appears twice.
    """
    seen: set[str] = set()
    out: list[dict] = []
    for row in rows:
        rid = row.get("id", "")
        if rid and rid in seen:
            continue
        if rid:
            seen.add(rid)
        out.append(row)
    return out


def _project_data_to_response(project: dict[str, Any]) -> LinearProjectResponse:
    teams = (project.get("teams") or {}).get("nodes") or []
    return LinearProjectResponse(
        id=project.get("id", ""),
        name=project.get("name", ""),
        description=project.get("description"),
        state=project.get("state", ""),
        url=project.get("url", ""),
        team_ids=[team.get("id", "") for team in teams if team.get("id")],
        team_names=[team.get("name", "") for team in teams if team.get("name")],
    )


def _user_data_to_response(user: dict[str, Any]) -> LinearUserResponse:
    teams = (user.get("teams") or {}).get("nodes") or []
    return LinearUserResponse(
        id=user.get("id", ""),
        name=user.get("name", ""),
        email=user.get("email", ""),
        display_name=user.get("displayName", ""),
        avatar_url=user.get("avatarUrl"),
        active=user.get("active", True),
        team_ids=[team.get("id", "") for team in teams if team.get("id")],
    )


# ---------------------------------------------------------------------------
# Linear data endpoints
# ---------------------------------------------------------------------------


async def _get_linear_client(request: Request) -> Any:  # noqa: ARG001 — kept for symmetry
    """Get a :class:`LinearGraphQLClient` authenticated with the org token.

    Per-user Linear OAuth was retired in favour of the org-wide
    ``LINEAR_API_KEY``. Every request reads the same shared key off
    settings; there is no per-user fallback.
    """
    from neura.config import get_settings
    from neura.linear.client import LinearGraphQLClient

    api_key = (get_settings().LINEAR_API_KEY or "").strip()
    if not api_key:
        raise HTTPException(503, "Linear is not configured (LINEAR_API_KEY missing)")

    # Personal API keys must be sent raw (no "Bearer" prefix) — only OAuth tokens
    # use Bearer. See the matching note in api_projects._get_linear_client.
    return LinearGraphQLClient(api_key, authorization_scheme="raw")


@linear_router.get("/teams", response_model=list[LinearTeamResponse])
async def list_teams(request: Request) -> list[LinearTeamResponse]:
    """List Linear teams. Reads from cache first, falls back to API."""
    repos = _get_repos(request)
    team_repo = repos["linear_team_repo"]

    # Try cache first
    if team_repo:
        cached = await team_repo.list_all()
        if cached:
            return [
                LinearTeamResponse(id=t["id"], name=t["name"], key=t.get("key", "")) for t in cached
            ]

    # Fall back to Linear API
    client = await _get_linear_client(request)
    try:
        teams = await client.get_teams()
    finally:
        await client.close()

    # Cache results
    if team_repo:
        for t in teams:
            await team_repo.upsert(team_id=t["id"], name=t["name"], key=t.get("key", ""))

    return [LinearTeamResponse(id=t["id"], name=t["name"], key=t.get("key", "")) for t in teams]


@linear_router.get("/projects", response_model=list[LinearProjectResponse])
async def list_projects(
    request: Request,
    team_id: str | None = Query(default=None),
) -> list[LinearProjectResponse]:
    """List accessible Linear projects, optionally filtered by team."""
    client = await _get_linear_client(request)
    try:
        projects = await client.get_projects()
    finally:
        await client.close()

    if team_id:
        filtered: list[dict[str, Any]] = []
        for project in projects:
            project_team_ids = {
                team.get("id", "")
                for team in ((project.get("teams") or {}).get("nodes") or [])
                if team.get("id")
            }
            if team_id in project_team_ids:
                filtered.append(project)
        projects = filtered

    return [_project_data_to_response(project) for project in projects]


@linear_router.get("/projects/{linear_project_id}", response_model=LinearProjectResponse)
async def get_project_detail(linear_project_id: str, request: Request) -> LinearProjectResponse:
    """Get a single Linear project by ID."""
    client = await _get_linear_client(request)
    try:
        project = await client.get_project(linear_project_id)
    finally:
        await client.close()

    if not project:
        raise HTTPException(404, "Linear project not found")

    return _project_data_to_response(project)


@linear_router.get("/users", response_model=list[LinearUserResponse])
async def list_users(
    request: Request,
    team_id: str | None = Query(default=None),
) -> list[LinearUserResponse]:
    """List accessible Linear users, optionally filtered by team."""
    client = await _get_linear_client(request)
    try:
        users = await client.get_users()
    finally:
        await client.close()

    filtered_users: list[dict[str, Any]] = []
    for user in users:
        if user.get("active") is False:
            continue
        if team_id:
            team_ids = {
                team.get("id", "")
                for team in ((user.get("teams") or {}).get("nodes") or [])
                if team.get("id")
            }
            if team_id not in team_ids:
                continue
        filtered_users.append(user)

    return [_user_data_to_response(user) for user in filtered_users]


@linear_router.get("/labels/{team_id}", response_model=list[LinearLabelResponse])
async def list_labels(team_id: str, request: Request) -> list[LinearLabelResponse]:
    """List issue labels for a Linear team."""
    client = await _get_linear_client(request)
    try:
        labels = await client.get_labels(team_id)
    finally:
        await client.close()

    return [
        LinearLabelResponse(
            id=label.get("id", ""),
            name=label.get("name", ""),
            color=label.get("color", ""),
        )
        for label in labels
    ]


@linear_router.get(
    "/workflow-states/{team_id}",
    response_model=list[LinearWorkflowStateResponse],
)
async def list_workflow_states(team_id: str, request: Request) -> list:
    """List workflow states for a team. Cache-first."""
    repos = _get_repos(request)
    state_repo = repos["linear_workflow_state_repo"]

    # Try cache first
    if state_repo:
        cached = await state_repo.list_by_team(team_id)
        if cached:
            return [
                LinearWorkflowStateResponse(
                    id=s["id"],
                    name=s["name"],
                    type=s.get("type", ""),
                    position=s.get("position", 0),
                    color=s.get("color", ""),
                )
                for s in cached
            ]

    # Fall back to Linear API
    client = await _get_linear_client(request)
    try:
        states = await client.get_workflow_states(team_id)
    finally:
        await client.close()

    # Cache results
    if state_repo:
        await state_repo.bulk_upsert(
            [
                {
                    "id": s["id"],
                    "team_id": team_id,
                    "name": s["name"],
                    "type": s.get("type", "unstarted"),
                    "position": s.get("position", 0),
                    "color": s.get("color", ""),
                }
                for s in states
            ]
        )

    return [
        LinearWorkflowStateResponse(
            id=s["id"],
            name=s["name"],
            type=s.get("type", ""),
            position=s.get("position", 0),
            color=s.get("color", ""),
        )
        for s in states
    ]


def _issue_row_to_response(row: dict) -> LinearIssueResponse:
    """Convert a DB row to an issue response."""
    created = row.get("created_at")
    updated = row.get("updated_at")
    return LinearIssueResponse(
        id=row["id"],
        identifier=row.get("identifier", ""),
        title=row.get("title", ""),
        description=row.get("description"),
        state_id=row.get("state_id", ""),
        state_name=row.get("state_name", ""),
        state_type=row.get("state_type", ""),
        assignee_id=row.get("assignee_id", ""),
        assignee_name=row.get("assignee_name", ""),
        priority=row.get("priority", 0),
        project_id=row.get("project_id", ""),
        team_id=row.get("team_id", ""),
        labels_json=row.get("labels_json", ""),
        url=row.get("url", ""),
        sort_order=row.get("sort_order", 0),
        created_at=str(created) if created else None,
        updated_at=str(updated) if updated else None,
    )


def _issue_row_to_summary_response(row: dict) -> LinearIssueSummaryResponse:
    """Convert a DB row to an issue summary response."""
    created = row.get("created_at")
    updated = row.get("updated_at")
    return LinearIssueSummaryResponse(
        id=row["id"],
        identifier=row.get("identifier", ""),
        title=row.get("title", ""),
        state_id=row.get("state_id", ""),
        state_name=row.get("state_name", ""),
        state_type=row.get("state_type", ""),
        assignee_id=row.get("assignee_id", ""),
        assignee_name=row.get("assignee_name", ""),
        priority=row.get("priority", 0),
        project_id=row.get("project_id", ""),
        team_id=row.get("team_id", ""),
        labels_json=row.get("labels_json", ""),
        url=row.get("url", ""),
        sort_order=row.get("sort_order", 0),
        created_at=str(created) if created else None,
        updated_at=str(updated) if updated else None,
    )


@linear_router.get(
    "/projects/{project_id}/board",
    response_model=BoardResponse,
    response_model_exclude_none=True,
)
async def get_board(
    project_id: str,
    request: Request,
    view: Literal["summary"] | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=500),
    per_column_limit: int | None = Query(default=None, ge=1, le=100),
) -> BoardResponse | BoardSummaryResponse | JSONResponse:
    """Get kanban board data for a project (issues grouped by workflow state).

    Multi-binding (ADR 0026): aggregates issues + workflow states across ALL
    Linear bindings on the project. Workflow states from every bound team are
    merged (de-duplicated by state id); issues from every bound project (or
    team, where a binding has no project id) are pooled before grouping.
    """
    repos = _get_repos(request)
    issue_repo = repos["linear_issue_repo"]
    state_repo = repos["linear_workflow_state_repo"]
    project_repo = repos["project_repo"]

    if not issue_repo or not state_repo or not project_repo:
        raise HTTPException(503, "Database not available")

    project = await project_repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    scopes = await _resolve_linear_scopes(repos, project)
    if not scopes:
        response = BoardSummaryResponse if view == "summary" else BoardResponse
        return response(columns=[], syncing=False)

    team_ids: list[str] = []
    for _pid, tid in scopes:
        if tid and tid not in team_ids:
            team_ids.append(tid)

    # Merge workflow states across every bound team, de-duped by state id.
    states: list[dict] = []
    seen_states: set[str] = set()
    for tid in team_ids:
        for s in await state_repo.list_by_team(tid):
            sid = s.get("id", "")
            if sid and sid not in seen_states:
                seen_states.add(sid)
                states.append(s)
    if not states:
        # Trigger a sync
        response = BoardSummaryResponse if view == "summary" else BoardResponse
        return response(columns=[], syncing=True)

    summary = view == "summary"

    def _scope_kwargs_list() -> list[dict[str, str]]:
        """Per-binding scope kwargs: project-scoped where bound, else team."""
        out: list[dict[str, str]] = []
        for pid, tid in scopes:
            if pid:
                out.append({"project_id": pid})
            elif tid:
                out.append({"team_id": tid})
        return out

    if per_column_limit is not None:
        columns = []
        list_method = issue_repo.list_filtered_summaries if summary else issue_repo.list_filtered
        for s in states:
            state_id = s["id"]
            col_rows: list[dict] = []
            total = 0
            # Fan out per binding; pool the rows (capped by per_column_limit).
            for scope_kwargs in _scope_kwargs_list():
                col_rows.extend(
                    await list_method(
                        **scope_kwargs,
                        state_id=state_id,
                        limit=per_column_limit,
                        offset=0,
                    )
                )
                total += await issue_repo.count_filtered(**scope_kwargs, state_id=state_id)
            col_rows = _dedupe_issue_rows(col_rows)[:per_column_limit]
            next_offset = per_column_limit
            column_kwargs = {
                "state": LinearWorkflowStateResponse(
                    id=s["id"],
                    name=s["name"],
                    type=s.get("type", ""),
                    position=s.get("position", 0),
                    color=s.get("color", ""),
                ),
                "total": total,
                "limit": per_column_limit,
                "next_cursor": str(next_offset) if next_offset < total else None,
            }
            if summary:
                columns.append(
                    BoardColumnSummaryResponse(
                        **column_kwargs,
                        issues=[_issue_row_to_summary_response(i) for i in col_rows],
                    )
                )
            else:
                columns.append(
                    BoardColumnResponse(
                        **column_kwargs,
                        issues=[_issue_row_to_response(i) for i in col_rows],
                    )
                )
        response = BoardSummaryResponse if summary else BoardResponse
        return response(columns=columns, syncing=False)

    # Pool issues across every binding.
    issues: list[dict] = []
    for pid, tid in scopes:
        if pid:
            issues.extend(
                await issue_repo.list_summaries_by_project(pid, limit=limit)
                if summary
                else await issue_repo.list_by_project(pid, limit=limit)
            )
        elif tid:
            issues.extend(
                await issue_repo.list_summaries_by_team(tid, limit=limit)
                if summary
                else await issue_repo.list_by_team(tid, limit=limit)
            )

    # Drop duplicates surfaced by overlapping bindings before grouping.
    issues = _dedupe_issue_rows(issues)

    # Group issues by state
    state_issues: dict[str, list[dict]] = {}
    for issue in issues:
        sid = issue.get("state_id", "")
        if sid not in state_issues:
            state_issues[sid] = []
        state_issues[sid].append(issue)

    if summary:
        summary_columns = []
        for s in states:
            col_issues = state_issues.get(s["id"], [])
            summary_columns.append(
                BoardColumnSummaryResponse(
                    state=LinearWorkflowStateResponse(
                        id=s["id"],
                        name=s["name"],
                        type=s.get("type", ""),
                        position=s.get("position", 0),
                        color=s.get("color", ""),
                    ),
                    issues=[_issue_row_to_summary_response(i) for i in col_issues],
                )
            )
        return JSONResponse(
            content=jsonable_encoder(BoardSummaryResponse(columns=summary_columns, syncing=False))
        )

    columns = []
    for s in states:
        col_issues = state_issues.get(s["id"], [])
        columns.append(
            BoardColumnResponse(
                state=LinearWorkflowStateResponse(
                    id=s["id"],
                    name=s["name"],
                    type=s.get("type", ""),
                    position=s.get("position", 0),
                    color=s.get("color", ""),
                ),
                issues=[_issue_row_to_response(i) for i in col_issues],
            )
        )

    return BoardResponse(columns=columns, syncing=False)


@linear_router.get(
    "/projects/{project_id}/issues",
    response_model=list[LinearIssueResponse] | LinearIssueListResponse,
)
async def list_issues(
    project_id: str,
    request: Request,
    state_id: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=500),
    cursor: str | None = Query(default=None),
    page: int | None = Query(default=None, ge=1),
    q: str | None = Query(default=None, max_length=200),
    view: Literal["summary"] | None = Query(default=None),
) -> list[LinearIssueResponse] | LinearIssueListResponse | JSONResponse:
    """List issues for a project, optionally filtered/searched/paginated."""
    repos = _get_repos(request)
    issue_repo = repos["linear_issue_repo"]
    project_repo = repos["project_repo"]

    if not issue_repo or not project_repo:
        raise HTTPException(503, "Database not available")
    if cursor and page is not None:
        raise HTTPException(400, "Use either cursor or page, not both")

    project = await project_repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    # Multi-binding (ADR 0026): build a per-binding scope (project-scoped
    # where bound, else team-scoped) and pool the issues across all of them.
    scopes = await _resolve_linear_scopes(repos, project)
    scope_args: list[dict[str, str | None]] = []
    for pid, tid in scopes:
        if pid:
            scope_args.append({"project_id": pid, "team_id": None})
        elif tid:
            scope_args.append({"project_id": None, "team_id": tid})
    search_q = q.strip() if q else None

    paginated = limit is not None or cursor is not None or page is not None or search_q is not None
    effective_limit = limit
    if paginated and effective_limit is None:
        effective_limit = 50

    offset = 0
    if cursor:
        try:
            offset = int(cursor)
        except ValueError as exc:
            raise HTTPException(400, "Invalid cursor") from exc
        if offset < 0:
            raise HTTPException(400, "Invalid cursor")
    elif page is not None and effective_limit is not None:
        offset = (page - 1) * effective_limit

    summary = view == "summary"
    has_linear_scope = bool(scope_args)
    if not has_linear_scope:
        issues = []
    elif len(scope_args) == 1:
        # Single binding (common case): push offset/limit straight to the repo
        # — exact pagination, no in-app slicing.
        list_method = issue_repo.list_filtered_summaries if summary else issue_repo.list_filtered
        sa = scope_args[0]
        issues = await list_method(
            project_id=sa["project_id"],
            team_id=sa["team_id"],
            state_id=state_id,
            q=search_q,
            limit=effective_limit,
            offset=offset,
        )
    else:
        # Multi-binding: over-fetch each scope at offset 0, pool, then slice.
        list_method = issue_repo.list_filtered_summaries if summary else issue_repo.list_filtered
        pooled: list[dict] = []
        for sa in scope_args:
            fetch_limit = (offset + effective_limit) if effective_limit is not None else None
            pooled.extend(
                await list_method(
                    project_id=sa["project_id"],
                    team_id=sa["team_id"],
                    state_id=state_id,
                    q=search_q,
                    limit=fetch_limit,
                    offset=0,
                )
            )
        pooled = _dedupe_issue_rows(pooled)
        issues = (
            pooled[offset : offset + effective_limit] if effective_limit is not None else pooled
        )

    responses = (
        [_issue_row_to_summary_response(i) for i in issues]
        if summary
        else [_issue_row_to_response(i) for i in issues]
    )

    if not paginated or effective_limit is None:
        if summary:
            return JSONResponse(content=jsonable_encoder(responses))
        return responses

    total = 0
    if has_linear_scope:
        for sa in scope_args:
            total += await issue_repo.count_filtered(
                project_id=sa["project_id"],
                team_id=sa["team_id"],
                state_id=state_id,
                q=search_q,
            )
    next_offset = offset + effective_limit
    if summary:
        return JSONResponse(
            content=jsonable_encoder(
                LinearIssueSummaryListResponse(
                    items=responses,
                    total=total,
                    limit=effective_limit,
                    page=page if cursor is None else None,
                    cursor=cursor,
                    next_cursor=str(next_offset) if next_offset < total else None,
                )
            )
        )

    return LinearIssueListResponse(
        items=responses,
        total=total,
        limit=effective_limit,
        page=page if cursor is None else None,
        cursor=cursor,
        next_cursor=str(next_offset) if next_offset < total else None,
    )


@linear_router.get("/issues/{issue_id}", response_model=LinearIssueResponse)
async def get_issue(issue_id: str, request: Request) -> LinearIssueResponse:
    """Get a single issue by ID."""
    repos = _get_repos(request)
    issue_repo = repos["linear_issue_repo"]

    # Try cache first
    if issue_repo:
        cached = await issue_repo.get(issue_id)
        if cached:
            return _issue_row_to_response(cached)

    # Fall back to API
    client = await _get_linear_client(request)
    try:
        issue_data = await client.get_issue(issue_id)
    finally:
        await client.close()

    if not issue_data:
        raise HTTPException(404, "Issue not found")

    state = issue_data.get("state", {}) or {}
    assignee = issue_data.get("assignee", {}) or {}
    team = issue_data.get("team", {}) or {}
    project = issue_data.get("project", {}) or {}
    labels_nodes = (issue_data.get("labels") or {}).get("nodes") or []
    labels_json = json.dumps(
        [
            {"id": lb.get("id", ""), "name": lb.get("name", ""), "color": lb.get("color", "")}
            for lb in labels_nodes
        ]
    )

    # Populate cache so subsequent reads are fast
    if issue_repo:
        await issue_repo.upsert(
            issue_id=issue_data["id"],
            identifier=issue_data.get("identifier", ""),
            title=issue_data.get("title", ""),
            description=issue_data.get("description"),
            state_id=state.get("id", ""),
            state_name=state.get("name", ""),
            state_type=state.get("type", ""),
            assignee_id=assignee.get("id", ""),
            assignee_name=assignee.get("name", ""),
            priority=issue_data.get("priority", 0),
            team_id=team.get("id", ""),
            project_id=project.get("id", ""),
            url=issue_data.get("url", ""),
            sort_order=issue_data.get("sortOrder", 0),
            labels_json=labels_json,
        )

    return LinearIssueResponse(
        id=issue_data["id"],
        identifier=issue_data.get("identifier", ""),
        title=issue_data.get("title", ""),
        description=issue_data.get("description"),
        state_id=state.get("id", ""),
        state_name=state.get("name", ""),
        state_type=state.get("type", ""),
        assignee_id=assignee.get("id", ""),
        assignee_name=assignee.get("name", ""),
        priority=issue_data.get("priority", 0),
        project_id=project.get("id", ""),
        team_id=team.get("id", ""),
        labels_json=labels_json,
        url=issue_data.get("url", ""),
        sort_order=issue_data.get("sortOrder", 0),
    )


@linear_router.post("/issues", response_model=LinearIssueResponse, status_code=201)
async def create_issue(body: IssueCreateRequest, request: Request) -> LinearIssueResponse:
    """Create a new Linear issue (write-through: API then cache)."""
    client = await _get_linear_client(request)

    try:
        input_data: dict[str, Any] = {
            "title": body.title,
            "teamId": body.team_id,
        }
        if body.description:
            input_data["description"] = body.description
        if body.state_id:
            input_data["stateId"] = body.state_id
        if body.assignee_id:
            input_data["assigneeId"] = body.assignee_id
        if body.priority is not None:
            input_data["priority"] = body.priority
        if body.project_id:
            input_data["projectId"] = body.project_id
        if body.label_ids:
            input_data["labelIds"] = body.label_ids

        result = await client.create_issue(input_data)
    finally:
        await client.close()

    issue = result.get("issue", {})
    state = issue.get("state", {}) or {}
    assignee = issue.get("assignee", {}) or {}
    labels_nodes = (issue.get("labels") or {}).get("nodes") or []
    labels_json = json.dumps(
        [
            {"id": lb.get("id", ""), "name": lb.get("name", ""), "color": lb.get("color", "")}
            for lb in labels_nodes
        ]
    )

    # Cache the new issue
    repos = _get_repos(request)
    issue_repo = repos["linear_issue_repo"]
    if issue_repo and issue.get("id"):
        await issue_repo.upsert(
            issue_id=issue["id"],
            identifier=issue.get("identifier", ""),
            title=body.title,
            description=body.description,
            state_id=state.get("id", ""),
            state_name=state.get("name", ""),
            state_type=state.get("type", ""),
            assignee_id=assignee.get("id", body.assignee_id),
            assignee_name=assignee.get("name", ""),
            priority=body.priority,
            project_id=body.project_id,
            team_id=body.team_id,
            url=issue.get("url", ""),
            labels_json=labels_json,
            sort_order=issue.get("sortOrder", 0),
        )

    return LinearIssueResponse(
        id=issue.get("id", ""),
        identifier=issue.get("identifier", ""),
        title=body.title,
        description=body.description,
        state_id=state.get("id", ""),
        state_name=state.get("name", ""),
        state_type=state.get("type", ""),
        assignee_id=assignee.get("id", body.assignee_id or ""),
        assignee_name=assignee.get("name", ""),
        priority=body.priority or 0,
        project_id=body.project_id or "",
        team_id=body.team_id,
        labels_json=labels_json,
        url=issue.get("url", ""),
        sort_order=issue.get("sortOrder", 0),
    )


@linear_router.patch("/issues/{issue_id}", response_model=LinearIssueResponse)
async def update_issue(
    issue_id: str,
    body: IssueUpdateRequest,
    request: Request,
) -> LinearIssueResponse:
    """Update a Linear issue (write-through: API then cache)."""
    client = await _get_linear_client(request)

    try:
        input_data: dict[str, Any] = {}
        if body.title is not None:
            input_data["title"] = body.title
        if body.description is not None:
            input_data["description"] = body.description
        if body.state_id is not None and body.state_id != "":
            input_data["stateId"] = body.state_id
        if body.assignee_id is not None:
            input_data["assigneeId"] = body.assignee_id or None
        if body.priority is not None:
            input_data["priority"] = body.priority
        if body.label_ids is not None:
            input_data["labelIds"] = body.label_ids

        result = await client.update_issue(issue_id, input_data)
    finally:
        await client.close()

    issue = result.get("issue", {})
    state = issue.get("state", {}) or {}
    assignee = issue.get("assignee", {}) or {}

    # Update cache
    repos = _get_repos(request)
    issue_repo = repos["linear_issue_repo"]
    cache_fields: dict[str, Any] = {}
    if body.title is not None:
        cache_fields["title"] = body.title
    if body.description is not None:
        cache_fields["description"] = body.description
    if body.state_id is not None and body.state_id != "":
        cache_fields["state_id"] = body.state_id
        cache_fields["state_name"] = state.get("name", "")
        cache_fields["state_type"] = state.get("type", "")
    if body.assignee_id is not None:
        cache_fields["assignee_id"] = body.assignee_id
        cache_fields["assignee_name"] = assignee.get("name", "")
    if body.priority is not None:
        cache_fields["priority"] = body.priority
    if body.label_ids is not None:
        labels_nodes = (issue.get("labels") or {}).get("nodes") or []
        cache_fields["labels_json"] = json.dumps(
            [
                {"id": lb.get("id", ""), "name": lb.get("name", ""), "color": lb.get("color", "")}
                for lb in labels_nodes
            ]
        )

    if issue_repo and cache_fields:
        updated_cache = await issue_repo.update(issue_id, **cache_fields)
        if updated_cache is None:
            logger.warning("linear.issue_cache_missing_on_update", issue_id=issue_id)

    # Return the full issue from cache to avoid dropping fields
    if issue_repo:
        full_row = await issue_repo.get(issue_id)
        if full_row and isinstance(full_row, dict):
            return _issue_row_to_response(full_row)

    # Fallback: sparse response from mutation result
    return LinearIssueResponse(
        id=issue.get("id", issue_id),
        identifier=issue.get("identifier", ""),
        title=issue.get("title", ""),
        state_id=state.get("id", ""),
        state_name=state.get("name", ""),
        state_type=state.get("type", ""),
        assignee_id=assignee.get("id", ""),
        assignee_name=assignee.get("name", ""),
        url=issue.get("url", ""),
    )


@linear_router.patch("/issues/{issue_id}/state", response_model=LinearIssueResponse)
async def move_issue(
    issue_id: str,
    body: IssueMoveRequest,
    request: Request,
) -> LinearIssueResponse:
    """Move an issue to a different state (kanban drag)."""
    client = await _get_linear_client(request)

    try:
        input_data: dict[str, Any] = {"stateId": body.state_id}
        if body.sort_order is not None:
            input_data["sortOrder"] = body.sort_order

        result = await client.update_issue(issue_id, input_data)
    finally:
        await client.close()

    issue = result.get("issue", {})
    state = issue.get("state", {}) or {}

    # Update cache
    repos = _get_repos(request)
    issue_repo = repos["linear_issue_repo"]
    if issue_repo:
        cache_update: dict[str, Any] = {
            "state_id": body.state_id,
            "state_name": state.get("name", ""),
            "state_type": state.get("type", ""),
        }
        if body.sort_order is not None:
            cache_update["sort_order"] = body.sort_order
        updated_cache = await issue_repo.update(issue_id, **cache_update)
        if updated_cache is None:
            logger.warning("linear.issue_cache_missing_on_move", issue_id=issue_id)

    # Return the full issue from cache to avoid dropping fields
    if issue_repo:
        full_row = await issue_repo.get(issue_id)
        if full_row and isinstance(full_row, dict):
            return _issue_row_to_response(full_row)

    # Fallback: sparse response from mutation result
    return LinearIssueResponse(
        id=issue.get("id", issue_id),
        identifier=issue.get("identifier", ""),
        title=issue.get("title", ""),
        state_id=state.get("id", ""),
        state_name=state.get("name", ""),
        state_type=state.get("type", ""),
        url=issue.get("url", ""),
    )


@linear_router.post("/sync/{project_id}")
async def trigger_sync(project_id: str, request: Request) -> dict[str, str]:
    """Trigger a full re-sync from Linear API for a project."""
    from neura.linear.sync import LinearSyncService

    repos = _get_repos(request)
    project_repo = repos["project_repo"]
    issue_repo = repos["linear_issue_repo"]
    state_repo = repos["linear_workflow_state_repo"]
    team_repo = repos["linear_team_repo"]

    if not project_repo or not issue_repo or not state_repo:
        raise HTTPException(503, "Database not available")

    project = await project_repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    # Multi-binding (ADR 0026): sync EVERY linked Linear project/team.
    bindings = await _resolve_linear_scopes(repos, project)

    client = await _get_linear_client(request)

    sync = LinearSyncService(
        issue_repo=issue_repo,
        state_repo=state_repo,
        team_repo=team_repo,
    )

    try:
        await sync.sync_project(
            project=project,
            client=client,
            bindings=bindings or None,
        )
    finally:
        await client.close()

    return {"status": "synced", "project_id": project_id}
