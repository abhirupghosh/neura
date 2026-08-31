"""Org-wide repositories API.

Powers the cross-project "Repositories" tab in the frontend.

* ``GET /api/repos`` — every repo the Neura GitHub App can see,
  left-joined with PR rollups from ``github_prs``. Repos with no cached
  PR data still appear (with zero counts) so a freshly-installed App or
  a repo that has not yet emitted a webhook does not silently disappear
  from the page. Unpaginated (expect tens to low-hundreds of repos at
  most; if the App spans >50 installations or >1000 repos, add a
  cursor parameter — see NEURA-620 PR for the escape hatch). The
  installation→repos walk is Redis-cached for 5 minutes
  (:func:`neura.redis_keys.repos_installation_list`) so steady-state
  page-views don't hit GitHub.
* ``GET /api/repos/prs`` — paginated PR firehose across all repos /
  projects, supporting ``state`` / ``repo`` / ``author`` filters. Uses
  the same opaque base64 cursor format as
  :mod:`neura.server.api_github` so the frontend can swap endpoints
  without changing its pagination loop.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from redis.asyncio import Redis

from neura.config import get_settings
from neura.github.repos_enumerator import (
    AppAccessibleRepo,
    enumerate_app_accessible_repos,
)
from neura.redis_keys import repos_installation_list
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.api_github import (
    GitHubPRResponse,
    GitHubPRSummaryResponse,
    _apply_cursor,
    _decode_cursor,
    _encode_cursor,
    _pr_row_to_response,
    _pr_row_to_summary_response,
    _ts,
)

logger = structlog.get_logger(__name__)

_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


repos_router = APIRouter(
    prefix="/api/repos",
    tags=["repos"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class RepoSummary(BaseModel):
    """One row of the ``GET /api/repos`` rollup.

    Fields are intentionally additive — older frontend clients that
    don't know about ``html_url`` / ``description`` (added in NEURA-620)
    continue to read the rest of the row as before. Counts default to
    zero so repos with no cached PR rows still serialize cleanly.
    """

    repo_full_name: str
    open_pr_count: int = 0
    closed_pr_count: int = 0
    merged_pr_count: int = 0
    total_pr_count: int = 0
    last_activity_at: str | None = None
    linked_project_ids: list[str] = []
    html_url: str | None = None
    description: str | None = None


class GitnexusSnapshotResponse(BaseModel):
    """Nightly GitNexus summary for one repo (clusters + processes, not the raw graph)."""

    repo_full_name: str
    indexed_at: datetime
    last_commit: str | None = None
    stats: dict[str, Any] = {}
    clusters: list[dict[str, Any]] = []
    processes: list[dict[str, Any]] = []


class RepoHubResponse(BaseModel):
    """Per-repo home: GitHub rollup plus GitNexus snapshot freshness."""

    repo: RepoSummary
    gitnexus: GitnexusSnapshotResponse | None = None


class RepoListResponse(BaseModel):
    """Wrapper for the org-wide repo rollup."""

    repos: list[RepoSummary]


class RepoPRListResponse(BaseModel):
    """Paginated org-wide PR list. Mirrors ``GitHubPRListResponse`` exactly."""

    prs: list[GitHubPRResponse]
    next_cursor: str | None = None


class RepoPRSummaryListResponse(BaseModel):
    """Paginated org-wide compact PR list for ``view=summary`` callers."""

    prs: list[GitHubPRSummaryResponse]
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
        html_url=row.get("html_url"),
        description=row.get("description"),
    )


def _merge_app_repos_with_rollups(
    app_repos: list[AppAccessibleRepo],
    rollups: list[dict[str, Any]],
) -> list[RepoSummary]:
    """Left-merge GitHub-App-accessible repos with cached PR rollups.

    Every entry in ``app_repos`` becomes a :class:`RepoSummary` — even
    when there's no matching ``github_prs`` row, which is the common case
    for a freshly-installed App. Rollups for repos the App can't see
    (e.g. an installation was uninstalled but the cache row survived
    thanks to the ``ON DELETE SET NULL`` FK from migration ``048``) are
    appended at the end so the page still shows them; they keep the
    rollup counts but have ``html_url=None`` / ``description=None``.

    Ordering: ``last_activity_at DESC NULLS LAST, repo_full_name ASC``
    — matches the contract the underlying ``list_repos_summary()``
    already used so the UI's "most-recently-active repo first" mental
    model is preserved when both sides have data.
    """
    rollup_by_name: dict[str, dict[str, Any]] = {}
    for raw in rollups:
        name = raw.get("repo_full_name")
        if isinstance(name, str) and name:
            rollup_by_name[name] = raw

    merged: list[RepoSummary] = []
    seen: set[str] = set()

    for app_repo in app_repos:
        rollup = rollup_by_name.get(app_repo.repo_full_name, {})
        merged_row: dict[str, Any] = {
            **rollup,
            "repo_full_name": app_repo.repo_full_name,
            "html_url": app_repo.html_url,
            "description": app_repo.description,
        }
        merged.append(_repo_row_to_summary(merged_row))
        seen.add(app_repo.repo_full_name)

    # Cache rows whose repo is no longer App-accessible — keep them
    # visible so cached PR activity isn't lost from the UI when an
    # installation gets uninstalled.
    for name, raw in rollup_by_name.items():
        if name in seen:
            continue
        merged.append(_repo_row_to_summary(raw))

    def _sort_key(s: RepoSummary) -> tuple[int, str, str]:
        # NULLS LAST: rows with no last_activity_at get bucket 1 so they
        # sort after every non-null row. Within a bucket, sort by name.
        if s.last_activity_at is None:
            return (1, "", s.repo_full_name)
        # ISO-8601 timestamps sort lexically as datetimes, descending.
        return (0, _negate_iso(s.last_activity_at), s.repo_full_name)

    merged.sort(key=_sort_key)
    return merged


def _negate_iso(iso: str) -> str:
    """Return a key that sorts *descending* by ISO-8601 timestamp.

    Python's sort is ascending, so we invert each character against
    its ASCII range. Same trick used elsewhere in the codebase for
    keyset cursors; isolated here so the sort logic above is local
    and unit-testable.
    """
    # 0x7e is '~' — the highest printable ASCII the timestamp will hit.
    return "".join(chr(0x7E - ord(c)) for c in iso)


def _validate_repo_slug(part: str, *, label: str) -> str:
    if not _REPO_SLUG_RE.match(part):
        raise HTTPException(404, f"Unknown {label}")
    return part


def _repo_full_name(owner: str, name: str) -> str:
    return f"{_validate_repo_slug(owner, label='owner')}/{_validate_repo_slug(name, label='repo')}"


def _snapshot_to_response(row: dict[str, Any]) -> GitnexusSnapshotResponse:
    indexed = row.get("indexed_at")
    return GitnexusSnapshotResponse(
        repo_full_name=str(row.get("repo_full_name") or ""),
        indexed_at=indexed
        if isinstance(indexed, datetime)
        else datetime.fromisoformat(str(indexed)),
        last_commit=row.get("last_commit"),
        stats=row.get("stats") if isinstance(row.get("stats"), dict) else {},
        clusters=row.get("clusters") if isinstance(row.get("clusters"), list) else [],
        processes=row.get("processes") if isinstance(row.get("processes"), list) else [],
    )


async def _maybe_get_redis(ctx: Any) -> Any | None:
    """Return a Redis client from the app context, or build one from settings.

    The ``ctx`` object doesn't currently expose a Redis attribute —
    we instantiate per request the same way :mod:`neura.github.app_auth`
    does. Returning ``None`` causes the enumerator to fall back to its
    in-process LRU, which is fine for tests and degraded operation.
    """
    redis_attr = getattr(ctx, "redis", None)
    if redis_attr is not None:
        return redis_attr
    try:
        settings = get_settings()
        return Redis.from_url(settings.REDIS_URL)
    except Exception:  # noqa: BLE001 — Redis is best-effort here
        logger.warning("api_repos.redis_unavailable", exc_info=True)
        return None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@repos_router.get("", response_model=RepoListResponse)
async def list_repos(request: Request) -> RepoListResponse:
    """List every repo the GitHub App can see, with PR rollups merged in.

    This is the org-wide "Repositories" page data source (NEURA-620).
    The endpoint:

    1. Enumerates every repo accessible to the Neura GitHub App across
       all installations. Redis-cached for 5 minutes (key
       ``repos:installation_list:v1``) so steady-state page-views are a
       single Redis ``GET`` — see
       :func:`neura.github.repos_enumerator.enumerate_app_accessible_repos`.
    2. Reads PR rollups (``open_pr_count`` / ``merged_pr_count`` / …)
       from ``github_prs`` via
       :meth:`GitHubPRRepository.list_repos_summary`.
    3. Left-joins the two sets so every App-accessible repo appears,
       with zero counts when no PRs are cached. Cache rows for repos
       the App can no longer see are still surfaced so historical
       activity isn't lost. Sorted by
       ``last_activity_at DESC NULLS LAST, repo_full_name ASC``.

    Returns an empty list (not 503) when the GitHub App is not
    configured — installation enumeration raising
    :class:`~neura.errors.CredentialDecryptionError` is treated as
    "no App, no repos to show" so a fresh deploy without an App still
    serves the page.
    """
    merged = await _load_merged_repos(request)
    return RepoListResponse(repos=merged)


async def _load_merged_repos(request: Request) -> list[RepoSummary]:
    ctx = _ctx(request)
    pr_repo = getattr(ctx, "github_pr_repo", None)
    if pr_repo is None:
        raise HTTPException(503, "GitHub PR cache not available")

    redis = await _maybe_get_redis(ctx)
    try:
        app_repos = await enumerate_app_accessible_repos(
            redis=redis,
            cache_key=repos_installation_list(),
        )
    except Exception:  # noqa: BLE001 — degrade to cache-only on enumeration failure
        logger.warning(
            "api_repos.app_enumeration_failed",
            exc_info=True,
        )
        app_repos = []

    rollups = await pr_repo.list_repos_summary()
    return _merge_app_repos_with_rollups(app_repos, rollups)


@repos_router.get("/prs", response_model=RepoPRListResponse | RepoPRSummaryListResponse)
async def list_repo_prs(
    request: Request,
    state: str = Query("open", pattern="^(open|closed|merged|all)$"),
    repo: str | None = Query(None, description="Filter by owner/name"),
    author: str | None = Query(None, description="Case-insensitive author login substring"),
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = Query(None),
    view: str = Query("full", pattern="^(full|summary)$"),
) -> RepoPRListResponse | RepoPRSummaryListResponse:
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
    decoded = _decode_cursor(cursor) if cursor else None
    summary = view == "summary"
    rows = await pr_repo.list_all(
        state=sql_state,
        repo_full_name=repo,
        author_login=author,
        before_updated_at=decoded[0] if decoded else None,
        before_id=decoded[1] if decoded else None,
        limit=limit + 1,
        summary=summary,
    )

    after_cursor = _apply_cursor(rows, decoded)
    page = after_cursor[:limit]
    next_cursor: str | None = None
    if len(after_cursor) > limit:
        last = page[-1]
        next_cursor = _encode_cursor(last.get("updated_at_remote"), last.get("id", ""))

    if summary:
        return RepoPRSummaryListResponse(
            prs=[_pr_row_to_summary_response(r) for r in page],
            next_cursor=next_cursor,
        )
    return RepoPRListResponse(prs=[_pr_row_to_response(r) for r in page], next_cursor=next_cursor)


@repos_router.get("/{owner}/{name}/hub", response_model=RepoHubResponse)
@repos_router.get("/{owner}/{name}", response_model=RepoHubResponse)
async def get_repo_hub(owner: str, name: str, request: Request) -> RepoHubResponse:
    """One repository view: GitHub rollup plus GitNexus snapshot if indexed.

    ``/hub`` is the public path. Bare ``/{owner}/{name}`` is shadowed in
    production by ``api_router``'s in-memory repo-config stub, which is
    why the frontend must call ``/hub``.
    """
    full_name = _repo_full_name(owner, name)
    merged = await _load_merged_repos(request)
    repo = next((row for row in merged if row.repo_full_name == full_name), None)
    if repo is None:
        raise HTTPException(404, "Repository not found")
    snapshot = None
    snap_repo = getattr(_ctx(request), "gitnexus_snapshot_repo", None)
    if snap_repo is not None:
        row = await snap_repo.get(full_name)
        if row is not None:
            snapshot = _snapshot_to_response(row)
    return RepoHubResponse(repo=repo, gitnexus=snapshot)


@repos_router.get("/{owner}/{name}/gitnexus", response_model=GitnexusSnapshotResponse)
async def get_repo_gitnexus(owner: str, name: str, request: Request) -> GitnexusSnapshotResponse:
    """Nightly GitNexus cluster/process snapshot for a repo."""
    full_name = _repo_full_name(owner, name)
    snap_repo = getattr(_ctx(request), "gitnexus_snapshot_repo", None)
    if snap_repo is None:
        raise HTTPException(503, "GitNexus snapshots are not available")
    row = await snap_repo.get(full_name)
    if row is None:
        raise HTTPException(404, "No GitNexus snapshot yet")
    return _snapshot_to_response(row)
