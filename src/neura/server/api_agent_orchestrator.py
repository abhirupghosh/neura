"""HTTP API for the agent-orchestrator kanban surface (project 013, PR 5).

This router serves the human-facing read side of the agent-orchestrator
substrate: a project-scoped kanban view and a per-ticket timeline drawer.
Writes still flow through the MCP tool surface
(``POST /mcp/agent-orchestrator``).

Three endpoints:

* ``GET /api/projects/{project_id}/board`` — Linear issues for a Neura
  project, each hydrated with the orchestrator overlay (claim status,
  latest progress, open question count, linked repos, recent learning
  count). The frontend's :func:`useAgentOrchestratorOverlay` SWR hook
  polls this every 15s.
* ``GET /api/tickets/{linear_issue_id}/board`` — sub-issue topology
  view: the parent issue + every sub-issue, each with the same overlay.
  Used by ``/tickets/[ticketId]/board``.
* ``GET /api/tickets/{linear_issue_id}/timeline`` — full timeline for
  one ticket (progress + open questions + recent learnings). Used by
  the per-ticket detail drawer.

All overlays are computed in a single batch round-trip per endpoint by
the new ``list_*_for_issues`` helpers on the agent-orchestrator repos.
Falling back to per-issue queries was rejected: kanban refreshes ~ N
issues every 15s and a per-issue query would dominate the pool.

Auth posture: every route sits behind the shared rate-limit +
api-auth dependencies (consistent with ``api_projects.py``). Project
membership is enforced via :func:`require_project_role_for_request`.
Ticket-level routes do **not** require Neura project membership today —
any authenticated caller may read the orchestrator state for any
Linear issue id. Tightening this to "must own one of the linked repos"
is tracked as a follow-up.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

import asyncpg
import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from neura.agent_orchestrator.repositories import (
    TicketClaimRepository,
    TicketLearningRepository,
    TicketProgressRepository,
    TicketQuestionRepository,
    TicketRepoRepository,
)
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import require_project_role_for_request

logger = structlog.get_logger(__name__)

agent_orchestrator_router = APIRouter(
    prefix="/api",
    tags=["agent-orchestrator"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class ClaimOverlay(BaseModel):
    """Per-issue claim slice used by the kanban overlay.

    ``status`` is the union of every state the kanban cares about:

    * ``open`` — no row in ``ticket_claim`` with ``released_at IS NULL``.
    * ``claimed`` — exactly one such row exists.
    * ``released`` — every prior claim is released; rendered as ``open``
      in the 5-column view but the explicit status lets the UI show a
      "recently released" affordance on hover.
    """

    status: str = "open"
    claim_token: str | None = None
    claimed_by_user_id: str | None = None
    claimed_by_user_name: str | None = None
    claimed_at: str | None = None
    last_heartbeat_at: str | None = None
    released_at: str | None = None
    released_reason: str | None = None


class ProgressOverlay(BaseModel):
    """Latest progress slice for one issue — collapsed for card display."""

    summary: str
    created_at: str
    mirrored_to_linear: bool = False
    mirrored_to_slack: bool = False
    slack_thread_ts: str | None = None


class LinearIssueLite(BaseModel):
    """Minimal Linear issue shape used by the agent-orchestrator board.

    Mirrors the subset of fields the frontend kanban card already
    consumes from ``api_linear.get_board``. Keeping the shape thin
    avoids leaking the cache table's full row to the wire.
    """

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
    parent_id: str | None = None
    labels_json: str = ""
    url: str = ""
    sort_order: int = 0
    created_at: str | None = None
    updated_at: str | None = None


class IssueOverlay(BaseModel):
    """Aggregated overlay for one Linear issue.

    Every field is shaped for direct consumption by the kanban card:
    counts are integers (not lists), the claim slice flattens user
    display name out of the repo, and ``linked_repos`` is ``list[str]``
    rather than the full ``TicketRepoLink`` payload.
    """

    linear_issue_id: str = ""
    claim: ClaimOverlay = Field(default_factory=ClaimOverlay)
    latest_progress: ProgressOverlay | None = None
    open_questions_count: int = 0
    linked_repos: list[str] = Field(default_factory=list)
    recent_learnings_count: int = 0


class BoardIssueWithOverlay(BaseModel):
    """One row of the agent-orchestrator board response.

    The frontend renders the issue card from ``issue`` and the
    agent-activity badges from ``overlay``.
    """

    issue: LinearIssueLite
    overlay: IssueOverlay = Field(default_factory=IssueOverlay)


class ProjectBoardResponse(BaseModel):
    """Response shape for ``GET /api/projects/{project_id}/board``.

    ``issues`` is flat (not column-grouped) — the frontend chooses the
    column-mode (Linear states vs Agent activity) and bins client-side.
    This keeps the response cheap for the 15-second poll loop and lets
    the toggle work without re-fetching.
    """

    project_id: str
    issues: list[BoardIssueWithOverlay] = Field(default_factory=list)


class TicketBoardResponse(BaseModel):
    """Response shape for ``GET /api/tickets/{linear_issue_id}/board``.

    ``parent`` is the focal issue; ``sub_issues`` are children. When
    the ``linear_issues`` webhook cache is empty for the requested
    identifier, the endpoint returns a synthetic parent (id +
    identifier, empty title/state) and an empty ``sub_issues`` list so
    the orchestrator overlay (claim, progress, learnings) still
    renders — those rows live in ``agent_orchestrator.*`` independently
    of the cache.
    """

    parent: BoardIssueWithOverlay
    sub_issues: list[BoardIssueWithOverlay] = Field(default_factory=list)


class TeamSummary(BaseModel):
    """Minimal Linear team summary used by the team picker + team-board header."""

    id: str
    name: str
    key: str = ""
    issue_count: int = 0


class TeamListResponse(BaseModel):
    """Response shape for ``GET /api/teams/board`` — list of teams with cached issues."""

    teams: list[TeamSummary] = Field(default_factory=list)


class TeamBoardIssueRow(BaseModel):
    """One row of the team-board response.

    Mirrors :class:`BoardIssueWithOverlay` but carries an extra
    ``child_count`` so the frontend can render a "5 sub-issues →"
    affordance and switch the click-handler to drill into the
    per-ticket board instead of opening the timeline drawer in place.
    """

    issue: LinearIssueLite
    overlay: IssueOverlay = Field(default_factory=IssueOverlay)
    child_count: int = 0


class TeamBoardResponse(BaseModel):
    """Response shape for ``GET /api/teams/{team_id}/board``.

    ``team`` echoes the team header (name / key / cached-issue count) so
    the frontend can render the team-switcher dropdown header without a
    second round-trip. ``issues`` is the flat list of **root** issues
    (``parent_id IS NULL``) for the team — sub-issues are deliberately
    omitted; the user drills into them via the per-ticket board.
    """

    team: TeamSummary
    issues: list[TeamBoardIssueRow] = Field(default_factory=list)


class TimelineProgressEntry(BaseModel):
    id: str
    summary: str
    details: str | None = None
    created_at: str
    agent_user_id: str | None = None
    mirrored_to_linear: bool = False
    mirrored_to_slack: bool = False
    slack_thread_ts: str | None = None
    slack_channel: str | None = None
    linear_comment_id: str | None = None


class TimelineQuestionEntry(BaseModel):
    question_id: str
    prompt: str
    created_at: str
    slack_message_ts: str | None = None


class TimelineLearningEntry(BaseModel):
    id: str
    kind: str
    severity: str
    title: str | None = None
    body: str
    tags: list[str] = Field(default_factory=list)
    created_at: str


class TimelineResponse(BaseModel):
    linear_issue_id: str
    progress: list[TimelineProgressEntry] = Field(default_factory=list)
    open_questions: list[TimelineQuestionEntry] = Field(default_factory=list)
    learnings: list[TimelineLearningEntry] = Field(default_factory=list)


class ClaimHistoryEntry(BaseModel):
    """One claim row (active or released) for the per-ticket history view.

    Mirrors the columns the drawer renders: who held it, when, when /
    why they released. ``claimed_by_user_name`` is best-effort hydrated
    from the ``users`` table; absent name falls back to the bare uuid on
    the client so legacy agent ids don't blank out the row.
    """

    id: str
    claim_token: str
    claimed_by_user_id: str
    claimed_by_user_name: str | None = None
    claimed_at: str
    last_heartbeat_at: str
    released_at: str | None = None
    released_reason: str | None = None
    claim_ttl_seconds: int = 1800


class ClaimHistoryResponse(BaseModel):
    """Response shape for ``GET /api/tickets/{linear_issue_id}/claim-history``.

    ``entries`` is newest-first (matches the repo's ``ORDER BY claimed_at
    DESC``). ``source`` is a fixed string callers can render as a
    "source: Postgres" provenance footer so users can verify at a glance
    that the numbers are coming from the canonical state, not a stale
    proxy. ``fetched_at`` is the server-side timestamp at which the rows
    were read, also for the provenance line.
    """

    linear_issue_id: str
    entries: list[ClaimHistoryEntry] = Field(default_factory=list)
    source: str = "agent_orchestrator.ticket_claim"
    fetched_at: str = ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_project_repo(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "project_repo", None) if ctx else None
    if not repo:
        raise HTTPException(503, "Project repository not available")
    return repo


def _get_linear_issue_repo(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "linear_issue_repo", None) if ctx else None
    if not repo:
        raise HTTPException(503, "Linear issue repository not available")
    return repo


def _get_linear_team_repo(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "linear_team_repo", None) if ctx else None
    if not repo:
        raise HTTPException(503, "Linear team repository not available")
    return repo


def _get_user_repo(request: Request) -> Any | None:
    ctx = getattr(request.app.state, "ctx", None)
    return getattr(ctx, "user_repo", None) if ctx else None


async def _resolve_linear_scopes(
    request: Request,
    project: dict[str, Any],
) -> list[tuple[str, str]]:
    """Every (linear_project_id, linear_team_id) bound to a project.

    Multi-binding (ADR 0026): reads the canonical ``project_integrations``
    rows, falling back to the project row's legacy single-value columns.
    """
    ctx = getattr(request.app.state, "ctx", None)
    int_repo = getattr(ctx, "project_integration_repo", None) if ctx else None
    if int_repo is not None:
        from neura.projects.integrations import list_linear_integrations

        cfgs = await list_linear_integrations(int_repo, project.get("project_id", ""))
        # De-dup identical bindings: the dropped UNIQUE constraint (ADR 0026)
        # lets a project hold two identical Linear bindings; querying each
        # twice would pool every issue twice.
        seen: set[tuple[str, str]] = set()
        scopes: list[tuple[str, str]] = []
        for c in cfgs:
            pair = (c.linear_project_id, c.linear_team_id)
            if pair not in seen:
                seen.add(pair)
                scopes.append(pair)
        if scopes:
            return scopes
    legacy_project = project.get("linear_project_id") or ""
    legacy_team = project.get("linear_team_id") or ""
    if legacy_project or legacy_team:
        return [(legacy_project, legacy_team)]
    return []


async def _get_orchestrator_pool(request: Request) -> asyncpg.Pool:
    """Return the agent-orchestrator asyncpg pool.

    Resolution order: ``ctx.orchestrator_pool`` for tests, then the
    dedicated ``agent_orchestrator.pool`` (resolves DSN from
    ``AGENT_ORCHESTRATOR_DATABASE_URL`` → ``DATABASE_URL``). When
    neither is wired we 503 — the board can't render without DB access.

    Note: this used to fall back to ``agent_workbench.pool``, but that
    pool resolves to ``DESIGN_SYSTEM_DATABASE_URL`` (the design_system
    database). The ``agent_orchestrator`` schema lives in the main app
    database (where Alembic ran), not the design_system one. PR #189
    landed the dedicated pool for the MCP path; this function was
    missed in that diff and surfaced the same
    ``relation "agent_orchestrator.ticket_claim" does not exist`` on
    every kanban request.
    """
    ctx = getattr(request.app.state, "ctx", None)
    pool = getattr(ctx, "orchestrator_pool", None) if ctx else None
    if pool is not None:
        return pool
    try:
        from neura.agent_orchestrator.pool import get_pool

        return await get_pool()
    except Exception as exc:  # noqa: BLE001 — surface clean 503
        logger.warning("agent_orchestrator.pool_unavailable", exc_info=True)
        raise HTTPException(503, "Agent-orchestrator database not configured") from exc


def _isoformat(dt: Any) -> str | None:
    """Best-effort isoformat that handles ``None`` and naïve datetimes."""
    if dt is None:
        return None
    iso = getattr(dt, "isoformat", None)
    if callable(iso):
        return iso()
    return str(dt)


def _issue_row_to_lite(row: dict) -> LinearIssueLite:
    """Convert a ``linear_issues`` cache row to the lite shape."""
    return LinearIssueLite(
        id=row.get("id", ""),
        identifier=row.get("identifier", "") or "",
        title=row.get("title", "") or "",
        description=row.get("description"),
        state_id=row.get("state_id", "") or "",
        state_name=row.get("state_name", "") or "",
        state_type=row.get("state_type", "") or "",
        assignee_id=row.get("assignee_id", "") or "",
        assignee_name=row.get("assignee_name", "") or "",
        priority=int(row.get("priority", 0) or 0),
        project_id=row.get("project_id", "") or "",
        team_id=row.get("team_id", "") or "",
        parent_id=row.get("parent_id"),
        labels_json=row.get("labels_json", "") or "",
        url=row.get("url", "") or "",
        sort_order=int(row.get("sort_order", 0) or 0),
        created_at=_isoformat(row.get("created_at")),
        updated_at=_isoformat(row.get("updated_at")),
    )


def _summary_or_model(payload: BaseModel, *, summary: bool) -> BaseModel | JSONResponse:
    """Omit ``None`` fields only for opt-in compact summary responses."""
    if summary:
        return JSONResponse(content=payload.model_dump(mode="json", exclude_none=True))
    return payload


async def _build_overlay_map(
    pool: asyncpg.Pool,
    linear_issue_ids: list[str],
    *,
    user_repo: Any | None = None,
) -> dict[str, IssueOverlay]:
    """Compute the per-issue overlay for a batch of Linear issues.

    One round-trip per repository — five in total. Empty / missing
    rows degrade to the "cold ticket" overlay (``open`` claim, no
    progress, zero counts, empty repos list).
    """
    if not linear_issue_ids:
        return {}

    claim_repo = TicketClaimRepository(pool)
    progress_repo = TicketProgressRepository(pool)
    question_repo = TicketQuestionRepository(pool)
    repo_repo = TicketRepoRepository(pool)
    learning_repo = TicketLearningRepository(pool)

    claims = await claim_repo.list_active_for_issues(linear_issue_ids)
    progress = await progress_repo.latest_for_issues(linear_issue_ids)
    open_q = await question_repo.count_open_for_issues(linear_issue_ids)
    repos = await repo_repo.list_for_issues(linear_issue_ids)
    learnings = await learning_repo.count_recent_for_issues(linear_issue_ids)

    # Best-effort name resolution. We never block the overlay on a
    # missing user_repo — agents that pre-date the users table just
    # surface as the bare uuid.
    name_cache: dict[str, str] = {}
    if user_repo is not None:
        for claim in claims.values():
            uid = claim.claimed_by_user_id
            if uid and uid not in name_cache:
                try:
                    user = await user_repo.get_by_id(uid)
                except Exception:  # noqa: BLE001 — name lookup is non-fatal
                    user = None
                if user is not None:
                    name_cache[uid] = (
                        getattr(user, "name", None) or getattr(user, "email", None) or uid
                    )

    overlay_map: dict[str, IssueOverlay] = {}
    for issue_id in linear_issue_ids:
        claim_obj = claims.get(issue_id)
        if claim_obj is None:
            claim_overlay = ClaimOverlay(status="open")
        else:
            claim_overlay = ClaimOverlay(
                status="claimed",
                claim_token=claim_obj.claim_token,
                claimed_by_user_id=claim_obj.claimed_by_user_id,
                claimed_by_user_name=name_cache.get(claim_obj.claimed_by_user_id),
                claimed_at=_isoformat(claim_obj.claimed_at),
                last_heartbeat_at=_isoformat(claim_obj.last_heartbeat_at),
                released_at=_isoformat(claim_obj.released_at),
                released_reason=claim_obj.released_reason,
            )

        prog_obj = progress.get(issue_id)
        progress_overlay = None
        if prog_obj is not None:
            progress_overlay = ProgressOverlay(
                summary=prog_obj.summary,
                created_at=_isoformat(prog_obj.created_at) or "",
                mirrored_to_linear=prog_obj.mirrored_to_linear,
                mirrored_to_slack=prog_obj.mirrored_to_slack,
                slack_thread_ts=prog_obj.slack_thread_ts,
            )

        overlay_map[issue_id] = IssueOverlay(
            linear_issue_id=issue_id,
            claim=claim_overlay,
            latest_progress=progress_overlay,
            open_questions_count=int(open_q.get(issue_id, 0)),
            linked_repos=list(repos.get(issue_id, [])),
            recent_learnings_count=int(learnings.get(issue_id, 0)),
        )

    return overlay_map


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@agent_orchestrator_router.get(
    "/projects/{project_id}/board",
    response_model=ProjectBoardResponse,
)
async def get_project_board(
    project_id: str,
    request: Request,
    view: Literal["summary"] | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=500),
) -> ProjectBoardResponse:
    """Return Linear issues for a project, each with the orchestrator overlay.

    The frontend picks the column-mode (Linear-states vs Agent-activity)
    and bins issues client-side from the flat ``issues`` list. The
    overlay batch runs in five queries regardless of issue count.
    """
    await require_project_role_for_request(request, project_id, "viewer", not_found_on_denied=True)
    project_repo = _get_project_repo(request)
    issue_repo = _get_linear_issue_repo(request)

    project = await project_repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    # Multi-binding (ADR 0026): pool issues across every linked Linear scope.
    scopes = await _resolve_linear_scopes(request, project)
    summary = view == "summary"
    issue_rows: list[dict] = []
    for linear_project_id, linear_team_id in scopes:
        if linear_project_id:
            if summary and hasattr(issue_repo, "list_summaries_by_project"):
                issue_rows.extend(
                    await issue_repo.list_summaries_by_project(linear_project_id, limit=limit)
                )
            else:
                issue_rows.extend(await issue_repo.list_by_project(linear_project_id, limit=limit))
        elif linear_team_id:
            if summary and hasattr(issue_repo, "list_summaries_by_team"):
                issue_rows.extend(
                    await issue_repo.list_summaries_by_team(linear_team_id, limit=limit)
                )
            else:
                issue_rows.extend(await issue_repo.list_by_team(linear_team_id, limit=limit))

    # Overlapping bindings (project-scoped + a team containing it) can surface
    # the same issue twice; de-dup by id so each card appears once.
    _seen_ids: set[str] = set()
    _deduped_rows: list[dict] = []
    for _r in issue_rows:
        _rid = _r.get("id", "")
        if _rid and _rid in _seen_ids:
            continue
        if _rid:
            _seen_ids.add(_rid)
        _deduped_rows.append(_r)
    issue_rows = _deduped_rows

    issues = [_issue_row_to_lite(r) for r in issue_rows]
    if summary:
        for issue in issues:
            issue.description = None

    pool = await _get_orchestrator_pool(request)
    overlay = await _build_overlay_map(
        pool,
        [i.id for i in issues],
        user_repo=_get_user_repo(request),
    )

    response = ProjectBoardResponse(
        project_id=project_id,
        issues=[
            BoardIssueWithOverlay(
                issue=i,
                overlay=overlay.get(i.id, IssueOverlay(linear_issue_id=i.id)),
            )
            for i in issues
        ],
    )
    return _summary_or_model(response, summary=summary)


@agent_orchestrator_router.get(
    "/tickets/{linear_issue_id}/board",
    response_model=TicketBoardResponse,
)
async def get_ticket_board(
    linear_issue_id: str,
    request: Request,
    view: Literal["summary"] | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=500),
) -> TicketBoardResponse:
    """Return the parent + sub-issues for one Linear ticket.

    Useful for an epic-scoped board where every sub-issue is a Linear
    child of the focal ``linear_issue_id``. The overlay batch covers
    parent + every sub-issue in one round-trip.

    Sub-issues are pulled from the ``linear_issues`` cache by joining
    on ``parent_id``. If the cache has no ``parent_id`` column yet we
    degrade to an empty sub-issue list rather than 500.
    """
    issue_repo = _get_linear_issue_repo(request)
    summary = view == "summary"
    if summary and hasattr(issue_repo, "get_summary"):
        parent_row = await issue_repo.get_summary(linear_issue_id)
    else:
        parent_row = await issue_repo.get(linear_issue_id)
    if not parent_row:
        # Cache miss is not a 404: the orchestrator stores rows keyed
        # on ``linear_issue_id`` (the human identifier) independently
        # of the Linear webhook cache. Synthesise a minimal parent so
        # the page renders the overlay (claim, progress, learnings)
        # the agent already wrote, even before the issue lands in the
        # cache. The frontend already tolerates empty title/state.
        parent_row = {
            "id": linear_issue_id,
            "identifier": linear_issue_id,
            "title": "",
            "state_type": "",
        }

    sub_rows: list[dict] = []
    # The cache table may or may not carry parent_id depending on schema
    # version. Probe defensively so the board renders even on an older
    # schema; sub_issues will simply be empty in that case.
    try:
        if summary and hasattr(issue_repo, "list_child_summaries"):
            sub_rows = await issue_repo.list_child_summaries(linear_issue_id, limit=limit)
        else:
            sql = f"SELECT * FROM {issue_repo.TABLE} WHERE parent_id = %s ORDER BY sort_order"
            values: list[object] = [linear_issue_id]
            if limit is not None:
                sql += " LIMIT %s"
                values.append(limit)
            sub_rows = await issue_repo._execute(sql, tuple(values))
    except Exception:  # noqa: BLE001 — fall through to empty sub_issues
        logger.debug(
            "agent_orchestrator.parent_id_unavailable",
            linear_issue_id=linear_issue_id,
        )
        sub_rows = []

    parent = _issue_row_to_lite(parent_row)
    sub_issues = [_issue_row_to_lite(r) for r in sub_rows]
    if summary:
        parent.description = None
        for issue in sub_issues:
            issue.description = None
    all_ids = [parent.id, *(s.id for s in sub_issues)]

    pool = await _get_orchestrator_pool(request)
    overlay = await _build_overlay_map(
        pool,
        all_ids,
        user_repo=_get_user_repo(request),
    )

    response = TicketBoardResponse(
        parent=BoardIssueWithOverlay(
            issue=parent,
            overlay=overlay.get(parent.id, IssueOverlay(linear_issue_id=parent.id)),
        ),
        sub_issues=[
            BoardIssueWithOverlay(
                issue=s,
                overlay=overlay.get(s.id, IssueOverlay(linear_issue_id=s.id)),
            )
            for s in sub_issues
        ],
    )
    return _summary_or_model(response, summary=summary)


@agent_orchestrator_router.get(
    "/teams/board",
    response_model=TeamListResponse,
)
async def list_teams_for_board(request: Request) -> TeamListResponse:
    """List every Linear team that has at least one cached issue.

    Powers the team-switcher dropdown on the central ``/board`` surface.
    The endpoint joins ``linear_teams`` against ``linear_issues`` so
    teams without any cached issues are filtered out — surfacing an
    empty team in the picker would dead-end the user.

    Falls back to the simple ``list_all`` + per-team count path when the
    repo does not expose the optimised aggregate query (older test
    doubles + non-Postgres dialects).
    """
    team_repo = _get_linear_team_repo(request)
    issue_repo = _get_linear_issue_repo(request)

    # Single GROUP BY query is the fast path. Fall back to a Python
    # join when the underlying repo doesn't speak that dialect — keeps
    # ``_FakeLinearTeamRepo`` tests trivially happy without leaking SQL
    # into the test surface.
    rows: list[dict] = []
    aggregate = getattr(team_repo, "list_with_issue_counts", None)
    if callable(aggregate):
        try:
            rows = await aggregate()
        except Exception:  # noqa: BLE001 — fall through to manual join
            logger.warning(
                "team_board.aggregate_unavailable",
                exc_info=True,
            )
            rows = []
    if not rows:
        teams = await team_repo.list_all()
        rows = []
        for t in teams:
            team_issues = await issue_repo.list_by_team(t.get("id", ""))
            rows.append({**t, "issue_count": len(team_issues)})

    teams_out = [
        TeamSummary(
            id=r.get("id", ""),
            name=r.get("name", "") or "",
            key=r.get("key", "") or "",
            issue_count=int(r.get("issue_count", 0) or 0),
        )
        for r in rows
        if int(r.get("issue_count", 0) or 0) > 0
    ]
    teams_out.sort(key=lambda t: t.name.lower())
    return TeamListResponse(teams=teams_out)


@agent_orchestrator_router.get(
    "/teams/{team_id}/board",
    response_model=TeamBoardResponse,
)
async def get_team_board(
    team_id: str,
    request: Request,
    view: Literal["summary"] | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=500),
) -> TeamBoardResponse:
    """Return root issues for a Linear team with the orchestrator overlay.

    Only issues where ``parent_id`` is NULL / empty surface here —
    sub-issues belong on the per-ticket board (``/tickets/{id}/board``)
    which the user drills into via the ``child_count`` chip on the
    parent card. Each row carries ``child_count`` so the frontend can
    branch the card click between "open drawer" and "drill in".

    404 when the team is not in the ``linear_teams`` cache — the cache
    is populated by the Linear webhook adapter and is the authoritative
    source of truth for which teams the user may pick.
    """
    team_repo = _get_linear_team_repo(request)
    issue_repo = _get_linear_issue_repo(request)

    # Resolve the team — 404 on cache miss so the picker can't dead-end
    # on a stale teamId in the URL bar.
    team_row: dict | None = None
    teams = await team_repo.list_all()
    for t in teams:
        if t.get("id") == team_id:
            team_row = t
            break
    if team_row is None:
        raise HTTPException(404, "Team not found")

    summary = view == "summary"
    if summary and hasattr(issue_repo, "list_team_root_summaries_with_child_counts"):
        root_rows = await issue_repo.list_team_root_summaries_with_child_counts(
            team_id,
            limit=limit,
        )
        total_issues = await issue_repo.count_filtered(team_id=team_id)
        child_counts = {r.get("id", ""): int(r.get("child_count", 0) or 0) for r in root_rows}
    else:
        all_team_issues = await issue_repo.list_by_team(team_id)

        # Root issues: parent_id is NULL or empty string. The webhook cache
        # stores both forms depending on Linear API version, so the filter
        # has to tolerate both.
        root_rows = [r for r in all_team_issues if not r.get("parent_id")]
        if limit is not None:
            root_rows = root_rows[:limit]

        # child_count per root: count direct children with parent_id == root.id.
        child_counts = {}
        for r in all_team_issues:
            parent_id = r.get("parent_id")
            if parent_id:
                child_counts[parent_id] = child_counts.get(parent_id, 0) + 1
        total_issues = len(all_team_issues)

    issues = [_issue_row_to_lite(r) for r in root_rows]
    if summary:
        for issue in issues:
            issue.description = None

    pool = await _get_orchestrator_pool(request)
    overlay = await _build_overlay_map(
        pool,
        [i.id for i in issues],
        user_repo=_get_user_repo(request),
    )

    response = TeamBoardResponse(
        team=TeamSummary(
            id=team_row.get("id", "") or "",
            name=team_row.get("name", "") or "",
            key=team_row.get("key", "") or "",
            issue_count=total_issues,
        ),
        issues=[
            TeamBoardIssueRow(
                issue=i,
                overlay=overlay.get(i.id, IssueOverlay(linear_issue_id=i.id)),
                child_count=child_counts.get(i.id, 0),
            )
            for i in issues
        ],
    )
    return _summary_or_model(response, summary=summary)


@agent_orchestrator_router.get(
    "/tickets/{linear_issue_id}/timeline",
    response_model=TimelineResponse,
)
async def get_ticket_timeline(
    linear_issue_id: str,
    request: Request,
) -> TimelineResponse:
    """Return the per-ticket detail drawer payload.

    Three lists:

    * ``progress`` — latest 50 ``ticket_progress`` rows, newest first,
      including the mirror-state flags so the UI can render a "✅ mirrored"
      vs "⚠️ skipped" indicator next to each entry.
    * ``open_questions`` — every unanswered, unreleased
      ``ticket_question`` for this ticket (ordered oldest-first so the
      assignee sees the original ask).
    * ``learnings`` — latest 10 ``ticket_learning`` rows for context.
    """
    pool = await _get_orchestrator_pool(request)

    progress_repo = TicketProgressRepository(pool)
    question_repo = TicketQuestionRepository(pool)
    learning_repo = TicketLearningRepository(pool)

    progress_rows = await progress_repo.list_for_issue(linear_issue_id, limit=50)
    open_qs = await question_repo.list_open_for_issue(linear_issue_id)
    learning_rows = await learning_repo.list_recent_for_issue(linear_issue_id, limit=10)

    return TimelineResponse(
        linear_issue_id=linear_issue_id,
        progress=[
            TimelineProgressEntry(
                id=p.id,
                summary=p.summary,
                details=p.details,
                created_at=_isoformat(p.created_at) or "",
                agent_user_id=p.agent_user_id,
                mirrored_to_linear=p.mirrored_to_linear,
                mirrored_to_slack=p.mirrored_to_slack,
                slack_thread_ts=p.slack_thread_ts,
                slack_channel=p.slack_channel,
                linear_comment_id=p.linear_comment_id,
            )
            for p in progress_rows
        ],
        open_questions=[
            TimelineQuestionEntry(
                question_id=q.question_id,
                prompt=q.prompt,
                created_at=_isoformat(q.created_at) or "",
                slack_message_ts=q.slack_message_ts,
            )
            for q in open_qs
        ],
        learnings=[
            TimelineLearningEntry(
                id=lr.id,
                kind=lr.kind,
                severity=lr.severity,
                title=lr.title,
                body=lr.body,
                tags=list(lr.tags or []),
                created_at=_isoformat(lr.created_at) or "",
            )
            for lr in learning_rows
        ],
    )


@agent_orchestrator_router.get(
    "/tickets/{linear_issue_id}/claim-history",
    response_model=ClaimHistoryResponse,
)
async def get_ticket_claim_history(
    linear_issue_id: str,
    request: Request,
    limit: int = 50,
) -> ClaimHistoryResponse:
    """Return every claim row (active + released) for one Linear ticket.

    Sources directly from ``agent_orchestrator.ticket_claim`` — the
    canonical state of "who holds this ticket". A new row is inserted on
    every successful ``claim_ticket`` because the unique partial index
    ``uq_ticket_claim_active`` only covers ``released_at IS NULL``;
    released rows live forever, so the table is the natural per-ticket
    audit log.

    The response carries a ``source`` + ``fetched_at`` pair so the
    frontend can render a "source: Postgres @ <ts>" provenance footer.
    """
    pool = await _get_orchestrator_pool(request)
    claim_repo = TicketClaimRepository(pool)
    user_repo = _get_user_repo(request)

    # Cap to a defensive upper bound — the partial index protects writes
    # but the UI is happy with the most-recent 200 even on a hot ticket.
    bounded_limit = max(1, min(int(limit), 200))
    history = await claim_repo.list_all_for_issue(linear_issue_id, limit=bounded_limit)

    # Best-effort name resolution mirrors the overlay path. We cache by
    # user_id so re-claims by the same user only hit the user_repo once.
    name_cache: dict[str, str] = {}
    if user_repo is not None:
        for claim in history:
            uid = claim.claimed_by_user_id
            if uid and uid not in name_cache:
                try:
                    user = await user_repo.get_by_id(uid)
                except Exception:  # noqa: BLE001 — name lookup is non-fatal
                    user = None
                if user is not None:
                    name_cache[uid] = (
                        getattr(user, "name", None) or getattr(user, "email", None) or uid
                    )

    entries = [
        ClaimHistoryEntry(
            id=claim.id,
            claim_token=claim.claim_token,
            claimed_by_user_id=claim.claimed_by_user_id,
            claimed_by_user_name=name_cache.get(claim.claimed_by_user_id),
            claimed_at=_isoformat(claim.claimed_at) or "",
            last_heartbeat_at=_isoformat(claim.last_heartbeat_at) or "",
            released_at=_isoformat(claim.released_at),
            released_reason=claim.released_reason,
            claim_ttl_seconds=claim.claim_ttl_seconds,
        )
        for claim in history
    ]

    return ClaimHistoryResponse(
        linear_issue_id=linear_issue_id,
        entries=entries,
        source="agent_orchestrator.ticket_claim",
        fetched_at=datetime.now(UTC).isoformat(),
    )


__all__ = ["agent_orchestrator_router"]
