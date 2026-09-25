"""GitHub PR + Issues cache API.

Mirrors :mod:`neura.server.api_linear` for the GitHub side:

* ``GET /api/projects/{project_id}/prs`` — paginated list with state +
  cursor filters; denormalized counts are inlined so the frontend list
  view doesn't need an N+1 fetch.
* ``GET /api/projects/{project_id}/prs/{pr_number}`` — single PR detail.
  Optional ``?repo=owner/name`` disambiguates the rare case where a
  single project links to multiple repos (the natural key is
  ``(project_id, repo_full_name, pr_number)`` — see Phase 1 risk #1).
* ``GET /api/projects/{project_id}/prs/{pr_number}/comments`` — flat
  comment list grouped by ``kind``.
* ``GET /api/projects/{project_id}/issues`` — paginated plain Issues
  (Linear replacement Phase A); PRs are never in this table.
* ``GET /api/projects/{project_id}/issues/{issue_number}`` — issue detail.
* ``GET /api/projects/{project_id}/issues/{issue_number}/comments`` —
  plain-issue conversation comments.
* ``POST /api/github/sync/{project_id}`` — kick off PR + Issues backfill
  in a background task; returns ``{"status": "queued"}`` immediately.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Any

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

logger = structlog.get_logger(__name__)


# Mounted under /api/projects so the project-scoped routes share the
# same auth + rate-limit stack as the rest of the project API.
github_project_router = APIRouter(
    prefix="/api/projects",
    tags=["github"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

# Mounted under /api/github so the cross-cutting sync trigger is
# discoverable without nesting under a specific project_id in the URL.
github_router = APIRouter(
    prefix="/api/github",
    tags=["github"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class GitHubPRResponse(BaseModel):
    """A cached PR row, with denormalized counts inlined for the list view."""

    id: str
    project_id: str
    repo_full_name: str
    pr_number: int
    title: str = ""
    body: str | None = None
    state: str = "open"
    draft: bool = False
    author_login: str = ""
    author_avatar_url: str = ""
    base_branch: str = ""
    head_branch: str = ""
    additions: int = 0
    deletions: int = 0
    changed_files: int = 0
    comment_count: int = 0
    review_comment_count: int = 0
    review_count: int = 0
    labels_json: str = ""
    url: str = ""
    created_at_remote: str | None = None
    updated_at_remote: str | None = None
    merged_at_remote: str | None = None
    closed_at_remote: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class GitHubPRSummaryResponse(BaseModel):
    """A compact cached PR row for opt-in list views."""

    id: str
    project_id: str
    repo_full_name: str
    pr_number: int
    title: str = ""
    state: str = "open"
    draft: bool = False
    author_login: str = ""
    author_avatar_url: str = ""
    base_branch: str = ""
    head_branch: str = ""
    additions: int = 0
    deletions: int = 0
    changed_files: int = 0
    comment_count: int = 0
    review_comment_count: int = 0
    review_count: int = 0
    url: str = ""
    created_at_remote: str | None = None
    updated_at_remote: str | None = None
    merged_at_remote: str | None = None
    closed_at_remote: str | None = None


class GitHubPRListResponse(BaseModel):
    """Paginated list response."""

    prs: list[GitHubPRResponse]
    next_cursor: str | None = None


class GitHubPRSummaryListResponse(BaseModel):
    """Paginated compact list response for ``view=summary`` callers."""

    prs: list[GitHubPRSummaryResponse]
    next_cursor: str | None = None


class GitHubPRCommentResponse(BaseModel):
    """A cached PR comment row across the three GitHub surfaces."""

    id: str
    pr_id: str
    github_comment_id: int
    kind: str
    author_login: str = ""
    author_avatar_url: str = ""
    body: str = ""
    path: str | None = None
    diff_hunk: str | None = None
    state: str | None = None
    url: str = ""
    created_at_remote: str | None = None
    updated_at_remote: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class GitHubPRCommentsResponse(BaseModel):
    """Comments for a PR grouped by ``kind`` for the detail panel."""

    issue_comments: list[GitHubPRCommentResponse] = []
    review_comments: list[GitHubPRCommentResponse] = []
    reviews: list[GitHubPRCommentResponse] = []
    next_cursor: str | None = None


class GitHubSyncResponse(BaseModel):
    """Background-task acknowledgement."""

    status: str
    project_id: str


class GitHubIssueResponse(BaseModel):
    """A cached plain GitHub Issue row."""

    id: str
    project_id: str
    repo_full_name: str
    issue_number: int
    github_id: int | None = None
    node_id: str | None = None
    title: str = ""
    body: str | None = None
    state: str = "open"
    state_reason: str | None = None
    locked: bool = False
    author_login: str = ""
    author_avatar_url: str = ""
    assignees_json: str = ""
    labels_json: str = ""
    milestone_json: str | None = None
    issue_type: str | None = None
    parent_github_id: int | None = None
    parent_issue_number: int | None = None
    comments_count: int = 0
    url: str = ""
    created_at_remote: str | None = None
    updated_at_remote: str | None = None
    closed_at_remote: str | None = None
    synced_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class GitHubIssueSummaryResponse(BaseModel):
    """Compact issue row for list views."""

    id: str
    project_id: str
    repo_full_name: str
    issue_number: int
    title: str = ""
    state: str = "open"
    state_reason: str | None = None
    author_login: str = ""
    author_avatar_url: str = ""
    labels_json: str = ""
    issue_type: str | None = None
    parent_issue_number: int | None = None
    comments_count: int = 0
    url: str = ""
    updated_at_remote: str | None = None


class GitHubIssueListResponse(BaseModel):
    """Paginated issue list response."""

    issues: list[GitHubIssueResponse]
    next_cursor: str | None = None


class GitHubIssueSummaryListResponse(BaseModel):
    """Paginated compact issue list for ``view=summary``."""

    issues: list[GitHubIssueSummaryResponse]
    next_cursor: str | None = None


class GitHubIssueCommentResponse(BaseModel):
    """A cached plain-issue conversation comment."""

    id: str
    issue_id: str
    github_comment_id: int
    author_login: str = ""
    author_avatar_url: str = ""
    body: str = ""
    url: str = ""
    created_at_remote: str | None = None
    updated_at_remote: str | None = None


class GitHubIssueCommentsResponse(BaseModel):
    """Comments for a plain issue."""

    comments: list[GitHubIssueCommentResponse] = []
    next_cursor: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ctx(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    if ctx is None:
        raise HTTPException(503, "Application context not available")
    return ctx


def _ts(value: Any) -> str | None:
    """Render a datetime / string / None as an ISO-8601 string or None.

    SQL drivers return ``datetime`` objects; ``json.dumps`` can't
    serialize them directly, so we coerce to ``str`` consistently. None
    stays None — the Pydantic response model marks the field as
    optional.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _pr_row_to_response(row: dict[str, Any]) -> GitHubPRResponse:
    return GitHubPRResponse(
        # asyncpg yields uuid.UUID; the response model is str. project_id is
        # nullable since migration 048 (backfilled rows have no project), so
        # coalesce None → "".
        id=str(row["id"]),
        project_id=str(row.get("project_id") or ""),
        repo_full_name=row.get("repo_full_name", ""),
        pr_number=int(row.get("pr_number", 0)),
        title=row.get("title", "") or "",
        body=row.get("body"),
        state=row.get("state", "open"),
        draft=bool(row.get("draft", False)),
        author_login=row.get("author_login", "") or "",
        author_avatar_url=row.get("author_avatar_url", "") or "",
        base_branch=row.get("base_branch", "") or "",
        head_branch=row.get("head_branch", "") or "",
        additions=int(row.get("additions", 0) or 0),
        deletions=int(row.get("deletions", 0) or 0),
        changed_files=int(row.get("changed_files", 0) or 0),
        comment_count=int(row.get("comment_count", 0) or 0),
        review_comment_count=int(row.get("review_comment_count", 0) or 0),
        review_count=int(row.get("review_count", 0) or 0),
        labels_json=row.get("labels_json", "") or "",
        url=row.get("url", "") or "",
        created_at_remote=_ts(row.get("created_at_remote")),
        updated_at_remote=_ts(row.get("updated_at_remote")),
        merged_at_remote=_ts(row.get("merged_at_remote")),
        closed_at_remote=_ts(row.get("closed_at_remote")),
        created_at=_ts(row.get("created_at")),
        updated_at=_ts(row.get("updated_at")),
    )


