"""GitHub API client for posting review responses."""

from __future__ import annotations

import asyncio
import base64
import re
from dataclasses import dataclass
from typing import Any

import httpx
import structlog

logger = structlog.get_logger(__name__)

_DEFAULT_BASE_URL = "https://api.github.com"
_DEFAULT_TIMEOUT = 30.0
_MAX_RETRIES = 3
_RETRY_BACKOFF = 1.0

# Auto-pagination cap. 5 pages × 100 items = 500 items max per resource. Beyond
# this we set ``has_more=True`` so callers can degrade gracefully instead of
# blocking on an unbounded fetch loop.
_DEFAULT_PAGE_CAP = 5
_DEFAULT_PER_PAGE = 100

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


def _next_page_url(link_header: str | None) -> str | None:
    """Extract the ``rel="next"`` URL from a GitHub ``Link`` header.

    GitHub uses RFC 5988 link headers for pagination; we only consume ``next``
    since we walk pages forward until the cap.
    """
    if not link_header:
        return None
    match = _LINK_NEXT_RE.search(link_header)
    return match.group(1) if match else None


class GitHubAPIError(Exception):
    """Raised when a GitHub API call fails."""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        super().__init__(f"GitHub API error {status_code}: {message}")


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
        for attempt in range(_MAX_RETRIES):
            try:
                response = await self._client.request(method, url, headers=headers, **kwargs)
                if response.status_code == 403 and "rate limit" in response.text.lower():
                    retry_after = int(response.headers.get("Retry-After", "60"))
                    wait = min(retry_after, 120)
                    logger.warning(
                        "github_rate_limited",
                        attempt=attempt + 1,
                        wait_seconds=wait,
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
        raise last_exc  # type: ignore[misc]

    async def post_review_comment(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        body: str,
        commit_id: str,
        path: str,
        line: int,
    ) -> dict[str, Any]:
        """Post an inline review comment on a pull request."""
        url = f"/repos/{owner}/{repo}/pulls/{pr_number}/comments"
        payload = {
            "body": body,
            "commit_id": commit_id,
            "path": path,
            "line": line,
        }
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
