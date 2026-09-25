"""GitHub API client for posting review responses."""

from __future__ import annotations

import asyncio
import base64
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import structlog

logger = structlog.get_logger(__name__)

_DEFAULT_BASE_URL = "https://api.github.com"
_DEFAULT_TIMEOUT = 30.0
_MAX_RETRIES = 3
_RETRY_BACKOFF = 1.0
_RATE_LIMIT_MAX_WAIT = 120

# Auto-pagination cap. 5 pages × 100 items = 500 items max per resource. Beyond
# this we set ``has_more=True`` so callers can degrade gracefully instead of
# blocking on an unbounded fetch loop.
_DEFAULT_PAGE_CAP = 5
_DEFAULT_PER_PAGE = 100
# GET /pulls/{n}/commits is capped server-side at 250 commits.
_PR_COMMITS_MAX = 250
_PR_COMMITS_PAGE_CAP = 3

_LINK_NEXT_RE = re.compile(r'<([^>]+)>;\s*rel="next"')


@dataclass(frozen=True)
class PaginatedResult:
    """List of items plus a flag indicating whether more pages exist beyond the cap."""

    items: list[dict[str, Any]]
    has_more: bool


@dataclass(frozen=True)
class PRDiff:
    """Unified-diff text for a PR along with the head/base commit SHAs."""

    diff: str
    head_sha: str
    base_sha: str


@dataclass(frozen=True)
class OpenPRsIndex:
    """Open PRs indexed for stack-resolution lookups.

    ``by_head_ref`` maps ``head.ref`` → PR record (single PR per head ref by
    GitHub invariant: one open PR per head/base pair, head refs aren't shared
    across open PRs in the same repo).

    ``by_base_ref`` maps ``base.ref`` → list of PR records (multiple open PRs
    can share a base ref — that's how the stack tip branches).

    ``has_more`` is ``True`` when the underlying paginator hit its cap and
    GitHub still advertised another page. Stack resolution beyond ~500 open
    PRs is best-effort.
    """

    by_head_ref: dict[str, dict[str, Any]]
    by_base_ref: dict[str, list[dict[str, Any]]]
    has_more: bool


@dataclass(frozen=True)
class ReviewThreadsResult:
    """GraphQL review-thread state for a PR plus the conversation comment slice.

    ``threads`` are the raw GraphQL ``ReviewThread`` nodes (with their nested
    ``comments.nodes`` carrying ``databaseId``/``isMinimized``/``minimizedReason``).
    ``issue_comments`` are the PR-level (issue) comments with the same
    GraphQL minimized state — fetched in the same round-trip so the caller
    can merge both sides of the comments endpoint without a second request.
    ``has_more`` mirrors the ``has_more`` flag used by the REST paginator so
    the consuming UI can render a "load more" affordance consistently.
    """

    threads: list[dict[str, Any]]
    issue_comments: list[dict[str, Any]]
    has_more: bool


def _next_page_url(link_header: str | None) -> str | None:
    """Extract the ``rel="next"`` URL from a GitHub ``Link`` header.

    GitHub uses RFC 5988 link headers for pagination; we only consume ``next``
    since we walk pages forward until the cap.
    """
    if not link_header:
        return None
    match = _LINK_NEXT_RE.search(link_header)
    return match.group(1) if match else None


def _is_rate_limited_response(response: httpx.Response) -> bool:
    """Whether a response is GitHub throttling us (primary or secondary limit).

    Primary limits are a 403 (or 429) with ``x-ratelimit-remaining: 0``;
    secondary limits are a 403/429 whose body says "rate limit". A plain
    permission 403 matches neither and is surfaced as an error.
    """
    if response.status_code not in (403, 429):
        return False
    if response.status_code == 429:
        return True
    if response.headers.get("x-ratelimit-remaining") == "0":
        return True
    return "rate limit" in response.text.lower()


def _rate_limit_reset_at(response: httpx.Response) -> float | None:
    """Epoch seconds at which GitHub says a throttled request may be retried.

    ``Retry-After`` (secondary limits) wins; otherwise the primary-limit
    ``x-ratelimit-reset`` epoch. ``None`` when neither header is usable.
    Uncapped: this is GitHub's deadline, not how long we are willing to wait.
    """
    retry_after = response.headers.get("Retry-After")
    if retry_after is not None:
        try:
            return time.time() + max(int(retry_after), 0)
        except ValueError:
            pass
    reset = response.headers.get("x-ratelimit-reset")
    if reset is not None:
        try:
            # +1: the reset epoch is truncated to the second.
            return float(int(reset) + 1)
        except ValueError:
            pass
    return None