def _pr_row_to_summary_response(row: dict[str, Any]) -> GitHubPRSummaryResponse:
    return GitHubPRSummaryResponse(
        id=str(row["id"]),
        project_id=str(row.get("project_id") or ""),
        repo_full_name=row.get("repo_full_name", ""),
        pr_number=int(row.get("pr_number", 0)),
        title=row.get("title", "") or "",
        state=row.get("state", "open"),
        draft=bool(row.get("draft", False)),
        author_login=row.get("author_login", "") or "",
        author_avatar_url=row.get("author_avatar_url", "") or "",
        base_branch=row.get("base_branch", "") or "",
        head_branch=row.get("head_branch", "") or "",
        additions=int(row.get("additions", 0) or 0),
        deletions=int(row.get("deletions", 0) or 0),
        changed_files=int(row.get("changed_files", 0) or 0),
        comment_count=int(row.get("comment_count", 0) or 0),
        review_comment_count=int(row.get("review_comment_count", 0) or 0),
        review_count=int(row.get("review_count", 0) or 0),
        url=row.get("url", "") or "",
        created_at_remote=_ts(row.get("created_at_remote")),
        updated_at_remote=_ts(row.get("updated_at_remote")),
        merged_at_remote=_ts(row.get("merged_at_remote")),
        closed_at_remote=_ts(row.get("closed_at_remote")),
    )


