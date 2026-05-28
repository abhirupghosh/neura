"""Org-wide repositories API.

Aggregates across all projects that have a cached GitHub PR row in
``github_prs`` to power the cross-project "Repositories" tab in the
frontend.

* ``GET /api/repos`` — distinct repos with rollup counts and the
  projects that have linked each repo. Unpaginated (expect tens of repos
  at most).
* ``GET /api/repos/prs`` — paginated PR firehose across all repos /
  projects, supporting ``state`` / ``repo`` / ``author`` filters. Uses
  the same opaque base64 cursor format as
  :mod:`neura.server.api_github` so the frontend can swap endpoints
  without changing its pagination loop.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.api_github import (
    GitHubPRResponse,
    _apply_cursor,
    _decode_cursor,
    _encode_cursor,
    _pr_row_to_response,
    _ts,
)

logger = structlog.get_logger(__name__)


repos_router = APIRouter(
    prefix="/api/repos",
    tags=["repos"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class RepoSummary(BaseModel):
    """One row of the ``GET /api/repos`` rollup."""

    repo_full_name: str
    open_pr_count: int = 0
    closed_pr_count: int = 0
    merged_pr_count: int = 0
    total_pr_count: int = 0
    last_activity_at: str | None = None
    linked_project_ids: list[str] = []


class RepoListResponse(BaseModel):
    """Wrapper for the org-wide repo rollup."""

    repos: list[RepoSummary]


class RepoPRListResponse(BaseModel):
    """Paginated org-wide PR list. Mirrors ``GitHubPRListResponse`` exactly."""

    prs: list[GitHubPRResponse]
    next_cursor: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ctx(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    if ctx is None:
        raise HTTPException(503, "Application context not available")
    return ctx


def _repo_row_to_summary(row: dict[str, Any]) -> RepoSummary:
    raw_ids = row.get("linked_project_ids") or []
    # ``array_agg`` can return tuples from asyncpg or lists from psycopg —
    # normalize so the Pydantic model always sees ``list[str]``.
    linked_project_ids = [str(x) for x in raw_ids if x is not None]
    last_activity = row.get("last_activity_at")
    return RepoSummary(
        repo_full_name=row.get("repo_full_name", "") or "",
        open_pr_count=int(row.get("open_pr_count", 0) or 0),
        closed_pr_count=int(row.get("closed_pr_count", 0) or 0),
        merged_pr_count=int(row.get("merged_pr_count", 0) or 0),
        total_pr_count=int(row.get("total_pr_count", 0) or 0),
        last_activity_at=_ts(last_activity)
        if isinstance(last_activity, datetime)
        else (last_activity if last_activity is None else str(last_activity)),
        linked_project_ids=linked_project_ids,
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@repos_router.get("", response_model=RepoListResponse)
async def list_repos(request: Request) -> RepoListResponse:
    """List every cached repo with rollup counts and linked project ids.

    Read-only org-wide view — the ``api_auth_dependency`` already gates
    access, so no per-project authorization is enforced here. The repo
    method returns rows ordered by ``last_activity_at DESC NULLS LAST``;
    we forward that order to the client.
    """
    ctx = _ctx(request)
    pr_repo = getattr(ctx, "github_pr_repo", None)
    if pr_repo is None:
        raise HTTPException(503, "GitHub PR cache not available")

    rows = await pr_repo.list_repos_summary()
    return RepoListResponse(repos=[_repo_row_to_summary(r) for r in rows])


@repos_router.get("/prs", response_model=RepoPRListResponse)
async def list_repo_prs(
    request: Request,
    state: str = Query("open", pattern="^(open|closed|merged|all)$"),
    repo: str | None = Query(None, description="Filter by owner/name"),
    author: str | None = Query(None, description="Case-insensitive author login substring"),
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = Query(None),
) -> RepoPRListResponse:
    """Org-wide paginated PR firehose with optional ``state`` / ``repo`` / ``author`` filters.

    Pagination uses the same base64 keyset cursor as
    :func:`neura.server.api_github.list_prs` so the frontend's existing
    pagination loop works unchanged. Ordering is
    ``updated_at_remote DESC NULLS LAST, id DESC``.
    """
    ctx = _ctx(request)
    pr_repo = getattr(ctx, "github_pr_repo", None)
    if pr_repo is None:
        raise HTTPException(503, "GitHub PR cache not available")

    sql_state = state if state != "all" else None
    rows = await pr_repo.list_all(
        state=sql_state,
        repo_full_name=repo,
        author_login=author,
    )

    decoded = _decode_cursor(cursor) if cursor else None
    after_cursor = _apply_cursor(rows, decoded)
    page = after_cursor[:limit]
    next_cursor: str | None = None
    if len(after_cursor) > limit:
        last = page[-1]
        next_cursor = _encode_cursor(last.get("updated_at_remote"), last.get("id", ""))

    return RepoPRListResponse(
        prs=[_pr_row_to_response(r) for r in page],
        next_cursor=next_cursor,
    )
