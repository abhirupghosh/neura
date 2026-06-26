"""Admin and proxy orchestration API endpoints for org-brain E2E flows."""

from __future__ import annotations

import inspect
import json
import uuid
from collections.abc import Callable
from dataclasses import asdict, is_dataclass
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.meetings.intelligence import (
    ActionItemStateConflictError,
    LinearWritebackUnavailableError,
)

admin_orchestration_router = APIRouter(tags=["admin-orchestration"])


class CronRunNowRequest(BaseModel):
    """Request body for manually triggering a cron run."""

    args: dict[str, Any] = Field(default_factory=dict)


class CronRunNowResponse(BaseModel):
    """Response for a queued manual cron run."""

    run_id: str
    status: str = "queued"
    result: dict[str, Any] = Field(default_factory=dict)


class PersonMergeRequest(BaseModel):
    """Request body for admin-reviewed person merges."""

    a: str = Field(min_length=1)
    b: str = Field(min_length=1)
    winner: str = Field(min_length=1)

    @model_validator(mode="after")
    def winner_must_be_candidate(self) -> PersonMergeRequest:
        """Reject merges where the chosen survivor is not one of the candidates."""
        if self.winner not in {self.a, self.b}:
            raise ValueError("winner must be one of a or b")
        return self


class PersonMergeResponse(BaseModel):
    """Response for a completed person merge."""

    merged_person_id: str
    result: dict[str, Any] = Field(default_factory=dict)


class NotionRevokeResponse(BaseModel):
    """Response for Notion ACL revoke-and-audit."""

    user: str
    page: str
    audit_hits: list[dict[str, Any]] = Field(default_factory=list)
    result: dict[str, Any] = Field(default_factory=dict)


class SeedTestDataRequest(BaseModel):
    """Request body for sandbox E2E fixture seeding."""

    scenario: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)


class SeedTestDataResponse(BaseModel):
    """Response for sandbox E2E fixture seeding."""

    seed_id: str | None = None
    created: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)


class ProxyPayloadResponse(BaseModel):
    """Generic proxy payload for E2E-facing read APIs."""

    model_config = ConfigDict(extra="allow")


class MeetingActionResponse(BaseModel):
    """Response for Meeting Action Loop mutations."""

    meeting_id: str
    action_item: dict[str, Any] = Field(default_factory=dict)


class MeetingActionRequest(BaseModel):
    """Optional write-back controls for Meeting Action Loop mutations."""

    linear_team_id: str | None = None
    linear_project_id: str | None = None
    linear_label_ids: list[str] = Field(default_factory=list)
    description: str | None = None


class MeetingBriefPreferenceRequest(BaseModel):
    """Request body for per-user pre-meeting brief preferences."""

    enabled: bool


class MeetingBriefPreferenceResponse(BaseModel):
    """Response for per-user pre-meeting brief preference updates."""

    meeting_id: str
    preferences: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------
# PR Companion / review-page write (NEURA-500 phase 7a)
# --------------------------------------------------------------------------


class CreateInlineCommentRequest(BaseModel):
    """Request body for a line-anchored inline review comment.

    The server resolves ``commit_id`` from the PR's current head SHA at
    request time — clients do not (and cannot) supply it. A stale head SHA
    is the dominant 422 from GitHub here; resolving server-side minimizes
    the race window between read and write. See route docstring.
    """

    kind: Literal["inline"]
    body: str = Field(..., min_length=1)
    path: str = Field(..., min_length=1)
    line: int = Field(..., ge=1)
    side: Literal["LEFT", "RIGHT"]
    start_line: int | None = Field(default=None, ge=1)
    start_side: Literal["LEFT", "RIGHT"] | None = None

    @model_validator(mode="after")
    def _validate_multiline(self) -> CreateInlineCommentRequest:
        if (self.start_line is None) != (self.start_side is None):
            raise ValueError("start_line and start_side must both be set or both be null")
        if self.start_line is not None and self.start_line > self.line:
            raise ValueError("start_line must be <= line")
        return self


class CreateReplyCommentRequest(BaseModel):
    """Reply to an existing inline review comment by its REST id."""

    kind: Literal["reply"]
    body: str = Field(..., min_length=1)
    in_reply_to: int = Field(..., gt=0)


class CreateConversationCommentRequest(BaseModel):
    """Top-level PR conversation (issue-comment) post."""

    kind: Literal["conversation"]
    body: str = Field(..., min_length=1)


CreateCommentRequest = Annotated[
    CreateInlineCommentRequest | CreateReplyCommentRequest | CreateConversationCommentRequest,
    Field(discriminator="kind"),
]


_DEFAULT_MEETING_ACTION_BODY = Body(default_factory=MeetingActionRequest)