def _comment_row_to_response(row: dict[str, Any]) -> GitHubPRCommentResponse:
    return GitHubPRCommentResponse(
        id=str(row["id"]),
        pr_id=str(row["pr_id"]),
        github_comment_id=int(row.get("github_comment_id", 0) or 0),
        kind=row.get("kind", ""),
        author_login=row.get("author_login", "") or "",
        author_avatar_url=row.get("author_avatar_url", "") or "",
        body=row.get("body", "") or "",
        path=row.get("path"),
        diff_hunk=row.get("diff_hunk"),
        state=row.get("state"),
        url=row.get("url", "") or "",
        created_at_remote=_ts(row.get("created_at_remote")),
        updated_at_remote=_ts(row.get("updated_at_remote")),
        created_at=_ts(row.get("created_at")),
        updated_at=_ts(row.get("updated_at")),
    )


def _encode_cursor(updated_at_remote: Any, pr_id: str) -> str:
    """Base64-encode the keyset cursor for the list response.

    The cursor is opaque to the frontend; it carries the two sort
    columns (``updated_at_remote DESC NULLS LAST, id DESC``) so the
    next page can resume without re-reading the table.
    """
    # asyncpg returns the id column as a uuid.UUID, which json.dumps can't
    # serialize — coerce to str so the cursor round-trips as plain JSON.
    payload = json.dumps({"u": _ts(updated_at_remote), "i": str(pr_id)})
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def _decode_cursor(raw: str) -> tuple[str | None, str] | None:
    """Inverse of :func:`_encode_cursor`. Returns ``None`` on bad input."""
    try:
        padded = raw + "=" * (-len(raw) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode()).decode()
        data = json.loads(decoded)
        pr_id = data.get("i")
        if not isinstance(pr_id, str):
            return None
        u = data.get("u")
        if u is not None and not isinstance(u, str):
            return None
        return (u, pr_id)
    except Exception:  # noqa: BLE001 — opaque cursor: bad input → start over
        return None


def _encode_comment_cursor(created_at_remote: Any, comment_id: str) -> str:
    payload = json.dumps({"c": _ts(created_at_remote), "i": str(comment_id)})
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def _decode_comment_cursor(raw: str) -> tuple[datetime | None, str] | None:
    """Inverse of :func:`_encode_comment_cursor`.

    The timestamp half comes back as an aware ``datetime``, not the ISO
    string it travels as: both comment repositories bind it against the
    ``timestamptz`` column ``created_at_remote``, and asyncpg rejects a
    ``str`` there with ``DataError`` — i.e. a 500 on "load more" rather
    than a second page. An unparseable timestamp degrades to ``None``
    (start over at page one), the same way a corrupt cursor does.
    """
    try:
        padded = raw + "=" * (-len(raw) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode()).decode()
        data = json.loads(decoded)
        comment_id = data.get("i")
        if not isinstance(comment_id, str):
            return None
        created_at = data.get("c")
        if created_at is None:
            return (None, comment_id)
        if not isinstance(created_at, str):
            return None
        try:
            parsed = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        except ValueError:
            return None
        return (parsed, comment_id)
    except Exception:  # noqa: BLE001 — opaque cursor: bad input → start over
        return None


