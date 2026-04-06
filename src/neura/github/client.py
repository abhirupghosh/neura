"""GitHub API client for posting review responses."""

from __future__ import annotations

import asyncio
import base64
from typing import Any

import httpx
import structlog

from neura.config import get_settings

logger = structlog.get_logger(__name__)

_DEFAULT_BASE_URL = "https://api.github.com"
_DEFAULT_TIMEOUT = 30.0
_MAX_RETRIES = 3
_RETRY_BACKOFF = 1.0


class GitHubAPIError(Exception):
    """Raised when a GitHub API call fails."""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        super().__init__(f"GitHub API error {status_code}: {message}")


class GitHubClient:
    """Async client for interacting with the GitHub REST API."""

    def __init__(
        self,
        token: str | None = None,
        base_url: str = _DEFAULT_BASE_URL,
        timeout: float = _DEFAULT_TIMEOUT,
    ) -> None:
        self._token = token or get_settings().GITHUB_TOKEN
        self._base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=timeout,
        )

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    async def __aenter__(self) -> GitHubClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """Make an HTTP request with retry logic for rate limits."""
        last_exc: Exception | None = None
        for attempt in range(_MAX_RETRIES):
            try:
                response = await self._client.request(method, url, **kwargs)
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
        response = await self._client.get(
            url,
            headers={
                **self._client.headers,
                "Accept": "application/vnd.github.diff",
            },
        )
        if response.status_code >= 400:
            raise GitHubAPIError(response.status_code, response.text)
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