@admin_orchestration_router.post(
    "/admin/cron/{name}/run-now",
    response_model=CronRunNowResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_cron_now(
    name: str,
    body: CronRunNowRequest,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> CronRunNowResponse:
    """Trigger a cron run through the injected orchestration seam."""
    user = _require_admin(request)
    result = await _call_ctx_service(
        request,
        service_attrs=("cron_orchestration_service", "cron_service", "admin_orchestration_service"),
        method_names=("run_now", "run_cron_now"),
        unavailable_detail="Cron orchestration service unavailable",
        tenant_id=_tenant_id(request, tenant_id),
        user=user,
        name=name,
        args=body.args,
        body=body.model_dump(),
    )
    payload = _as_mapping(result)
    run_id = payload.get("run_id") or payload.get("id")
    if not run_id:
        raise HTTPException(status_code=502, detail="Cron service response missing run_id")
    return CronRunNowResponse(
        run_id=str(run_id),
        status=str(payload.get("status") or "queued"),
        result=payload,
    )


@admin_orchestration_router.post("/admin/notion/revoke", response_model=NotionRevokeResponse)
async def revoke_notion_access(
    request: Request,
    user: str = Query(min_length=1),
    page: str = Query(min_length=1),
    tenant_id: str | None = Query(default=None),
) -> NotionRevokeResponse:
    """Force-refresh a Notion ACL pair and surface recent retrieval audit hits."""
    admin_user = _require_admin(request)
    result = await _call_ctx_service(
        request,
        service_attrs=("notion_acl_service", "admin_orchestration_service"),
        method_names=("revoke_page_access", "revoke_notion_access"),
        unavailable_detail="Notion ACL service unavailable",
        tenant_id=_tenant_id(request, tenant_id),
        user=admin_user,
        target_user=user,
        page=page,
    )
    payload = _as_mapping(result)
    audit_hits = payload.get("audit_hits") or payload.get("retrieval_audit_hits") or []
    return NotionRevokeResponse(user=user, page=page, audit_hits=list(audit_hits), result=payload)


@admin_orchestration_router.post("/admin/persons/merge", response_model=PersonMergeResponse)
async def merge_persons(
    body: PersonMergeRequest,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> PersonMergeResponse:
    """Perform a manual admin-reviewed person merge with audit context."""
    user = _require_admin(request)
    result = await _call_ctx_service(
        request,
        service_attrs=(
            "identity_resolution_service",
            "person_merge_service",
            "admin_orchestration_service",
        ),
        method_names=("merge_persons",),
        unavailable_detail="Person merge service unavailable",
        tenant_id=_tenant_id(request, tenant_id),
        user=user,
        a=body.a,
        b=body.b,
        winner=body.winner,
        body=body.model_dump(),
    )
    payload = _as_mapping(result)
    merged_person_id = (
        payload.get("merged_person_id") or payload.get("person_id") or payload.get("id")
    )
    if not merged_person_id:
        raise HTTPException(
            status_code=502, detail="Person merge response missing merged_person_id"
        )
    return PersonMergeResponse(merged_person_id=str(merged_person_id), result=payload)


@admin_orchestration_router.get("/proxy/entities/{entity_id}", response_model=ProxyPayloadResponse)
async def get_proxy_entity(
    entity_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Read an entity projection scoped to the authenticated caller."""
    user = _require_authenticated_user(request)
    resolved_tenant_id = _tenant_id(request, tenant_id)
    try:
        result = await _call_ctx_service(
            request,
            service_attrs=(
                "entity_proxy_service",
                "org_brain_proxy_service",
                "admin_orchestration_service",
            ),
            method_names=("get_entity", "get_entity_projection"),
            unavailable_detail="Entity proxy service unavailable",
            tenant_id=resolved_tenant_id,
            user=user,
            entity_id=entity_id,
            id=entity_id,
        )
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        result = await _read_entity_from_db(
            request,
            tenant_id=resolved_tenant_id,
            entity_id=entity_id,
            asker_user_id=str(_user_value(user, "id", default="")),
        )
    return _as_mapping(result)


@admin_orchestration_router.get(
    "/proxy/prs/{owner}/{repo}/{number}",
    response_model=ProxyPayloadResponse,
)
async def get_proxy_pr_repo_aware(
    owner: str,
    repo: str,
    number: int,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Read a PR Companion payload disambiguated by ``(owner, repo, number)``."""
    return await _get_proxy_pr_impl(
        request,
        number=number,
        owner=owner,
        repo=repo,
        tenant_id=tenant_id,
    )


# --------------------------------------------------------------------------
# NEURA-500 phase 1: live GitHub passthrough endpoints for the PR review page.
#
# These complement the cached PR Companion projection above with on-demand
# reads of the diff, files, comments, reviews, and CI checks. Phase 2 will
# layer GraphQL-derived ``resolved``/``outdated``/``minimized`` state on top
# of the same response shapes (the placeholder ``null`` fields below).
# --------------------------------------------------------------------------


def _slim_user(user: Any) -> dict[str, Any] | None:
    """Reduce a GitHub user blob to the three fields the UI needs.

    Returns ``None`` when the input isn't a dict (e.g. ghost users surface as
    null from the REST API) so the response shape stays predictable.
    """
    if not isinstance(user, dict):
        return None
    return {
        "login": user.get("login"),
        "type": user.get("type"),
        "id": user.get("id"),
    }


def _inline_comment_view(
    comment: dict[str, Any],
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Project a REST inline comment into the response shape.

    Renames ``pull_request_review_id`` to ``review_id`` for UI affinity.
    ``state`` carries GraphQL-derived thread state (``thread_id``,
    ``resolved``, ``outdated``, ``collapsed``, ``resolved_by``,
    ``minimized``, ``minimized_reason``); it is keyed by GraphQL
    ``databaseId`` which equals the REST inline-comment ``id``. When
    ``state`` is ``None`` (no GraphQL match for this comment), all overlay
    fields stay as explicit ``null`` so the frontend can rely on the keys
    existing.
    """
    overlay = state or {}
    return {
        "id": comment.get("id"),
        "node_id": comment.get("node_id"),
        "review_id": comment.get("pull_request_review_id"),
        "in_reply_to_id": comment.get("in_reply_to_id"),
        "path": comment.get("path"),
        "line": comment.get("line"),
        "original_line": comment.get("original_line"),
        "side": comment.get("side"),
        "start_line": comment.get("start_line"),
        "start_side": comment.get("start_side"),
        "diff_hunk": comment.get("diff_hunk"),
        "commit_id": comment.get("commit_id"),
        "original_commit_id": comment.get("original_commit_id"),
        "subject_type": comment.get("subject_type"),
        "body": comment.get("body"),
        "author": _slim_user(comment.get("user")),
        "created_at": comment.get("created_at"),
        "updated_at": comment.get("updated_at"),
        "reactions": comment.get("reactions"),
        "html_url": comment.get("html_url"),
        # GraphQL overlay (filled from reviewThreads when a match exists).
        "thread_id": overlay.get("thread_id"),
        "resolved": overlay.get("resolved"),
        "outdated": overlay.get("outdated"),
        "collapsed": overlay.get("collapsed"),
        "minimized": overlay.get("minimized"),
        "minimized_reason": overlay.get("minimized_reason"),
        "resolved_by": overlay.get("resolved_by"),
    }


def _conversation_comment_view(
    comment: dict[str, Any],
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Project an issue (PR-level) comment into the response shape.

    ``state`` carries GraphQL-derived ``minimized`` / ``minimized_reason``
    keyed by GraphQL ``databaseId`` (== REST issue-comment ``id``). When
    no state exists for a comment, the overlay fields stay ``null``.
    """
    overlay = state or {}
    return {
        "id": comment.get("id"),
        "node_id": comment.get("node_id"),
        "body": comment.get("body"),
        "author": _slim_user(comment.get("user")),
        "created_at": comment.get("created_at"),
        "updated_at": comment.get("updated_at"),
        "reactions": comment.get("reactions"),
        "html_url": comment.get("html_url"),
        "minimized": overlay.get("minimized"),
        "minimized_reason": overlay.get("minimized_reason"),
    }


def _build_inline_state_lookup(threads: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """Build a ``{REST inline-comment id -> GraphQL thread state}`` lookup.

    Each comment carries the thread-level resolved/outdated/collapsed/resolved_by
    flags from its parent thread plus its own ``isMinimized``/``minimizedReason``
    (minimized is a per-comment property in GitHub's data model, the rest are
    per-thread). The REST inline ``id`` equals the GraphQL ``databaseId`` —
    that's the join key.
    """
    lookup: dict[int, dict[str, Any]] = {}
    for thread in threads:
        thread_id = thread.get("id")
        resolved = thread.get("isResolved")
        outdated = thread.get("isOutdated")
        collapsed = thread.get("isCollapsed")
        resolved_by_node = thread.get("resolvedBy")
        # resolved_by stays null when a bot resolved the thread or it isn't
        # resolved yet — pass it through verbatim rather than coercing.
        resolved_by = (
            {"login": resolved_by_node.get("login")}
            if isinstance(resolved_by_node, dict) and resolved_by_node.get("login")
            else None
        )
        comments_node = thread.get("comments") or {}
        comment_nodes = comments_node.get("nodes") if isinstance(comments_node, dict) else None
        if not isinstance(comment_nodes, list):
            continue
        for comment in comment_nodes:
            if not isinstance(comment, dict):
                continue
            database_id = comment.get("databaseId")
            if not isinstance(database_id, int):
                continue
            lookup[database_id] = {
                "thread_id": thread_id,
                "resolved": resolved,
                "outdated": outdated,
                "collapsed": collapsed,
                "resolved_by": resolved_by,
                "minimized": comment.get("isMinimized"),
                "minimized_reason": comment.get("minimizedReason"),
            }
    return lookup


def _build_conversation_state_lookup(
    issue_comments: list[dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """Build a ``{REST issue-comment id -> minimized state}`` lookup."""
    lookup: dict[int, dict[str, Any]] = {}
    for comment in issue_comments:
        if not isinstance(comment, dict):
            continue
        database_id = comment.get("databaseId")
        if not isinstance(database_id, int):
            continue
        lookup[database_id] = {
            "minimized": comment.get("isMinimized"),
            "minimized_reason": comment.get("minimizedReason"),
        }
    return lookup


def _review_view(
    review: dict[str, Any],
    *,
    inline_comment_ids: list[Any],
) -> dict[str, Any]:
    """Project a review into the Phase-1 response shape.

    ``inline_comment_ids`` is the list of inline-comment ids that belong to
    this review (grouped from the comments fetch by ``pull_request_review_id``).
    """
    return {
        "id": review.get("id"),
        "node_id": review.get("node_id"),
        "author": _slim_user(review.get("user")),
        "state": review.get("state"),
        "body": review.get("body"),
        "commit_id": review.get("commit_id"),
        "submitted_at": review.get("submitted_at"),
        "html_url": review.get("html_url"),
        "inline_comment_ids": inline_comment_ids,
    }


async def _resolve_github_client_or_503(owner: str) -> Any:
    """Resolve a GitHubClient for an account login, raising 503 when missing."""
    from neura.github.app_auth import resolve_github_client_for_repo

    client = await resolve_github_client_for_repo(owner)
    if client is None:
        raise HTTPException(
            status_code=503,
            detail=f"No GitHub App installation found for owner '{owner}'",
        )
    return client


@admin_orchestration_router.get("/proxy/prs/{owner}/{repo}/{number}/diff")
async def get_proxy_pr_diff(
    owner: str,
    repo: str,
    number: int,
    request: Request,
) -> dict[str, Any]:
    """Return the unified diff plus head/base commit SHAs for a PR."""
    from neura.github.client import GitHubAPIError

    _require_authenticated_user(request)
    client = await _resolve_github_client_or_503(owner)
    try:
        async with client:
            diff = await client.get_pr_diff_with_shas(owner, repo, number)
    except GitHubAPIError as exc:
        raise _map_github_error_to_http(exc) from exc
    return {"diff": diff.diff, "head_sha": diff.head_sha, "base_sha": diff.base_sha}


@admin_orchestration_router.get("/proxy/prs/{owner}/{repo}/{number}/files")
async def get_proxy_pr_files(
    owner: str,
    repo: str,
    number: int,
    request: Request,
) -> dict[str, Any]:
    """Return the list of files changed in a PR with a pagination cap flag."""
    from neura.github.client import GitHubAPIError

    _require_authenticated_user(request)
    client = await _resolve_github_client_or_503(owner)
    try:
        async with client:
            result = await client.list_pr_files_paginated(owner, repo, number)
    except GitHubAPIError as exc:
        raise _map_github_error_to_http(exc) from exc
    return {"files": result.items, "has_more": result.has_more}


@admin_orchestration_router.get("/proxy/prs/{owner}/{repo}/{number}/comments")
async def get_proxy_pr_comments(
    owner: str,
    repo: str,
    number: int,
    request: Request,
) -> dict[str, Any]:
    """Return inline + conversation comments for a PR with GraphQL state.

    Layers GraphQL ``reviewThreads`` state on top of the REST inline/issue
    comments. The cross-reference key is GraphQL ``databaseId`` == REST
    ``id``. Inline comments receive ``thread_id`` / ``resolved`` /
    ``outdated`` / ``collapsed`` / ``resolved_by`` from the parent thread
    and ``minimized`` / ``minimized_reason`` from the comment node.
    Conversation (issue) comments receive ``minimized`` / ``minimized_reason``
    from the same GraphQL round-trip. REST comments without a thread match
    keep the overlay fields as ``null``.
    """
    from neura.github.client import GitHubAPIError

    _require_authenticated_user(request)
    client = await _resolve_github_client_or_503(owner)
    try:
        async with client:
            inline_result = await client.get_pr_review_comments(owner, repo, number)
            conversation_result = await client.get_pr_issue_comments(owner, repo, number)
            threads_result = await client.get_review_threads(owner, repo, number)
    except GitHubAPIError as exc:
        raise _map_github_error_to_http(exc) from exc

    inline_state = _build_inline_state_lookup(threads_result.threads)
    conversation_state = _build_conversation_state_lookup(threads_result.issue_comments)
    return {
        "inline": [
            _inline_comment_view(c, inline_state.get(c.get("id"))) for c in inline_result.items
        ],
        "conversation": [
            _conversation_comment_view(c, conversation_state.get(c.get("id")))
            for c in conversation_result.items
        ],
        "pagination": {
            "inline_has_more": inline_result.has_more,
            "conversation_has_more": conversation_result.has_more,
            "threads_has_more": threads_result.has_more,
        },
    }


_STALE_SHA_MARKERS = ("commit_id is not a valid commit sha", "no commit found for sha")
_MISSING_APP_PERMISSION_MARKER = "resource not accessible by integration"


def _map_github_error_to_http(exc: Any) -> HTTPException:
    """Translate a :class:`GitHubAPIError` into the right ``HTTPException``.

    Used by every PR-companion GitHub-backed handler — ``/diff``, ``/files``,
    ``GET /comments``, ``POST /comments``, ``/reviews``, ``/checks``, and
    ``/stack`` — so the frontend receives a consistent error shape regardless
    of which endpoint touched GitHub.

    Mapping rules:

    * **404** — bubbled verbatim (e.g. PR/repo not found).
    * **403 "Resource not accessible by integration"** — surfaced as 403 with
      a remediation hint so the frontend toast can point the operator at the
      GitHub App install settings (missing permission scope).
    * **Other 403** — surfaced as 403 with GitHub's message preserved
      (e.g. rate limit, blocked endpoint).
    * **422 stale SHA race** — collapsed to 409 with a stable retry detail
      so the frontend can refetch the comments list and retry.
    * **Other 422** — bubbled verbatim (e.g. "line is not part of the diff").
    * **Other 4xx** — passed through unchanged.
    * **5xx** — collapsed to 502 to mark the upstream failure boundary.
    """
    status_code = getattr(exc, "status_code", None)
    message = str(exc)
    lowered = message.lower()
    if status_code == 404:
        return HTTPException(status_code=404, detail=message)
    if status_code == 403 and _MISSING_APP_PERMISSION_MARKER in lowered:
        return HTTPException(
            status_code=403,
            detail=(f"GitHub App is missing the permission required for this operation: {message}"),
        )
    if status_code == 403:
        return HTTPException(status_code=403, detail=message)
    if status_code == 422 and any(marker in lowered for marker in _STALE_SHA_MARKERS):
        return HTTPException(
            status_code=409,
            detail="PR head moved during write — retry",
        )
    if status_code == 422:
        return HTTPException(status_code=422, detail=message)
    if isinstance(status_code, int) and 400 <= status_code < 500:
        return HTTPException(status_code=status_code, detail=message)
    return HTTPException(status_code=502, detail=message)


@admin_orchestration_router.post(
    "/proxy/prs/{owner}/{repo}/{number}/comments",
    status_code=status.HTTP_201_CREATED,
)
async def create_proxy_pr_comment(
    owner: str,
    repo: str,
    number: int,
    request: Request,
    payload: Annotated[CreateCommentRequest, Body()],
) -> dict[str, Any]:
    """Create a PR comment on GitHub: ``inline``, ``reply``, or ``conversation``.

    The response shape matches a single item in the GET ``/comments``
    response — ``_inline_comment_view`` for ``inline`` and ``reply``,
    ``_conversation_comment_view`` for ``conversation`` — so the frontend
    can insert directly into its local SWR cache without a transform.
    GraphQL thread-state fields (``thread_id``, ``resolved``, ``outdated``,
    ``collapsed``, ``minimized``, ``minimized_reason``, ``resolved_by``)
    stay ``null``: a brand-new comment hasn't been threaded yet on the
    GitHub side, and the next GET will fetch the real state.

    For ``kind=inline``, the server fetches the PR head SHA via
    ``get_pr_status`` at request time and uses it as ``commit_id``. Clients
    cannot supply ``commit_id``; this minimizes the race window where a new
    push lands between read and write. If a push still races us, GitHub
    returns 422 ``commit_id is not a valid commit SHA`` and we surface 409
    with ``detail="PR head moved during write — retry"`` so the frontend
    can refetch the comments list and retry.
    """
    from neura.github.client import GitHubAPIError

    _require_authenticated_user(request)
    client = await _resolve_github_client_or_503(owner)
    try:
        async with client:
            if isinstance(payload, CreateInlineCommentRequest):
                pr_meta = await client.get_pr_status(owner, repo, number)
                head_sha = (pr_meta.get("head") or {}).get("sha")
                if not head_sha:
                    raise HTTPException(
                        status_code=502,
                        detail="GitHub returned no head SHA for PR",
                    )
                comment = await client.post_review_comment(
                    owner,
                    repo,
                    number,
                    body=payload.body,
                    commit_id=head_sha,
                    path=payload.path,
                    line=payload.line,
                    side=payload.side,
                    start_line=payload.start_line,
                    start_side=payload.start_side,
                )
                return _inline_comment_view(comment)
            if isinstance(payload, CreateReplyCommentRequest):
                comment = await client.reply_to_review_comment(
                    owner,
                    repo,
                    number,
                    comment_id=payload.in_reply_to,
                    body=payload.body,
                )
                return _inline_comment_view(comment)
            # Conversation (issue) comment.
            comment = await client.post_issue_comment(
                owner,
                repo,
                number,
                body=payload.body,
            )
            return _conversation_comment_view(comment)
    except GitHubAPIError as exc:
        raise _map_github_error_to_http(exc) from exc


@admin_orchestration_router.get("/proxy/prs/{owner}/{repo}/{number}/reviews")
async def get_proxy_pr_reviews(
    owner: str,
    repo: str,
    number: int,
    request: Request,
) -> dict[str, Any]:
    """Return PR reviews with their inline-comment ids grouped per review."""
    from neura.github.client import GitHubAPIError

    _require_authenticated_user(request)
    client = await _resolve_github_client_or_503(owner)
    try:
        async with client:
            reviews_result = await client.list_pr_reviews_paginated(owner, repo, number)
            inline_result = await client.get_pr_review_comments(owner, repo, number)
    except GitHubAPIError as exc:
        raise _map_github_error_to_http(exc) from exc

    # Group inline comment ids by their parent review id so the UI can render
    # "12 inline comments" beside a review header without a second fetch.
    grouped: dict[Any, list[Any]] = {}
    for comment in inline_result.items:
        review_id = comment.get("pull_request_review_id")
        if review_id is None:
            continue
        grouped.setdefault(review_id, []).append(comment.get("id"))

    return {
        "reviews": [
            _review_view(review, inline_comment_ids=grouped.get(review.get("id"), []))
            for review in reviews_result.items
        ],
    }


@admin_orchestration_router.get("/proxy/prs/{owner}/{repo}/{number}/checks")
async def get_proxy_pr_checks(
    owner: str,
    repo: str,
    number: int,
    request: Request,
) -> dict[str, Any]:
    """Return CI check-runs for a PR's head SHA.

    Looks up the PR's current head SHA via ``get_pr_status`` first so the
    caller doesn't need to know which commit is at the tip. ``GitHubAPIError``
    is routed through :func:`_map_github_error_to_http` so a 403 from an
    under-privileged GitHub App install (missing ``checks:read``) surfaces as
    HTTP 403 with a remediation hint rather than an opaque 500.
    """
    from neura.github.client import GitHubAPIError

    _require_authenticated_user(request)
    client = await _resolve_github_client_or_503(owner)
    try:
        async with client:
            pr_meta = await client.get_pr_status(owner, repo, number)
            head_sha = (pr_meta.get("head") or {}).get("sha")
            if not head_sha:
                raise HTTPException(
                    status_code=502,
                    detail="GitHub returned no head SHA for PR",
                )
            runs = await client.get_check_runs(owner, repo, head_sha)
    except GitHubAPIError as exc:
        raise _map_github_error_to_http(exc) from exc
    return {"check_runs": runs, "head_sha": head_sha}


@admin_orchestration_router.get("/proxy/prs/{owner}/{repo}/{number}/stack")
async def get_proxy_pr_stack(
    owner: str,
    repo: str,
    number: int,
    request: Request,
) -> dict[str, Any]:
    """Return the Graphite-style stack chain for a PR (root → tip).

    Walks ``base.ref`` upward and ``head.ref`` downward over the set of open
    PRs in the repo. The queried PR is included with ``is_current=true``.
    Lone PRs (base is the default branch, no children) return a single-entry
    stack so the frontend doesn't need a special-case branch. See
    :mod:`neura.github.stack` for the resolution algorithm and v1 caveats
    (multi-child branching, cycle guard, max-depth=25).
    """
    _require_authenticated_user(request)
    from neura.github.client import GitHubAPIError
    from neura.github.stack import resolve_stack

    client = await _resolve_github_client_or_503(owner)
    try:
        async with client:
            resolution = await resolve_stack(client, owner, repo, number)
    except GitHubAPIError as exc:
        raise _map_github_error_to_http(exc) from exc
    return {
        "default_branch": resolution.default_branch,
        "entries": [
            {
                "number": entry.number,
                "title": entry.title,
                "state": entry.state,
                "head_ref": entry.head_ref,
                "base_ref": entry.base_ref,
                "author": {"login": entry.author_login},
                "html_url": entry.html_url,
                "is_current": entry.is_current,
                "position": entry.position,
            }
            for entry in resolution.entries
        ],
        "truncated_parents": resolution.truncated_parents,
        "truncated_children": resolution.truncated_children,
    }


@admin_orchestration_router.get("/proxy/prs/{number}", response_model=ProxyPayloadResponse)
async def get_proxy_pr(
    number: int,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Legacy number-only PR Companion endpoint.

    Returns the most-recent matching PR across all repos for backwards
    compatibility with PR comments emitted before repo-aware URLs landed.
    Emits a ``legacy_pr_lookup`` warning to flag ambiguous resolutions.
    """
    return await _get_proxy_pr_impl(
        request,
        number=number,
        owner=None,
        repo=None,
        tenant_id=tenant_id,
    )


async def _get_proxy_pr_impl(
    request: Request,
    *,
    number: int,
    owner: str | None,
    repo: str | None,
    tenant_id: str | None,
) -> dict[str, Any]:
    user = _require_authenticated_user(request)
    resolved_tenant_id = _tenant_id(request, tenant_id)
    service_kwargs: dict[str, Any] = {
        "tenant_id": resolved_tenant_id,
        "user": user,
        "number": number,
    }
    if owner is not None:
        service_kwargs["owner"] = owner
    if repo is not None:
        service_kwargs["repo"] = repo
    try:
        result = await _call_ctx_service(
            request,
            service_attrs=(
                "pr_proxy_service",
                "org_brain_proxy_service",
                "admin_orchestration_service",
            ),
            method_names=("get_pr", "get_pr_payload"),
            unavailable_detail="PR proxy service unavailable",
            **service_kwargs,
        )
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        result = await _read_pr_companion_from_db(
            request,
            tenant_id=resolved_tenant_id,
            number=number,
            owner=owner,
            repo=repo,
            asker_user_id=str(_user_value(user, "id", default="")),
        )
    return _as_mapping(result)


@admin_orchestration_router.get(
    "/proxy/linear/{identifier}/prs",
    response_model=ProxyPayloadResponse,
)
async def get_proxy_prs_for_linear_issue(
    identifier: str,
    request: Request,
    state: Literal["open", "closed", "merged", "all"] = Query(default="all"),
    limit: int = Query(default=50, ge=1, le=100),
    tenant_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """List open or historical PRs linked to a Linear issue (NEURA-500 reverse-link).

    Complements the PR Companion Linear write-back (which walks PR -> Linear)
    by exposing the inverse: given a ticket identifier like ``NEURA-500``,
    return every PR entity the write-back path has connected to it.

    The endpoint reads the marker edges materialized by
    :mod:`neura.server.pr_companion_linear_writeback`; it does not query
    GitHub or Linear directly, so cost is bounded by the in-DB edge count.
    See :func:`neura.server.pr_linear_links.find_prs_for_linear_issue` for
    the underlying helper.
    """
    user = _require_authenticated_user(request)
    resolved_tenant_id = _tenant_id(request, tenant_id)
    ctx = getattr(request.app.state, "ctx", None)
    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    if db_pool is None:
        raise HTTPException(status_code=503, detail="PR linear-link service unavailable")

    from neura.server.pr_linear_links import find_prs_for_linear_issue

    try:
        linked = await find_prs_for_linear_issue(
            db_pool,
            tenant_id=resolved_tenant_id,
            linear_identifier=identifier,
            state=state,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    _ = user  # auth check; user identity isn't needed for the projection.
    return {
        "identifier": identifier,
        "prs": [
            {
                "pr_number": pr.pr_number,
                "repo_owner": pr.repo_owner,
                "repo_name": pr.repo_name,
                "title": pr.title,
                "state": pr.state,
                "html_url": pr.html_url,
                "author_login": pr.author_login,
                "updated_at": pr.updated_at,
            }
            for pr in linked
        ],
    }


@admin_orchestration_router.get(
    "/proxy/onboarding/{user_id}/state",
    response_model=ProxyPayloadResponse,
)
async def get_proxy_onboarding_state(
    user_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Read onboarding wizard state scoped to the authenticated caller."""
    user = _require_authenticated_user(request)
    requester_id = _user_value(user, "id")
    requester_role = _user_value(user, "role")
    if requester_id != user_id and requester_role != "admin":
        raise HTTPException(status_code=403, detail="Cannot read another user's onboarding state")
    result = await _call_ctx_service(
        request,
        service_attrs=(
            "onboarding_proxy_service",
            "org_brain_proxy_service",
            "admin_orchestration_service",
        ),
        method_names=("get_onboarding_state",),
        unavailable_detail="Onboarding proxy service unavailable",
        tenant_id=_tenant_id(request, tenant_id),
        user=user,
        user_id=user_id,
    )
    return _as_mapping(result)


@admin_orchestration_router.get("/proxy/meetings/{meeting_id}", response_model=ProxyPayloadResponse)
async def get_proxy_meeting(
    meeting_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Read a meeting payload scoped to the authenticated caller."""
    user = _require_authenticated_user(request)
    try:
        result = await _call_ctx_service(
            request,
            service_attrs=(
                "meeting_proxy_service",
                "org_brain_proxy_service",
                "admin_orchestration_service",
            ),
            method_names=("get_meeting",),
            unavailable_detail="Meeting proxy service unavailable",
            tenant_id=_tenant_id(request, tenant_id),
            user=user,
            meeting_id=meeting_id,
            id=meeting_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Meeting not found") from exc
    return _as_mapping(result)


@admin_orchestration_router.post(
    "/proxy/meetings/{meeting_id}/action-items/{action_item_id}/approve",
    response_model=MeetingActionResponse,
)
async def approve_meeting_action_item(
    meeting_id: str,
    action_item_id: str,
    request: Request,
    body: MeetingActionRequest = _DEFAULT_MEETING_ACTION_BODY,
    tenant_id: str | None = Query(default=None),
) -> MeetingActionResponse:
    """Approve a meeting action item and create a Linear draft through the service seam."""
    user = _require_authenticated_user(request)
    try:
        result = await _call_ctx_service(
            request,
            service_attrs=(
                "meeting_action_service",
                "meeting_intelligence_service",
                "admin_orchestration_service",
            ),
            method_names=("approve_action_item", "approve_meeting_action_item"),
            unavailable_detail="Meeting action service unavailable",
            tenant_id=_tenant_id(request, tenant_id),
            user=user,
            meeting_id=meeting_id,
            action_item_id=action_item_id,
            linear_team_id=body.linear_team_id,
            linear_project_id=body.linear_project_id,
            linear_label_ids=body.linear_label_ids,
            description=body.description,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Action item not found") from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Meeting not found") from exc
    except ActionItemStateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LinearWritebackUnavailableError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    payload = _as_mapping(result)
    return MeetingActionResponse(
        meeting_id=str(payload.get("meeting_id") or meeting_id),
        action_item=dict(payload.get("action_item") or {}),
    )


@admin_orchestration_router.post(
    "/proxy/meetings/{meeting_id}/action-items/{action_item_id}/discard",
    response_model=MeetingActionResponse,
)
async def discard_meeting_action_item(
    meeting_id: str,
    action_item_id: str,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> MeetingActionResponse:
    """Discard a meeting action item without creating a Linear issue."""
    user = _require_authenticated_user(request)
    try:
        result = await _call_ctx_service(
            request,
            service_attrs=(
                "meeting_action_service",
                "meeting_intelligence_service",
                "admin_orchestration_service",
            ),
            method_names=("discard_action_item", "discard_meeting_action_item"),
            unavailable_detail="Meeting action service unavailable",
            tenant_id=_tenant_id(request, tenant_id),
            user=user,
            meeting_id=meeting_id,
            action_item_id=action_item_id,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Action item not found") from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Meeting not found") from exc
    except ActionItemStateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    payload = _as_mapping(result)
    return MeetingActionResponse(
        meeting_id=str(payload.get("meeting_id") or meeting_id),
        action_item=dict(payload.get("action_item") or {}),
    )


@admin_orchestration_router.post(
    "/proxy/meetings/{meeting_id}/preferences/briefs",
    response_model=MeetingBriefPreferenceResponse,
)
async def set_meeting_brief_preference(
    meeting_id: str,
    body: MeetingBriefPreferenceRequest,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> MeetingBriefPreferenceResponse:
    """Persist the caller's opt-in/out state for pre-meeting briefs."""
    user = _require_authenticated_user(request)
    try:
        result = await _call_ctx_service(
            request,
            service_attrs=(
                "meeting_preferences_service",
                "meeting_intelligence_service",
                "admin_orchestration_service",
            ),
            method_names=("set_brief_preference", "set_meeting_brief_preference"),
            unavailable_detail="Meeting preference service unavailable",
            tenant_id=_tenant_id(request, tenant_id),
            user=user,
            user_id=_user_value(user, "id"),
            meeting_id=meeting_id,
            enabled=body.enabled,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Meeting not found") from exc
    payload = _as_mapping(result)
    return MeetingBriefPreferenceResponse(
        meeting_id=str(payload.get("meeting_id") or meeting_id),
        preferences=dict(payload.get("preferences") or {}),
    )


@admin_orchestration_router.post(
    "/proxy/admin/seed-test-data",
    response_model=SeedTestDataResponse,
)
async def seed_test_data(
    body: SeedTestDataRequest,
    request: Request,
    tenant_id: str | None = Query(default=None),
) -> SeedTestDataResponse:
    """Seed sandbox fixture data for E2E flows through an injected service."""
    user = _require_admin(request)
    resolved_tenant_id = _tenant_id(request, tenant_id)
    try:
        result = await _call_ctx_service(
            request,
            service_attrs=("e2e_seed_service", "admin_orchestration_service"),
            method_names=("seed_test_data",),
            unavailable_detail="E2E seed service unavailable",
            tenant_id=resolved_tenant_id,
            user=user,
            scenario=body.scenario,
            args=body.args,
            body=body.model_dump(),
        )
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        result = await _seed_e2e_fixture_from_db(
            request,
            tenant_id=resolved_tenant_id,
            scenario=body.scenario,
            args=body.args,
        )
    payload = _as_mapping(result)
    return SeedTestDataResponse(
        seed_id=payload.get("seed_id"),
        created=dict(payload.get("created") or {}),
        result=payload,
    )


def _require_admin(request: Request) -> Any:
    user = _require_authenticated_user(request)
    role = _user_value(user, "role")
    if role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def _require_authenticated_user(request: Request) -> Any:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if _user_value(user, "is_active", default=True) is False:
        raise HTTPException(status_code=403, detail="Account is inactive")
    return user


def _user_value(user: Any, key: str, *, default: Any = None) -> Any:
    if isinstance(user, dict):
        return user.get(key, default)
    return getattr(user, key, default)


def _tenant_id(request: Request, tenant_id: str | None) -> str:
    state_tenant_id = getattr(request.state, "tenant_id", None)
    if state_tenant_id:
        return str(state_tenant_id)
    return tenant_id or DEFAULT_TENANT_ID


async def _read_entity_from_db(
    request: Request,
    *,
    tenant_id: str,
    entity_id: str,
    asker_user_id: str,
) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "entity_read_repo", None) if ctx else None
    if repo is None:
        db_pool = getattr(ctx, "db_pool", None) if ctx else None
        if db_pool is None:
            raise HTTPException(status_code=503, detail="Entity proxy service unavailable")
        from neura.db.repositories.entity_read_repo import EntityReadRepository

        repo = EntityReadRepository(db_pool)
    entity = await repo.get_entity(
        tenant_id=tenant_id,
        entity_id=entity_id,
        asker_user_id=asker_user_id or None,
    )
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    return entity


async def _read_pr_companion_from_db(
    request: Request,
    *,
    tenant_id: str,
    number: int,
    asker_user_id: str,
    owner: str | None = None,
    repo: str | None = None,
) -> dict[str, Any]:
    ctx = getattr(request.app.state, "ctx", None)
    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    if db_pool is None:
        raise HTTPException(status_code=503, detail="PR proxy service unavailable")

    source_id_pattern = f"github-pr:{owner}/{repo}#{number}" if owner and repo else f"%#{number}"

    pr_rows = await _execute_proxy_select(
        db_pool,
        """
        SELECT
            id,
            tenant_id,
            slug,
            display_name,
            properties,
            metadata,
            source,
            source_id,
            source_ref,
            visibility_scope,
            created_at,
            updated_at
        FROM entities
        WHERE tenant_id = %s
          AND entity_type = %s
          AND source = %s
          AND source_id LIKE %s
        ORDER BY updated_at DESC
        LIMIT 25
        """,
        (tenant_id, "artifact", "github", source_id_pattern),
        tenant_id=tenant_id,
    )
    pr_row = _matching_pr_row(
        pr_rows,
        number=number,
        asker_user_id=asker_user_id,
        owner=owner,
        repo=repo,
    )
    if pr_row is None:
        raise HTTPException(status_code=404, detail="PR Companion not found")
    if not (owner and repo):
        logger = _get_pr_lookup_logger()
        logger.warning(
            "legacy_pr_lookup",
            number=number,
            tenant_id=tenant_id,
            source_id=pr_row.get("source_id"),
            candidate_count=len(pr_rows),
        )

    decision_rows = await _execute_proxy_select(
        db_pool,
        """
        SELECT
            e.id AS edge_id,
            e.properties AS edge_properties,
            d.id AS decision_id,
            d.slug AS decision_slug,
            d.display_name AS decision_display_name,
            d.properties AS decision_properties,
            d.source_ref AS decision_source_ref
        FROM edges e
        JOIN entities d
          ON d.tenant_id = e.tenant_id
         AND d.id = e.to_entity_id
        WHERE e.tenant_id = %s
          AND e.from_entity_id = %s
          AND e.edge_type = %s
          AND d.entity_type = %s
        ORDER BY d.display_name ASC
        """,
        (tenant_id, pr_row["id"], "REFERENCES_DECISION", "decision"),
        tenant_id=tenant_id,
    )
    evidence_rows = await _read_pr_workbench_evidence(pr_row, number=number)
    return _pr_companion_payload(pr_row, decision_rows, evidence_rows)


async def _read_pr_workbench_evidence(
    pr_row: dict[str, Any],
    *,
    number: int,
) -> list[dict[str, Any]]:
    repo_full_name = _pr_row_repo_full_name(pr_row)
    if not repo_full_name:
        return []
    try:
        from neura.agent_workbench.pool import AgentWorkbenchNotConfiguredError, get_pool
        from neura.agent_workbench.repositories import PREvidenceRepo
        from neura.agent_workbench.storage import build_storage_from_settings
        from neura.config import get_settings

        pool = await get_pool()
        rows, _ = await PREvidenceRepo(pool).list(
            repo=repo_full_name,
            pr_number=number,
            kind=None,
            agent_id=None,
            tags_any=[],
            limit=25,
            offset=0,
        )
        storage = build_storage_from_settings(get_settings())
    except AgentWorkbenchNotConfiguredError:
        return []
    except Exception as exc:  # noqa: BLE001
        _get_pr_lookup_logger().warning(
            "pr_companion.workbench_evidence_unavailable",
            repo=repo_full_name,
            number=number,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return []
    evidence_rows = [row.model_dump(mode="json") for row in rows]
    await _hydrate_workbench_evidence_urls(evidence_rows, storage=storage)
    return evidence_rows


async def _hydrate_workbench_evidence_urls(
    rows: list[dict[str, Any]],
    *,
    storage: Any,
    ttl_seconds: int = 3600,
) -> None:
    from neura.agent_workbench.storage import is_private_r2_api_url

    for row in rows:
        public_url = row.get("public_url")
        if public_url and not is_private_r2_api_url(str(public_url)):
            continue
        r2_key = row.get("r2_key")
        if not r2_key:
            continue
        try:
            row["display_url"] = await storage.presign_get(str(r2_key), ttl_seconds=ttl_seconds)
            row["display_url_ttl_seconds"] = ttl_seconds
        except Exception as exc:  # noqa: BLE001
            _get_pr_lookup_logger().warning(
                "pr_companion.workbench_evidence_presign_failed",
                evidence_id=row.get("id"),
                r2_key=r2_key,
                error=str(exc),
                error_type=type(exc).__name__,
            )


async def _execute_proxy_select(
    db_pool: Any,
    query: str,
    args: tuple[Any, ...],
    *,
    tenant_id: str,
) -> list[dict[str, Any]]:
    if getattr(db_pool, "dialect", None) != "postgres":
        return await db_pool.execute(query, args)

    from neura.db.connection import translate_placeholders
    from neura.db.tenant_context import with_tenant

    async with with_tenant(db_pool, tenant_id) as conn:
        if conn is None:
            return []
        records = await conn.fetch(translate_placeholders(query, len(args)), *args)
        return [dict(row) for row in records]


def _matching_pr_row(
    rows: list[dict[str, Any]],
    *,
    number: int,
    asker_user_id: str,
    owner: str | None = None,
    repo: str | None = None,
) -> dict[str, Any] | None:
    expected_source_id = f"github-pr:{owner}/{repo}#{number}" if owner and repo else None
    for row in rows:
        if not _proxy_visible_to_asker(row.get("visibility_scope"), asker_user_id):
            continue
        properties = _json_loads(row.get("properties"), {})
        pr = properties.get("pr") if isinstance(properties, dict) else None
        if not isinstance(pr, dict):
            continue
        if properties.get("subtype") != "github_pr":
            continue
        if _int_value(pr.get("number")) != number:
            continue
        if expected_source_id is not None and row.get("source_id") != expected_source_id:
            continue
        return row
    return None


def _get_pr_lookup_logger() -> Any:
    """Return a structlog logger for PR lookup warnings.

    Isolated as a helper so tests can monkeypatch the import cheaply.
    """
    import structlog

    return structlog.get_logger("neura.server.api_admin_orchestration")


def _pr_companion_payload(
    pr_row: dict[str, Any],
    decision_rows: list[dict[str, Any]],
    evidence_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    properties = _json_loads(pr_row.get("properties"), {})
    metadata = _json_loads(pr_row.get("metadata"), {})
    properties = properties if isinstance(properties, dict) else {}
    metadata = metadata if isinstance(metadata, dict) else {}
    pr = properties.get("pr") if isinstance(properties, dict) else {}
    repository = properties.get("repository") if isinstance(properties, dict) else {}
    pr_data = pr if isinstance(pr, dict) else {}
    repo_data = repository if isinstance(repository, dict) else {}
    source = _pr_companion_source(pr_row, pr_data, repo_data)
    decision_items = _decision_linked_items(decision_rows, source)
    evidence_items = _workbench_evidence_linked_items(evidence_rows or [])
    test_media = _workbench_test_media(evidence_rows or [])
    discussed_in = _trace_discussed_in(properties, metadata, source)
    number = _int_value(pr_data.get("number")) or 0
    return {
        "number": number,
        "title": str(pr_data.get("title") or pr_row.get("display_name") or f"PR #{number}"),
        "repository": repo_data.get("full_name") or _ref_repo_name(pr_data),
        "author": _pr_author(pr_data),
        "state": str(pr_data.get("state") or "unknown"),
        "base_branch": _ref_value(pr_data.get("base"), "ref"),
        "head_branch": _ref_value(pr_data.get("head"), "ref"),
        "opened_at": pr_data.get("created_at"),
        "updated_at": pr_data.get("updated_at") or _timestamp_value(pr_row.get("updated_at")),
        "commit_count": _int_value(pr_data.get("commits")),
        "github_url": _pr_html_url(pr_data) or pr_row.get("source_ref"),
        "readiness": _pr_readiness(pr_data),
        "evidence_timeline": _pr_evidence_timeline(pr_data, source),
        "linked_work": [],
        "artifacts": [*decision_items, *evidence_items],
        "test_media": test_media,
        "discussed_in": discussed_in,
        "compiled_summary": _pr_compiled_summary(pr_data, repo_data, decision_items, source),
        "per_asker_addenda": [],
        "decision_references": properties.get("decision_references", []),
        "decision_reference_state": properties.get("decision_reference_state", {}),
        "entity_id": pr_row.get("id"),
        "source_id": pr_row.get("source_id"),
    }


def _trace_discussed_in(
    properties: dict[str, Any],
    metadata: dict[str, Any],
    source: dict[str, Any],
) -> list[dict[str, Any]]:
    trace_payloads = (
        properties.get("discussed_in"),
        metadata.get("discussed_in"),
        _nested_value(properties, "trace", "discussed_in"),
        _nested_value(metadata, "trace", "discussed_in"),
        _nested_value(properties, "cross_source_trace", "discussed_in"),
        _nested_value(metadata, "cross_source_trace", "discussed_in"),
    )
    items: list[dict[str, Any]] = []
    for payload in trace_payloads:
        if not isinstance(payload, list):
            continue
        for raw_item in payload:
            if not isinstance(raw_item, dict):
                continue
            normalized = _discussed_in_item(raw_item, source)
            if normalized["id"] not in {item["id"] for item in items}:
                items.append(normalized)
    return items


def _discussed_in_item(raw_item: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    item_source = raw_item.get("source") if isinstance(raw_item.get("source"), dict) else source
    item_id = (
        raw_item.get("id")
        or raw_item.get("entity_id")
        or raw_item.get("source_id")
        or raw_item.get("url")
        or raw_item.get("title")
        or "discussion"
    )
    return {
        "id": str(item_id),
        "title": str(raw_item.get("title") or raw_item.get("display_name") or item_id),
        "description": raw_item.get("description") or raw_item.get("excerpt"),
        "location": raw_item.get("location") or raw_item.get("source_system"),
        "occurred_at": raw_item.get("occurred_at") or raw_item.get("timestamp"),
        "url": raw_item.get("url") or raw_item.get("source_url"),
        "source_system": raw_item.get("source_system") or item_source.get("source_system"),
        "asker_visibility": raw_item.get("asker_visibility")
        if raw_item.get("asker_visibility") is not None
        else {"visible": True},
        "sources": [item_source],
    }


def _nested_value(value: dict[str, Any], *path: str) -> Any:
    current: Any = value
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _pr_companion_source(
    pr_row: dict[str, Any],
    pr_data: dict[str, Any],
    repo_data: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": str(pr_row.get("id")),
        "source_system": "github",
        "source_label": "GitHub PR",
        "metadata": repo_data.get("full_name") or _ref_repo_name(pr_data),
        "timestamp": pr_data.get("updated_at") or pr_data.get("created_at"),
        "excerpt": str(pr_data.get("title") or pr_row.get("display_name") or ""),
        "source_url": _pr_html_url(pr_data) or pr_row.get("source_ref"),
        "confidence": 1.0,
        "status": "default",
    }


def _pr_row_repo_full_name(pr_row: dict[str, Any]) -> str | None:
    properties = _json_loads(pr_row.get("properties"), {})
    properties = properties if isinstance(properties, dict) else {}
    pr_data = properties.get("pr") if isinstance(properties.get("pr"), dict) else {}
    repo_data = (
        properties.get("repository") if isinstance(properties.get("repository"), dict) else {}
    )
    full_name = repo_data.get("full_name") or _ref_repo_name(pr_data)
    return str(full_name) if full_name else None


def _decision_linked_items(
    rows: list[dict[str, Any]],
    source: dict[str, Any],
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in rows:
        edge_properties = _json_loads(row.get("edge_properties"), {})
        decision_properties = _json_loads(row.get("decision_properties"), {})
        description = edge_properties.get("reference") or decision_properties.get("reference")
        items.append(
            {
                "id": str(row.get("decision_id") or row.get("edge_id")),
                "title": str(row.get("decision_display_name") or row.get("decision_slug")),
                "description": str(description) if description else None,
                "status": "referenced",
                "url": row.get("decision_source_ref"),
                "sources": [source],
            }
        )
    return items


def _workbench_evidence_source(row: dict[str, Any]) -> dict[str, Any]:
    title = str(row.get("title") or row.get("filename") or "PR evidence")
    return {
        "id": f"pr-evidence-{row.get('id')}",
        "source_system": "neura",
        "source_label": "Neura PR evidence",
        "metadata": row.get("agent_id"),
        "timestamp": row.get("created_at"),
        "excerpt": title,
        "source_url": _workbench_evidence_url(row),
        "confidence": 1.0,
        "status": row.get("kind") or "evidence",
    }


def _workbench_evidence_media_kind(row: dict[str, Any]) -> str | None:
    metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    media_kind = metadata.get("media_kind")
    if media_kind in {"image", "video"}:
        return str(media_kind)
    content_type = str(row.get("content_type") or "").split(";", 1)[0].lower()
    if content_type == "image/png":
        return "image"
    if content_type == "video/webm":
        return "video"
    return None


def _workbench_evidence_linked_items(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in rows:
        if _workbench_evidence_media_kind(row) is not None:
            continue
        title = str(row.get("title") or row.get("filename") or "PR evidence")
        items.append(
            {
                "id": f"pr-evidence-{row.get('id')}",
                "title": title,
                "description": row.get("description") or row.get("filename"),
                "status": row.get("kind"),
                "url": _workbench_evidence_url(row),
                "sources": [_workbench_evidence_source(row)],
            }
        )
    return items


def _workbench_test_media(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in rows:
        media_kind = _workbench_evidence_media_kind(row)
        if media_kind is None:
            continue
        title = str(row.get("title") or row.get("filename") or "PR evidence")
        items.append(
            {
                "id": f"pr-evidence-{row.get('id')}",
                "title": title,
                "status": row.get("kind"),
                "caption": row.get("description") or row.get("filename"),
                "media_url": _workbench_evidence_url(row),
                "content_type": row.get("content_type"),
                "media_kind": media_kind,
                "greptile_score": None,
                "sources": [_workbench_evidence_source(row)],
            }
        )
    return items


def _workbench_evidence_url(row: dict[str, Any]) -> str | None:
    display_url = row.get("display_url")
    if display_url:
        return str(display_url)
    public_url = row.get("public_url")
    if public_url:
        return str(public_url)
    return None


def _pr_readiness(pr_data: dict[str, Any]) -> dict[str, Any]:
    state = str(pr_data.get("state") or "unknown")
    merged = bool(pr_data.get("merged")) or bool(pr_data.get("merged_at"))
    draft = bool(pr_data.get("draft"))
    merge_conflicts = pr_data.get("mergeable") is False
    blockers: list[str] = []
    if draft:
        blockers.append("PR is marked as draft")
    if merge_conflicts:
        blockers.append("GitHub reports merge conflicts")
    if not merged and state == "open":
        blockers.append("Review status is not materialized yet")
    if merged:
        status_value = "ready"
        title = "PR merged"
    elif state == "closed":
        status_value = "blocked"
        title = "PR closed without merge"
    elif blockers:
        status_value = "not_ready" if draft or merge_conflicts else "awaiting_approval"
        title = "Awaiting PR review data"
    else:
        status_value = "awaiting_approval"
        title = "Awaiting PR review data"
    return {
        "status": status_value,
        "title": title,
        "blockers": blockers,
        "approvals": 0,
        "changes_requested": 0,
        "merge_conflicts": merge_conflicts,
        "greptile_score": None,
        "browser_test_status": None,
    }


def _pr_evidence_timeline(
    pr_data: dict[str, Any],
    source: dict[str, Any],
) -> list[dict[str, Any]]:
    events = [
        ("opened", pr_data.get("created_at"), "PR opened", None),
        ("updated", pr_data.get("updated_at"), "PR updated", None),
        ("merged", pr_data.get("merged_at"), "PR merged", None),
        ("closed", pr_data.get("closed_at"), "PR closed", None),
    ]
    return [
        {
            "id": event_id,
            "occurred_at": occurred_at,
            "title": title,
            "description": description,
            "source": source,
        }
        for event_id, occurred_at, title, description in events
        if occurred_at
    ]


def _pr_compiled_summary(
    pr_data: dict[str, Any],
    repo_data: dict[str, Any],
    decision_items: list[dict[str, Any]],
    source: dict[str, Any],
) -> list[dict[str, Any]]:
    number = _int_value(pr_data.get("number")) or 0
    title = str(pr_data.get("title") or f"PR #{number}")
    repository = repo_data.get("full_name") or _ref_repo_name(pr_data) or "unknown repository"
    claims = [
        {
            "id": "github-pr-summary",
            "text": (
                f"PR #{number} in {repository} is {pr_data.get('state') or 'unknown'}: {title}."
            ),
            "sources": [source],
        }
    ]
    if decision_items:
        decision_titles = ", ".join(str(item["title"]) for item in decision_items[:5])
        claims.append(
            {
                "id": "github-pr-decision-references",
                "text": (
                    f"This PR explicitly references {len(decision_items)} decision(s): "
                    f"{decision_titles}."
                ),
                "sources": [source],
            }
        )
    return claims


def _proxy_visible_to_asker(value: Any, asker_user_id: str | None) -> bool:
    scope = _json_loads(value, None)
    if scope in (None, "", {}, []):
        return True
    if scope in ("*", "workspace"):
        return True
    if asker_user_id is None:
        return False
    if isinstance(scope, dict):
        scope_type = scope.get("scope") or scope.get("type") or scope.get("visibility_scope")
        if scope_type in ("*", "workspace"):
            return True
        for key in ("visible_to_user_ids", "user_ids", "allowed_user_ids", "members", "users"):
            nested_scope = scope.get(key)
            if nested_scope not in (None, "", {}, []) and _proxy_visible_to_asker(
                nested_scope, asker_user_id
            ):
                return True
        owner_user_id = scope.get("owner_user_id")
        if owner_user_id in (None, "", {}, []):
            return False
        return _proxy_visible_to_asker(owner_user_id, asker_user_id)
    if isinstance(scope, list | tuple | set):
        return any(_proxy_visible_to_asker(item, asker_user_id) for item in scope)
    return str(scope) in {asker_user_id, f"user:{asker_user_id}"}


def _json_loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, dict | list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return default
        return parsed if parsed is not None else default
    return default


def _int_value(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _timestamp_value(value: Any) -> str | None:
    if value is None:
        return None
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        return str(isoformat())
    return str(value)


def _pr_author(pr_data: dict[str, Any]) -> str | None:
    author = pr_data.get("author")
    if isinstance(author, dict):
        login = author.get("login")
        return str(login) if login else None
    return None


def _pr_html_url(pr_data: dict[str, Any]) -> str | None:
    urls = pr_data.get("urls")
    if isinstance(urls, dict):
        html_url = urls.get("html")
        return str(html_url) if html_url else None
    return None


def _ref_value(value: Any, key: str) -> str | None:
    if isinstance(value, dict):
        ref_value = value.get(key)
        return str(ref_value) if ref_value else None
    return None


def _ref_repo_name(pr_data: dict[str, Any]) -> str | None:
    base_repo = _ref_value(pr_data.get("base"), "repo_full_name")
    if base_repo:
        return base_repo
    return _ref_value(pr_data.get("head"), "repo_full_name")


async def _seed_e2e_fixture_from_db(
    request: Request,
    *,
    tenant_id: str,
    scenario: str | None,
    args: dict[str, Any],
) -> dict[str, Any]:
    ctx = getattr(request.app.state, "ctx", None)
    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    if db_pool is None:
        raise HTTPException(status_code=503, detail="E2E seed service unavailable")

    from neura.db.sql_dialect import upsert_sql

    seed_id = str(args.get("seed_id") or scenario or "phase-1-profile")
    source_mix = ["teams", "outlook_calendar", "figma"]
    entities = [
        _seed_entity(
            tenant_id,
            "person",
            "sapna-g",
            "Sapna G",
            {
                "title": "Product Lead",
                "email": "sapna.g@abhirupghosh.com",
                "source_mix": source_mix,
                "timeline_entries": [
                    {"source_system": "teams", "label": "Teams planning thread"},
                    {"source_system": "outlook_calendar", "label": "Launch review"},
                    {"source_system": "figma", "label": "Profile mockup review"},
                ],
            },
            source="e2e_seed",
            source_id=seed_id,
        ),
        _seed_entity(
            tenant_id,
            "artifact",
            "teams-message-sapna-g-phase-1",
            "Teams planning thread",
            {"subtype": "teams_message", "source_system": "teams"},
            source="teams",
            source_id=f"{seed_id}:teams",
        ),
        _seed_entity(
            tenant_id,
            "meeting",
            "outlook-meeting-launch-review",
            "Launch review",
            {"subtype": "outlook_calendar_event", "source_system": "outlook_calendar"},
            source="outlook_calendar",
            source_id=f"{seed_id}:calendar",
        ),
        _seed_entity(
            tenant_id,
            "artifact",
            "figma-frame-profile-page",
            "Profile page mockup review",
            {"subtype": "figma_frame", "source_system": "figma"},
            source="figma",
            source_id=f"{seed_id}:figma",
        ),
    ]
    entity_sql = upsert_sql(
        table="entities",
        insert_columns=(
            "id",
            "tenant_id",
            "entity_type",
            "slug",
            "display_name",
            "aliases",
            "properties",
            "metadata",
            "source",
            "source_id",
            "source_ref",
            "visibility_scope",
            "compiled_truth_dirty",
        ),
        conflict_columns=("tenant_id", "entity_type", "slug"),
        update_columns=(
            "display_name",
            "aliases",
            "properties",
            "metadata",
            "source",
            "source_id",
            "source_ref",
            "visibility_scope",
            "compiled_truth_dirty",
        ),
        dialect=db_pool.dialect,
    )
    for entity in entities:
        await _execute_seed_sql(db_pool, entity_sql, entity, tenant_id=tenant_id)

    person_id = entities[0][0]
    edge_rows = [
        _seed_edge(tenant_id, person_id, entities[1][0], "TEAMS_TOUCHPOINT", "teams", seed_id),
        _seed_edge(
            tenant_id,
            person_id,
            entities[2][0],
            "CALENDAR_TOUCHPOINT",
            "outlook_calendar",
            seed_id,
        ),
        _seed_edge(tenant_id, person_id, entities[3][0], "FIGMA_TOUCHPOINT", "figma", seed_id),
    ]
    edge_sql = upsert_sql(
        table="edges",
        insert_columns=(
            "id",
            "tenant_id",
            "from_entity_id",
            "to_entity_id",
            "edge_type",
            "confidence",
            "source",
            "source_id",
            "source_ref",
            "properties",
            "metadata",
        ),
        conflict_columns=(
            "tenant_id",
            "source",
            "source_id",
            "from_entity_id",
            "to_entity_id",
            "edge_type",
        ),
        update_columns=("confidence", "source_ref", "properties", "metadata"),
        dialect=db_pool.dialect,
    )
    for edge in edge_rows:
        await _execute_seed_sql(db_pool, edge_sql, edge, tenant_id=tenant_id)

    return {
        "seed_id": seed_id,
        "created": {"persons": 1, "artifacts": 2, "meetings": 1, "edges": 3},
        "profile_slug": "sapna-g",
        "source_mix": source_mix,
    }


def _seed_entity(
    tenant_id: str,
    entity_type: str,
    slug: str,
    display_name: str,
    properties: dict[str, Any],
    *,
    source: str,
    source_id: str,
) -> tuple[Any, ...]:
    entity_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{tenant_id}:entity:{entity_type}:{slug}"))
    return (
        entity_id,
        tenant_id,
        entity_type,
        slug,
        display_name,
        json.dumps(["sapna"] if slug == "sapna-g" else []),
        json.dumps(properties, sort_keys=True),
        json.dumps({"seed": "e2e", "source_mix": properties.get("source_mix", [source])}),
        source,
        source_id,
        f"seed:{source_id}",
        json.dumps({"scope": "workspace"}),
        False,
    )


def _seed_edge(
    tenant_id: str,
    from_entity_id: str,
    to_entity_id: str,
    edge_type: str,
    source: str,
    seed_id: str,
) -> tuple[Any, ...]:
    source_id = f"{seed_id}:{edge_type}:{to_entity_id}"
    edge_id = str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"{tenant_id}:edge:{from_entity_id}:{to_entity_id}:{edge_type}",
        )
    )
    return (
        edge_id,
        tenant_id,
        from_entity_id,
        to_entity_id,
        edge_type,
        "1.0000",
        source,
        source_id,
        f"seed:{source_id}",
        json.dumps({"seed": "e2e", "source_system": source}),
        json.dumps({"seed": "e2e"}),
    )


async def _execute_seed_sql(
    db_pool: Any,
    query: str,
    args: tuple[Any, ...],
    *,
    tenant_id: str,
) -> None:
    if getattr(db_pool, "dialect", None) != "postgres":
        await db_pool.execute(query, args)
        return

    from neura.db.connection import translate_placeholders
    from neura.db.tenant_context import with_tenant

    async with with_tenant(db_pool, tenant_id) as conn:
        if conn is None:
            raise HTTPException(status_code=503, detail="E2E seed service unavailable")
        await conn.execute(translate_placeholders(query, len(args)), *args)


async def _call_ctx_service(
    request: Request,
    *,
    service_attrs: tuple[str, ...],
    method_names: tuple[str, ...],
    unavailable_detail: str,
    **kwargs: Any,
) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    if ctx is None:
        raise HTTPException(status_code=503, detail=unavailable_detail)

    for service_attr in service_attrs:
        service = getattr(ctx, service_attr, None)
        if service is None:
            continue
        for method_name in method_names:
            method = getattr(service, method_name, None)
            if method is None:
                continue
            return await _invoke(method, kwargs)

    raise HTTPException(status_code=503, detail=unavailable_detail)


async def _invoke(method: Callable[..., Any], kwargs: dict[str, Any]) -> Any:
    accepted_kwargs = _accepted_kwargs(method, kwargs)
    result = method(**accepted_kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


def _accepted_kwargs(method: Callable[..., Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    signature = inspect.signature(method)
    parameters = signature.parameters.values()
    if any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters):
        return kwargs

    accepted_names = {
        parameter.name
        for parameter in parameters
        if parameter.kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    return {name: value for name, value in kwargs.items() if name in accepted_names}


def _as_mapping(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, BaseModel):
        return value.model_dump()
    if is_dataclass(value):
        return asdict(value)
    return dict(vars(value))