def _filter_by_state(rows: list[dict[str, Any]], state: str) -> list[dict[str, Any]]:
    if state == "all":
        return rows
    return [r for r in rows if r.get("state") == state]


def _apply_cursor(
    rows: list[dict[str, Any]],
    cursor: tuple[str | None, str] | None,
) -> list[dict[str, Any]]:
    """Return only rows strictly after the cursor in ``(updated_at, id) DESC`` order.

    ``cursor=None`` returns the whole list. The repository orders by
    ``updated_at_remote DESC NULLS LAST`` which we preserve here so the
    keyset comparison matches the SQL ordering exactly.
    """
    if cursor is None:
        return rows
    cur_u, cur_id = cursor

    def _is_after(row: dict[str, Any]) -> bool:
        u = _ts(row.get("updated_at_remote"))
        # Coerce to str: asyncpg yields uuid.UUID for the id column, but the
        # cursor carries a str — comparing UUID < str raises TypeError.
        row_id = str(row.get("id", ""))
        if u != cur_u:
            # NULLS LAST: rows with a non-null u rank ahead of NULL.
            if u is None:
                return cur_u is None and row_id < cur_id
            if cur_u is None:
                # The cursor pointed at a NULL row; everything non-null
                # is already earlier in the list.
                return False
            return u < cur_u
        return row_id < cur_id

    return [r for r in rows if _is_after(r)]


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@github_project_router.get(
    "/{project_id}/prs",
    response_model=GitHubPRListResponse | GitHubPRSummaryListResponse,
)
async def list_prs(
    project_id: str,
    request: Request,
    state: str = Query("all", pattern="^(open|closed|merged|all)$"),
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(None),
    view: str = Query("full", pattern="^(full|summary)$"),
) -> GitHubPRListResponse | GitHubPRSummaryListResponse:
    """List cached PRs for a project, paginated by keyset cursor.

    The cursor encodes ``(updated_at_remote, id)`` so concurrent inserts
    don't shift rows underneath an open list view (offset pagination
    would).
    """
    ctx = _ctx(request)
    pr_repo = getattr(ctx, "github_pr_repo", None)
    if pr_repo is None:
        raise HTTPException(503, "GitHub PR cache not available")

    # We fetch with ``state=None`` (no SQL-level filter) when the caller
    # asked for ``all`` so the repository's ORDER BY stays in one place,
    # then filter in Python — keeps the repo API small and the cursor
    # logic centralized here.
    sql_state = state if state != "all" else None
    decoded = _decode_cursor(cursor) if cursor else None
    summary = view == "summary"
    rows = await pr_repo.list_by_project(
        project_id,
        state=sql_state,
        before_updated_at=decoded[0] if decoded else None,
        before_id=decoded[1] if decoded else None,
        limit=limit + 1,
        summary=summary,
    )
    rows = _filter_by_state(rows, state)

    after_cursor = _apply_cursor(rows, decoded)
    page = after_cursor[:limit]
    next_cursor: str | None = None
    if len(after_cursor) > limit:
        last = page[-1]
        next_cursor = _encode_cursor(last.get("updated_at_remote"), last.get("id", ""))

    if summary:
        return GitHubPRSummaryListResponse(
            prs=[_pr_row_to_summary_response(r) for r in page],
            next_cursor=next_cursor,
        )
    return GitHubPRListResponse(prs=[_pr_row_to_response(r) for r in page], next_cursor=next_cursor)