def _rate_limit_wait_seconds(response: httpx.Response) -> float:
    """Seconds until GitHub allows a retry (uncapped); 60s when it does not say."""
    retry_after = response.headers.get("Retry-After")
    if retry_after is not None:
        try:
            return float(max(int(retry_after), 0))
        except ValueError:
            pass
    reset = response.headers.get("x-ratelimit-reset")
    if reset is not None:
        try:
            return float(max(int(reset) - int(time.time()) + 1, 0))
        except ValueError:
            pass
    return 60.0


class GitHubAPIError(Exception):
    """Raised when a GitHub API call fails."""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        super().__init__(f"GitHub API error {status_code}: {message}")


class GitHubRateLimitError(GitHubAPIError):
    """GitHub is throttling us; ``reset_at`` is when it says to come back.

    ``reset_at`` is epoch seconds (``None`` when GitHub gave no deadline).
    Raised straight away when the deadline is beyond the client's own wait
    budget (``_RATE_LIMIT_MAX_WAIT``) -- parking a request for up to an hour
    helps nobody, and callers that *can* wait that long (the backfills) use
    the deadline to sleep exactly once instead of guessing.
    """

    def __init__(self, status_code: int, message: str, *, reset_at: float | None) -> None:
        self.reset_at = reset_at
        super().__init__(status_code, message)

    def seconds_until_reset(self, now: float | None = None) -> float | None:
        if self.reset_at is None:
            return None
        return max(self.reset_at - (time.time() if now is None else now), 0.0)


_BLAME_QUERY = """
query($owner: String!, $name: String!, $ref: String!, $path: String!) {
  repository(owner: $owner, name: $name) {
    object(expression: $ref) {
      ... on Commit {
        blame(path: $path) { ranges { startingLine endingLine commit { oid } } }
      }
    }
  }
}
"""