@github_project_router.get(
    "/{project_id}/prs/{pr_number}",
    response_model=GitHubPRResponse,
)
async def get_pr(
    project_id: str,
    pr_number: int,
    request: Request,
    repo: str | None = Query(
        None,
        description="Optional owner/name disambiguator when a project links to multiple repos",
    ),
) -> GitHubPRResponse:
    """Get a single cached PR by ``(project_id, pr_number)``.

    Pass ``?repo=owner/name`` to disambiguate when the project is linked
    to more than one repo. Without it we return the first match — most
    projects have exactly one linked repo so this is fine in practice.
    """
    ctx = _ctx(request)
    pr_repo = getattr(ctx, "github_pr_repo", None)
    if pr_repo is None:
        raise HTTPException(503, "GitHub PR cache not available")

    row = await pr_repo.get(project_id, pr_number, repo_full_name=repo)
    if not row:
        raise HTTPException(404, "PR not found")
    return _pr_row_to_response(row)


@github_project_router.get(
    "/{project_id}/prs/{pr_number}/comments",
    response_model=GitHubPRCommentsResponse,
)
async def get_pr_comments(
    project_id: str,
    pr_number: int,
    request: Request,
    repo: str | None = Query(None),
    kind: str = Query("all", pattern="^(issue_comment|review_comment|review|all)$"),
    limit: int | None = Query(None, ge=1, le=200),
    cursor: str | None = Query(None),
) -> GitHubPRCommentsResponse:
    """List cached comments for a PR, grouped by ``kind`` for the detail panel."""
    ctx = _ctx(request)
    pr_repo = getattr(ctx, "github_pr_repo", None)
    comment_repo = getattr(ctx, "github_pr_comment_repo", None)
    if pr_repo is None or comment_repo is None:
        raise HTTPException(503, "GitHub PR cache not available")

    pr_row = await pr_repo.get(project_id, pr_number, repo_full_name=repo)
    if not pr_row:
        raise HTTPException(404, "PR not found")

    decoded = _decode_comment_cursor(cursor) if cursor else None
    repo_kind = kind if kind != "all" else None
    rows = await comment_repo.list_by_pr(
        pr_row["id"],
        kind=repo_kind,
        after_created_at=decoded[0] if decoded else None,
        after_id=decoded[1] if decoded else None,
        limit=limit + 1 if limit is not None else None,
    )
    page = rows[:limit] if limit is not None else rows
    next_cursor: str | None = None
    if limit is not None and len(rows) > limit:
        last = page[-1]
        next_cursor = _encode_comment_cursor(last.get("created_at_remote"), last.get("id", ""))

    grouped = GitHubPRCommentsResponse(next_cursor=next_cursor)
    for r in page:
        resp = _comment_row_to_response(r)
        if resp.kind == "issue_comment":
            grouped.issue_comments.append(resp)
        elif resp.kind == "review_comment":
            grouped.review_comments.append(resp)
        elif resp.kind == "review":
            grouped.reviews.append(resp)
    return grouped


def _issue_row_to_response(row: dict[str, Any]) -> GitHubIssueResponse:
    return GitHubIssueResponse(
        id=str(row["id"]),
        project_id=str(row.get("project_id") or ""),
        repo_full_name=row.get("repo_full_name", ""),
        issue_number=int(row.get("issue_number", 0)),
        github_id=int(row["github_id"]) if row.get("github_id") is not None else None,
        node_id=row.get("node_id"),
        title=row.get("title") or "",
        body=row.get("body"),
        state=row.get("state") or "open",
        state_reason=row.get("state_reason"),
        locked=bool(row.get("locked", False)),
        author_login=row.get("author_login") or "",
        author_avatar_url=row.get("author_avatar_url") or "",
        assignees_json=row.get("assignees_json") or "",
        labels_json=row.get("labels_json") or "",
        milestone_json=row.get("milestone_json"),
        issue_type=row.get("issue_type"),
        parent_github_id=(
            int(row["parent_github_id"]) if row.get("parent_github_id") is not None else None
        ),
        parent_issue_number=(
            int(row["parent_issue_number"]) if row.get("parent_issue_number") is not None else None
        ),
        comments_count=int(row.get("comments_count") or 0),
        url=row.get("url") or "",
        created_at_remote=_ts(row.get("created_at_remote")),
        updated_at_remote=_ts(row.get("updated_at_remote")),
        closed_at_remote=_ts(row.get("closed_at_remote")),
        synced_at=_ts(row.get("synced_at")),
        created_at=_ts(row.get("created_at")),
        updated_at=_ts(row.get("updated_at")),
    )


def _issue_row_to_summary_response(row: dict[str, Any]) -> GitHubIssueSummaryResponse:
    return GitHubIssueSummaryResponse(
        id=str(row["id"]),
        project_id=str(row.get("project_id") or ""),
        repo_full_name=row.get("repo_full_name", ""),
        issue_number=int(row.get("issue_number", 0)),
        title=row.get("title") or "",
        state=row.get("state") or "open",
        state_reason=row.get("state_reason"),
        author_login=row.get("author_login") or "",
        author_avatar_url=row.get("author_avatar_url") or "",
        labels_json=row.get("labels_json") or "",
        issue_type=row.get("issue_type"),
        parent_issue_number=(
            int(row["parent_issue_number"]) if row.get("parent_issue_number") is not None else None
        ),
        comments_count=int(row.get("comments_count") or 0),
        url=row.get("url") or "",
        updated_at_remote=_ts(row.get("updated_at_remote")),
    )


def _issue_comment_row_to_response(row: dict[str, Any]) -> GitHubIssueCommentResponse:
    return GitHubIssueCommentResponse(
        id=str(row["id"]),
        issue_id=str(row["issue_id"]),
        github_comment_id=int(row.get("github_comment_id") or 0),
        author_login=row.get("author_login") or "",
        author_avatar_url=row.get("author_avatar_url") or "",
        body=row.get("body") or "",
        url=row.get("url") or "",
        created_at_remote=_ts(row.get("created_at_remote")),
        updated_at_remote=_ts(row.get("updated_at_remote")),
    )


@github_project_router.get(
    "/{project_id}/issues",
    response_model=GitHubIssueListResponse | GitHubIssueSummaryListResponse,
)
async def list_issues(
    project_id: str,
    request: Request,
    state: str = Query("all", pattern="^(open|closed|all)$"),
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(None),
    repo: str | None = Query(None, description="Optional owner/name filter"),
    q: str | None = Query(None, description="Search title/body"),
    view: str = Query("full", pattern="^(full|summary)$"),
) -> GitHubIssueListResponse | GitHubIssueSummaryListResponse:
    """List cached plain GitHub Issues for a project."""
    ctx = _ctx(request)
    issue_repo = getattr(ctx, "github_issue_repo", None)
    if issue_repo is None:
        raise HTTPException(503, "GitHub Issues cache not available")

    sql_state = state if state != "all" else None
    decoded = _decode_cursor(cursor) if cursor else None
    summary = view == "summary"
    rows = await issue_repo.list_by_project(
        project_id,
        state=sql_state,
        repo_full_name=repo,
        q=q,
        before_updated_at=decoded[0] if decoded else None,
        before_id=decoded[1] if decoded else None,
        limit=limit + 1,
        summary=summary,
    )
    page = rows[:limit]
    next_cursor: str | None = None
    if len(rows) > limit:
        last = page[-1]
        next_cursor = _encode_cursor(last.get("updated_at_remote"), last.get("id", ""))

    if summary:
        return GitHubIssueSummaryListResponse(
            issues=[_issue_row_to_summary_response(r) for r in page],
            next_cursor=next_cursor,
        )
    return GitHubIssueListResponse(
        issues=[_issue_row_to_response(r) for r in page],
        next_cursor=next_cursor,
    )


@github_project_router.get(
    "/{project_id}/issues/{issue_number}",
    response_model=GitHubIssueResponse,
)
async def get_issue(
    project_id: str,
    issue_number: int,
    request: Request,
    repo: str | None = Query(
        None,
        description="Optional owner/name disambiguator when a project links to multiple repos",
    ),
) -> GitHubIssueResponse:
    """Get a single cached plain issue by ``(project_id, issue_number)``."""
    ctx = _ctx(request)
    issue_repo = getattr(ctx, "github_issue_repo", None)
    if issue_repo is None:
        raise HTTPException(503, "GitHub Issues cache not available")

    row = await issue_repo.get(project_id, issue_number, repo_full_name=repo)
    if not row:
        raise HTTPException(404, "Issue not found")
    return _issue_row_to_response(row)