class GitHubClient:
    """Async client for interacting with the GitHub REST API.

    Authenticates either with an explicit token (PAT, installation token, or
    OAuth user token passed in by the caller) or by lazily resolving an
    installation token from a GitHub App installation_id on first request.
    """

    def __init__(
        self,
        *,
        token: str | None = None,
        installation_id: int | None = None,
        base_url: str = _DEFAULT_BASE_URL,
        timeout: float = _DEFAULT_TIMEOUT,
    ) -> None:
        if token is not None and installation_id is not None:
            raise ValueError("Pass either token= or installation_id=, not both")
        if token is None and installation_id is None:
            raise ValueError("GitHubClient requires token= or installation_id=")

        self._token: str | None = token
        self._installation_id: int | None = installation_id
        self._base_url = base_url.rstrip("/")

        # Build the underlying client without an Authorization header when in
        # installation_id mode — _request injects the resolved token per call.
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"

        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers=headers,
            timeout=timeout,
        )

    @classmethod
    def from_installation(
        cls,
        installation_id: int,
        *,
        base_url: str = _DEFAULT_BASE_URL,
        timeout: float = _DEFAULT_TIMEOUT,
    ) -> GitHubClient:
        """Build a client that resolves its token from a GitHub App installation."""
        return cls(installation_id=installation_id, base_url=base_url, timeout=timeout)

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    async def __aenter__(self) -> GitHubClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def _resolve_token(self) -> str:
        """Return the auth token. Always re-resolves in installation mode.

        Memoizing the installation token on the instance would outlive the
        GitHub-issued 60-minute lifetime for any long-running flow that holds
        the same client across calls (e.g. ``review_response`` posting before
        and after a multi-minute agent run). ``get_installation_token`` is
        already Redis-cached for ~45 min, so per-call resolution is cheap and
        always returns a token with at least 15 min of remaining validity.
        """
        if self._installation_id is not None:
            # Imported locally to avoid a circular import.
            from neura.github.app_auth import get_installation_token

            return await get_installation_token(self._installation_id)
        assert self._token is not None  # guaranteed by __init__
        return self._token

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """Make an HTTP request with retry logic for rate limits."""
        token = await self._resolve_token()
        headers = kwargs.pop("headers", None) or {}
        headers = {**headers, "Authorization": f"Bearer {token}"}

        last_exc: Exception | None = None
        rate_limit_status = 403
        rate_limit_reset_at: float | None = None
        for attempt in range(_MAX_RETRIES):
            try:
                response = await self._client.request(method, url, headers=headers, **kwargs)
                if _is_rate_limited_response(response):
                    wait = _rate_limit_wait_seconds(response)
                    rate_limit_status = response.status_code
                    rate_limit_reset_at = _rate_limit_reset_at(response)
                    if wait > _RATE_LIMIT_MAX_WAIT:
                        # Beyond our wait budget: hand the deadline to the
                        # caller now rather than sleeping 120s into a
                        # still-closed window and failing anyway.
                        logger.warning(
                            "github_rate_limited_until_reset",
                            wait_seconds=wait,
                            status_code=response.status_code,
                        )
                        raise GitHubRateLimitError(
                            response.status_code,
                            f"API rate limit exceeded (resets in {wait:.0f}s)",
                            reset_at=rate_limit_reset_at,
                        )
                    logger.warning(
                        "github_rate_limited",
                        attempt=attempt + 1,
                        wait_seconds=wait,
                        status_code=response.status_code,
                    )
                    await asyncio.sleep(wait)
                    continue
                if response.status_code >= 400:
                    raise GitHubAPIError(response.status_code, response.text)
                return response
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                raise GitHubAPIError(exc.response.status_code, str(exc)) from exc
            except GitHubAPIError:
                raise
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < _MAX_RETRIES - 1:
                    logger.warning(
                        "github_request_retry",
                        attempt=attempt + 1,
                        error=str(exc),
                    )
                    await asyncio.sleep(_RETRY_BACKOFF * (attempt + 1))
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        # Every attempt was a rate-limit response. Raise something callers can
        # classify (``neura.github.sync.is_rate_limit_error`` matches the
        # wording) instead of the bare ``raise None`` TypeError this used to be.
        raise GitHubRateLimitError(
            rate_limit_status,
            "API rate limit exceeded (retries exhausted)",
            reset_at=rate_limit_reset_at,
        )

    async def post_review_comment(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        body: str,
        commit_id: str,
        path: str,
        line: int,
        *,
        side: str | None = None,
        start_line: int | None = None,
        start_side: str | None = None,
    ) -> dict[str, Any]:
        """Post an inline review comment on a pull request.

        ``side``, ``start_line``, and ``start_side`` are forwarded only when
        non-``None`` so existing callers (single-line right-side comments) keep
        their previous payload shape exactly. Multi-line comments require
        ``start_line`` and ``start_side`` to both be set; GitHub also expects
        ``side`` to be present alongside them, but callers can pass it
        independently for single-line comments that need to anchor to the
        left/deleted side.
        """
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}/comments"
        payload: dict[str, Any] = {
            "body": body,
            "commit_id": commit_id,
            "path": path,
            "line": line,
        }
        if side is not None:
            payload["side"] = side
        if start_line is not None:
            payload["start_line"] = start_line
        if start_side is not None:
            payload["start_side"] = start_side
        response = await self._request("POST", url, json=payload)
        return response.json()

    async def post_issue_comment(
        self,
        owner: str,
        repo: str,
        issue_number: int,
        body: str,
    ) -> dict[str, Any]:
        """Post a general comment on a PR or issue."""
        url = f"/repos/{owner}/{repo}/issues/{issue_number}/comments"
        payload = {"body": body}
        response = await self._request("POST", url, json=payload)
        return response.json()

    async def update_issue_comment(
        self,
        owner: str,
        repo: str,
        comment_id: int,
        body: str,
    ) -> dict[str, Any]:
        """PATCH an existing issue/PR comment (sticky evidence comment)."""
        url = f"/repos/{owner}/{repo}/issues/comments/{comment_id}"
        response = await self._request("PATCH", url, json={"body": body})
        return response.json()

    async def get_pr_diff(
        self,
        owner: str,
        repo: str,
        pr_number: int,
    ) -> str:
        """Get the diff for a pull request."""
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}"
        response = await self._request(
            "GET",
            url,
            headers={"Accept": "application/vnd.github.diff"},
        )
        return response.text

    async def get_pr_files(
        self,
        owner: str,
        repo: str,
        pr_number: int,
    ) -> list[dict[str, Any]]:
        """Get the list of changed files in a pull request."""
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}/files"
        response = await self._request("GET", url)
        return response.json()

    async def list_user_repos(
        self,
        *,
        per_page: int = 100,
        page: int = 1,
        sort: str = "updated",
    ) -> list[dict[str, Any]]:
        """List repositories accessible to the authenticated user."""
        response = await self._request(
            "GET",
            "/user/repos",
            params={"per_page": per_page, "page": page, "sort": sort},
        )
        return response.json()

    async def get_repo_contents(
        self,
        owner: str,
        repo: str,
        path: str = "",
        ref: str = "",
    ) -> dict[str, Any] | list[dict[str, Any]]:
        """Get file or directory contents from a repository."""
        url = f"/repos/{owner}/{repo}/contents"
        if path:
            url = f"/repos/{owner}/{repo}/contents/{path}"
        params = {"ref": ref} if ref else {}
        response = await self._request("GET", url, params=params)
        return response.json()

    async def get_file_content(
        self,
        owner: str,
        repo: str,
        path: str,
        ref: str,
    ) -> str:
        """Get file content at a specific ref (branch, tag, or commit SHA)."""
        url = f"/repos/{owner}/{repo}/contents/{path}"
        response = await self._request("GET", url, params={"ref": ref})
        data = response.json()
        content = data.get("content", "")
        return base64.b64decode(content).decode("utf-8")

    # -----------------------------------------------------------------
    # Pull-request lifecycle (NEURA-287)
    # -----------------------------------------------------------------

    async def create_pull_request(
        self,
        owner: str,
        repo: str,
        title: str,
        body: str,
        head: str,
        base: str,
    ) -> dict[str, Any]:
        """Create a new pull request.

        POST /repos/{owner}/{repo}/pulls
        """
        url = f"/repos/{owner}/{repo}/pulls"
        payload = {
            "title": title,
            "body": body,
            "head": head,
            "base": base,
        }
        logger.info(
            "github.create_pull_request",
            owner=owner,
            repo=repo,
            head=head,
            base=base,
        )
        response = await self._request("POST", url, json=payload)
        return response.json()

    async def merge_pull_request(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        merge_method: str = "squash",
    ) -> dict[str, Any]:
        """Merge an existing pull request.

        PUT /repos/{owner}/{repo}/pulls/{pr_number}/merge
        """
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}/merge"
        payload = {"merge_method": merge_method}
        logger.info(
            "github.merge_pull_request",
            owner=owner,
            repo=repo,
            pr_number=pr_number,
            merge_method=merge_method,
        )
        response = await self._request("PUT", url, json=payload)
        return response.json()

    async def get_pr_status(
        self,
        owner: str,
        repo: str,
        pr_number: int,
    ) -> dict[str, Any]:
        """Get the current status of a pull request.

        GET /repos/{owner}/{repo}/pulls/{pr_number}
        """
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}"
        response = await self._request("GET", url)
        return response.json()

    async def get_pr_reviews(
        self,
        owner: str,
        repo: str,
        pr_number: int,
    ) -> list[dict[str, Any]]:
        """Get all reviews on a pull request.

        GET /repos/{owner}/{repo}/pulls/{pr_number}/reviews
        """
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews"
        response = await self._request("GET", url)
        return response.json()

    async def get_combined_status(
        self,
        owner: str,
        repo: str,
        ref: str,
    ) -> dict[str, Any]:
        """Get the combined commit status for a ref.

        GET /repos/{owner}/{repo}/commits/{ref}/status
        """
        url = f"/repos/{owner}/{repo}/commits/{ref}/status"
        response = await self._request("GET", url)
        return response.json()

    async def reply_to_review_comment(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        comment_id: int,
        body: str,
    ) -> dict[str, Any]:
        """Reply to a specific review comment on a pull request.

        POST /repos/{owner}/{repo}/pulls/{pr_number}/comments/{comment_id}/replies
        """
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}/comments/{comment_id}/replies"
        payload = {"body": body}
        response = await self._request("POST", url, json=payload)
        return response.json()

    # -----------------------------------------------------------------
    # PR Companion / review-page reads (NEURA-500 phase 1)
    # -----------------------------------------------------------------

    async def _paginate(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        page_cap: int = _DEFAULT_PAGE_CAP,
        per_page: int = _DEFAULT_PER_PAGE,
    ) -> PaginatedResult:
        """Walk ``rel="next"`` Link headers up to ``page_cap`` pages.

        Returns the accumulated items plus ``has_more=True`` when the cap is
        reached and the server still advertises another page. The first request
        targets ``url`` with ``params`` (auto-injecting ``per_page``); subsequent
        requests follow the absolute ``next`` URL verbatim so server-emitted
        cursors stay intact.
        """
        merged_params = {"per_page": per_page, **(params or {})}
        items: list[dict[str, Any]] = []
        # First page: relative URL + params.
        response = await self._request("GET", url, params=merged_params)
        page_items = response.json()
        if isinstance(page_items, list):
            items.extend(page_items)
        next_url = _next_page_url(response.headers.get("link"))
        pages_fetched = 1
        while next_url and pages_fetched < page_cap:
            # Follow next URLs verbatim; httpx accepts absolute URLs and
            # ignores the AsyncClient ``base_url`` for them.
            response = await self._request("GET", next_url)
            page_items = response.json()
            if isinstance(page_items, list):
                items.extend(page_items)
            next_url = _next_page_url(response.headers.get("link"))
            pages_fetched += 1
        has_more = bool(next_url) and pages_fetched >= page_cap
        return PaginatedResult(items=items, has_more=has_more)

    async def get_pr_diff_with_shas(
        self,
        owner: str,
        repo: str,
        pr_number: int,
    ) -> PRDiff:
        """Get a PR's unified diff plus the head + base commit SHAs.

        Makes two requests: a JSON GET to surface ``head.sha``/``base.sha``,
        then a follow-up GET with the ``application/vnd.github.diff`` Accept
        header to retrieve the unified diff. Returning both in one call lets
        the UI pin the diff to its commit pair without a second round-trip.
        """
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}"
        meta_response = await self._request("GET", url)
        meta = meta_response.json()
        head_sha = (meta.get("head") or {}).get("sha", "")
        base_sha = (meta.get("base") or {}).get("sha", "")
        diff_response = await self._request(
            "GET",
            url,
            headers={"Accept": "application/vnd.github.diff"},
        )
        return PRDiff(diff=diff_response.text, head_sha=head_sha, base_sha=base_sha)

    async def list_pr_files_paginated(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        per_page: int = _DEFAULT_PER_PAGE,
        page_cap: int = _DEFAULT_PAGE_CAP,
    ) -> PaginatedResult:
        """List PR-changed files with bounded auto-pagination."""
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}/files"
        return await self._paginate(url, per_page=per_page, page_cap=page_cap)

    async def list_pr_commits(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        per_page: int = _DEFAULT_PER_PAGE,
        page_cap: int = _PR_COMMITS_PAGE_CAP,
    ) -> PaginatedResult:
        """List a PR's commits, oldest first.

        GET /repos/{owner}/{repo}/pulls/{pr_number}/commits

        GitHub returns **at most 250 commits** for this endpoint regardless of
        pagination, so three pages of 100 always reach the ceiling. A caller
        that needs to know whether the list is complete must compare the item
        count to the PR detail's ``commits`` total — ``has_more`` alone cannot
        see the server-side cap.
        """
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}/commits"
        return await self._paginate(url, per_page=per_page, page_cap=page_cap)

    async def get_pr_review_comments(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        per_page: int = _DEFAULT_PER_PAGE,
        page_cap: int = _DEFAULT_PAGE_CAP,
    ) -> PaginatedResult:
        """List inline review comments (file/line-anchored) on a PR.

        GET /repos/{owner}/{repo}/pulls/{pr_number}/comments
        """
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}/comments"
        return await self._paginate(url, per_page=per_page, page_cap=page_cap)

    async def get_pr_issue_comments(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        per_page: int = _DEFAULT_PER_PAGE,
        page_cap: int = _DEFAULT_PAGE_CAP,
    ) -> PaginatedResult:
        """List PR-level (conversation) comments via the Issues API.

        GET /repos/{owner}/{repo}/issues/{pr_number}/comments
        """
        url = f"/repos/{owner}/{repo}/issues/{pr_number}/comments"
        return await self._paginate(url, per_page=per_page, page_cap=page_cap)

    async def list_pr_reviews_paginated(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        per_page: int = _DEFAULT_PER_PAGE,
        page_cap: int = _DEFAULT_PAGE_CAP,
    ) -> PaginatedResult:
        """List PR reviews with bounded auto-pagination.

        Returns the canonical paginated wrapper; the existing
        ``get_pr_reviews`` method stays single-page for backward compatibility
        with flows that only need a small handful.
        """
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews"
        return await self._paginate(url, per_page=per_page, page_cap=page_cap)

    # -----------------------------------------------------------------
    # Repo-wide PR listing (SAI: github-repo-view backfill)
    # -----------------------------------------------------------------

    async def list_all_prs(
        self,
        owner: str,
        repo: str,
        state: str = "all",
        per_page: int = _DEFAULT_PER_PAGE,
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """Yield pages of PRs for a repo, walking ``Link: rel="next"`` headers.

        GitHub's state filter accepts ``open|closed|all`` (no ``merged`` —
        ``merged_at`` distinguishes a merged PR from a closed-without-merge
        one). Pages are yielded one at a time so the caller can stream
        upserts into a database without buffering the full history in
        memory; this matters for repos with thousands of PRs.

        Unlike the bounded :meth:`_paginate`, this generator walks every
        page until GitHub stops emitting a ``next`` link — the backfill
        is expected to be exhaustive.
        """
        if state not in ("open", "closed", "all"):
            raise ValueError(
                f"state must be one of open|closed|all, got {state!r}",
            )
        params: dict[str, Any] = {
            "state": state,
            "per_page": per_page,
            "sort": "updated",
            "direction": "desc",
        }
        url: str | None = f"/repos/{owner}/{repo}/pulls"
        first = True
        while url:
            if first:
                response = await self._request("GET", url, params=params)
                first = False
            else:
                response = await self._request("GET", url)
            page = response.json()
            if isinstance(page, list):
                yield page
            url = _next_page_url(response.headers.get("link"))

    # -----------------------------------------------------------------
    # Issues (plain issues — not PRs; Linear replacement Phase A)
    # -----------------------------------------------------------------

    async def list_all_issues(
        self,
        owner: str,
        repo: str,
        state: str = "all",
        per_page: int = _DEFAULT_PER_PAGE,
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """Yield pages of Issues API items for a repo (includes PRs).

        Callers **must** filter out pull requests (items with a
        ``pull_request`` key) before caching as plain issues. GitHub's
        Issues list endpoint returns both issues and PRs; there is no
        server-side exclude filter.

        State filter: ``open|closed|all``. Exhaustive pagination like
        :meth:`list_all_prs`.
        """
        if state not in ("open", "closed", "all"):
            raise ValueError(
                f"state must be one of open|closed|all, got {state!r}",
            )
        params: dict[str, Any] = {
            "state": state,
            "per_page": per_page,
            "sort": "updated",
            "direction": "desc",
        }
        url: str | None = f"/repos/{owner}/{repo}/issues"
        first = True
        while url:
            if first:
                response = await self._request("GET", url, params=params)
                first = False
            else:
                response = await self._request("GET", url)
            page = response.json()
            if isinstance(page, list):
                yield page
            url = _next_page_url(response.headers.get("link"))

    async def get_issue(
        self,
        owner: str,
        repo: str,
        issue_number: int,
    ) -> dict[str, Any]:
        """GET /repos/{owner}/{repo}/issues/{issue_number}."""
        url = f"/repos/{owner}/{repo}/issues/{issue_number}"
        response = await self._request("GET", url)
        return response.json()

    async def get_issue_comments(
        self,
        owner: str,
        repo: str,
        issue_number: int,
        *,
        per_page: int = _DEFAULT_PER_PAGE,
        page_cap: int = _DEFAULT_PAGE_CAP,
    ) -> PaginatedResult:
        """List conversation comments on an issue (or PR number).

        GET /repos/{owner}/{repo}/issues/{issue_number}/comments
        """
        url = f"/repos/{owner}/{repo}/issues/{issue_number}/comments"
        return await self._paginate(url, per_page=per_page, page_cap=page_cap)

    async def list_pr_reviews(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        per_page: int = _DEFAULT_PER_PAGE,
    ) -> list[dict[str, Any]]:
        """Return *all* reviews for a PR by walking the Link header.

        Distinct from :meth:`get_pr_reviews` (single-page, kept for
        backward compatibility) and from
        :meth:`list_pr_reviews_paginated` (bounded by ``page_cap``). The
        backfill path needs every review for accurate counts, so this
        variant has no page cap.
        """
        url: str | None = f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews"
        items: list[dict[str, Any]] = []
        params: dict[str, Any] | None = {"per_page": per_page}
        while url:
            response = await self._request("GET", url, params=params)
            page = response.json()
            if isinstance(page, list):
                items.extend(page)
            url = _next_page_url(response.headers.get("link"))
            params = None  # subsequent ``next`` URLs already carry their cursor
        return items

    # -----------------------------------------------------------------
    # PR Companion / review-page reads (NEURA-500 phase 2): GraphQL overlay
    # -----------------------------------------------------------------

    async def _graphql(
        self,
        query: str,
        variables: dict[str, Any],
    ) -> dict[str, Any]:
        """POST a GraphQL query and return the ``data`` envelope.

        Normalizes GraphQL rate-limit responses (HTTP 200 with
        ``errors[0].type == "RATE_LIMITED"``) into the same
        :class:`GitHubAPIError(403, ...)` shape the REST path produces so
        callers don't need a second error-handling branch. Other GraphQL
        errors raise :class:`GitHubAPIError(502, ...)` to flag a malformed
        server response distinct from a rate-limit.
        """
        token = await self._resolve_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
        }
        response = await self._client.post(
            "https://api.github.com/graphql",
            json={"query": query, "variables": variables},
            headers=headers,
        )
        if response.status_code >= 400:
            raise GitHubAPIError(response.status_code, response.text)
        payload = response.json()
        errors = payload.get("errors") if isinstance(payload, dict) else None
        if isinstance(errors, list) and errors:
            first = errors[0] if isinstance(errors[0], dict) else {}
            error_type = first.get("type")
            if error_type == "RATE_LIMITED":
                logger.warning("github_graphql_rate_limited", message=first.get("message"))
                raise GitHubRateLimitError(
                    403,
                    f"GraphQL rate limit: {first.get('message')}",
                    reset_at=_rate_limit_reset_at(response),
                )
            raise GitHubAPIError(502, f"GraphQL error: {errors}")
        data = payload.get("data") if isinstance(payload, dict) else None
        return data if isinstance(data, dict) else {}

    async def get_blame_ranges(
        self, owner: str, repo: str, ref: str, path: str
    ) -> list[tuple[int, int, str]]:
        """``(starting_line, ending_line, commit_sha)`` blame ranges of ``path`` at ``ref``.

        GraphQL ``Commit.blame`` (REST has no blame endpoint). Empty when the ref or path
        does not resolve (e.g. a deleted file or a force-pushed-away commit).
        """
        data = await self._graphql(
            _BLAME_QUERY, {"owner": owner, "name": repo, "ref": ref, "path": path}
        )
        obj = ((data.get("repository") or {}).get("object")) or {}
        ranges = ((obj.get("blame") or {}).get("ranges")) or []
        out: list[tuple[int, int, str]] = []
        for r in ranges:
            oid = ((r or {}).get("commit") or {}).get("oid")
            start, end = (r or {}).get("startingLine"), (r or {}).get("endingLine")
            if isinstance(oid, str) and isinstance(start, int) and isinstance(end, int):
                out.append((start, end, oid.lower()))
        return out

    async def get_review_threads(
        self,
        owner: str,
        repo: str,
        number: int,
        *,
        first: int = 100,
        page_cap: int = _DEFAULT_PAGE_CAP,
        comments_per_thread: int = 50,
    ) -> ReviewThreadsResult:
        """Fetch ``reviewThreads`` + PR-level ``comments`` minimized state via GraphQL.

        Returns thread-level ``isResolved`` / ``isOutdated`` / ``isCollapsed``
        / ``resolvedBy`` along with each thread's comment-level
        ``isMinimized`` / ``minimizedReason``. Also returns the PR's
        conversation-level (issue) comments' minimized state in the same
        round-trip so the caller can merge both sides of the comments
        endpoint without a second request.

        Pagination is capped at ``page_cap`` pages of ``first`` threads. When
        the cap is hit and GitHub reports more threads, ``has_more=True`` is
        surfaced so the UI can degrade gracefully (same convention as
        :meth:`list_pr_files_paginated`). The issue-comment slice is fetched
        once on the first page only (PRs almost never need a second page of
        conversation comments and the GraphQL field doesn't share the same
        cursor as ``reviewThreads``).

        The nested ``comments(first: 50)`` connection is **not** paginated,
        so it carries its own ``pageInfo.hasNextPage`` on each thread node —
        callers that persist per-comment state (``_sync_review_threads``)
        read it to tell "this thread has no more replies" apart from "we
        stopped asking at 50".

        **Cost.** GitHub scores a GraphQL call on the nodes *requested*, not
        returned: ``ceil((first + first×comments_per_thread + 100) / 100)`` ≈
        **52 points** at the defaults, out of 5,000 points/hour. The sync path
        passes ``comments_per_thread=1`` (only the thread root, **3 points**)
        and propagates thread state to replies via REST ``in_reply_to_id``. That is the binding
        budget for any per-PR loop over this method — roughly 95 PRs/hour —
        not the separate 5,000 REST requests/hour.
        """
        query = """
        query(
          $owner: String!, $name: String!, $number: Int!, $first: Int!,
          $after: String, $commentsFirst: Int!
        ) {
          repository(owner: $owner, name: $name) {
            pullRequest(number: $number) {
              comments(first: 100) {
                nodes {
                  databaseId
                  isMinimized
                  minimizedReason
                }
              }
              reviewThreads(first: $first, after: $after) {
                pageInfo { endCursor hasNextPage }
                nodes {
                  id
                  isResolved
                  isCollapsed
                  isOutdated
                  path
                  line
                  startLine
                  diffSide
                  resolvedBy { login }
                  comments(first: $commentsFirst) {
                    pageInfo { hasNextPage }
                    nodes {
                      databaseId
                      isMinimized
                      minimizedReason
                      replyTo { databaseId }
                    }
                  }
                }
              }
            }
          }
        }
        """
        variables: dict[str, Any] = {
            "owner": owner,
            "name": repo,
            "number": number,
            "first": first,
            "after": None,
            "commentsFirst": comments_per_thread,
        }
        threads: list[dict[str, Any]] = []
        issue_comments: list[dict[str, Any]] = []
        pages_fetched = 0
        has_next = True
        cursor: str | None = None
        while has_next and pages_fetched < page_cap:
            variables["after"] = cursor
            data = await self._graphql(query, variables)
            pr_node = (data.get("repository") or {}).get("pullRequest") or {}
            if pages_fetched == 0:
                # Issue (PR-level) comments share the same query but a single
                # page is enough for this UI; we only collect them once.
                comments_node = pr_node.get("comments") or {}
                nodes = comments_node.get("nodes") if isinstance(comments_node, dict) else None
                if isinstance(nodes, list):
                    issue_comments.extend(n for n in nodes if isinstance(n, dict))
            review_threads_node = pr_node.get("reviewThreads") or {}
            thread_nodes = review_threads_node.get("nodes")
            if isinstance(thread_nodes, list):
                threads.extend(n for n in thread_nodes if isinstance(n, dict))
            page_info = review_threads_node.get("pageInfo") or {}
            has_next = bool(page_info.get("hasNextPage"))
            cursor = page_info.get("endCursor")
            pages_fetched += 1
        has_more = has_next and pages_fetched >= page_cap
        return ReviewThreadsResult(
            threads=threads,
            issue_comments=issue_comments,
            has_more=has_more,
        )

    async def list_open_prs_index(
        self,
        owner: str,
        repo: str,
        *,
        per_page: int = _DEFAULT_PER_PAGE,
        page_cap: int = _DEFAULT_PAGE_CAP,
    ) -> OpenPRsIndex:
        """Return all open PRs in a repo indexed by ``head.ref`` and ``base.ref``.

        GET /repos/{owner}/{repo}/pulls?state=open

        Auto-paginates via Link headers up to ``page_cap`` × ``per_page``
        records (default 500). Used by Graphite-style stack resolution where
        each PR's ``base.ref`` points at another open PR's ``head.ref`` — the
        two-way index makes parent + child lookups O(1) per step instead of
        re-scanning the full list.

        ``by_base_ref`` is a list-valued dict because multiple PRs can share
        a base ref (branching tip in a non-linear stack); ``by_head_ref`` is
        single-valued (GitHub enforces one open PR per head/base pair).
        """
        url = f"/repos/{owner}/{repo}/pulls"
        result = await self._paginate(
            url,
            params={"state": "open"},
            per_page=per_page,
            page_cap=page_cap,
        )
        by_head_ref: dict[str, dict[str, Any]] = {}
        by_base_ref: dict[str, list[dict[str, Any]]] = {}
        for pr in result.items:
            head = pr.get("head") or {}
            base = pr.get("base") or {}
            head_ref = head.get("ref")
            base_ref = base.get("ref")
            if isinstance(head_ref, str) and head_ref:
                by_head_ref[head_ref] = pr
            if isinstance(base_ref, str) and base_ref:
                by_base_ref.setdefault(base_ref, []).append(pr)
        return OpenPRsIndex(
            by_head_ref=by_head_ref,
            by_base_ref=by_base_ref,
            has_more=result.has_more,
        )

    async def get_check_runs(
        self,
        owner: str,
        repo: str,
        sha: str,
    ) -> list[dict[str, Any]]:
        """List check-runs for a commit SHA, flattened from GitHub's envelope.

        GET /repos/{owner}/{repo}/commits/{sha}/check-runs returns
        ``{"total_count": N, "check_runs": [...]}``. We return just the list.
        """
        url = f"/repos/{owner}/{repo}/commits/{sha}/check-runs"
        response = await self._request("GET", url, params={"per_page": _DEFAULT_PER_PAGE})
        payload = response.json()
        runs = payload.get("check_runs") if isinstance(payload, dict) else None
        return runs if isinstance(runs, list) else []