@github_project_router.get(
    "/{project_id}/issues/{issue_number}/comments",
    response_model=GitHubIssueCommentsResponse,
)
async def get_issue_comments(
    project_id: str,
    issue_number: int,
    request: Request,
    repo: str | None = Query(None),
    limit: int | None = Query(None, ge=1, le=200),
    cursor: str | None = Query(None),
) -> GitHubIssueCommentsResponse:
    """List cached conversation comments for a plain issue."""
    ctx = _ctx(request)
    issue_repo = getattr(ctx, "github_issue_repo", None)
    comment_repo = getattr(ctx, "github_issue_comment_repo", None)
    if issue_repo is None or comment_repo is None:
        raise HTTPException(503, "GitHub Issues cache not available")

    issue_row = await issue_repo.get(project_id, issue_number, repo_full_name=repo)
    if not issue_row:
        raise HTTPException(404, "Issue not found")

    decoded = _decode_comment_cursor(cursor) if cursor else None
    rows = await comment_repo.list_by_issue(
        issue_row["id"],
        after_created_at=decoded[0] if decoded else None,
        after_id=decoded[1] if decoded else None,
        limit=limit + 1 if limit is not None else None,
    )
    page = rows[:limit] if limit is not None else rows
    next_cursor: str | None = None
    if limit is not None and len(rows) > limit:
        last = page[-1]
        next_cursor = _encode_comment_cursor(last.get("created_at_remote"), last.get("id", ""))

    return GitHubIssueCommentsResponse(
        comments=[_issue_comment_row_to_response(r) for r in page],
        next_cursor=next_cursor,
    )


@github_router.post("/sync/{project_id}", response_model=GitHubSyncResponse)
async def trigger_sync(
    project_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
) -> GitHubSyncResponse:
    """Kick off a full re-sync of PRs + plain Issues from GitHub into the cache.

    Returns immediately with ``status="queued"`` because backfilling a
    large repo can take minutes. The same task that the integration POST
    schedules — keeps the manual + automatic paths in lockstep.
    """
    ctx = _ctx(request)
    pr_repo = getattr(ctx, "github_pr_repo", None)
    comment_repo = getattr(ctx, "github_pr_comment_repo", None)
    int_repo = getattr(ctx, "project_integration_repo", None)
    issue_repo = getattr(ctx, "github_issue_repo", None)
    issue_comment_repo = getattr(ctx, "github_issue_comment_repo", None)
    if not pr_repo or not comment_repo or not int_repo:
        raise HTTPException(503, "GitHub PR cache not available")

    project_repo = getattr(ctx, "project_repo", None)
    if project_repo is not None:
        project = await project_repo.get(project_id)
        if not project:
            raise HTTPException(404, "Project not found")

    async def _run() -> None:
        # Multi-binding (ADR 0026): a project may link N GitHub repos, each
        # potentially under a different GitHub App installation. Resolve a
        # fresh client per repo owner and sync that single repo — mirrors the
        # create-time backfill in api_projects so manual + automatic paths
        # stay in lockstep. Using one client for every repo would 404/403 on
        # repos owned by a different installation.
        from neura.github.app_auth import resolve_github_client_for_repo
        from neura.github.issue_sync import GitHubIssueSync
        from neura.github.sync import GitHubRepoSync
        from neura.projects.integrations import list_github_integrations

        cfgs = await list_github_integrations(int_repo, project_id)
        if not cfgs:
            return
        for cfg in cfgs:
            owner_login = cfg.repo_full_name.split("/", 1)[0]
            client = await resolve_github_client_for_repo(owner_login)
            if client is None:
                logger.warning(
                    "github.sync_manual_no_client",
                    project_id=project_id,
                    owner=owner_login,
                )
                continue
            sync = GitHubRepoSync(
                client=client,
                pr_repo=pr_repo,
                comment_repo=comment_repo,
                project_integration_repo=int_repo,
                commit_repo=getattr(ctx, "github_pr_commit_repo", None),
            )
            try:
                await sync.sync_repo(project_id, cfg.repo_full_name)
                if issue_repo is not None:
                    issue_sync = GitHubIssueSync(
                        client=client,
                        issue_repo=issue_repo,
                        comment_repo=issue_comment_repo,
                        project_integration_repo=int_repo,
                        sync_comments=False,
                    )
                    await issue_sync.sync_repo(project_id, cfg.repo_full_name)
            finally:
                await client.close()

    background_tasks.add_task(_run)
    return GitHubSyncResponse(status="queued", project_id=project_id)
