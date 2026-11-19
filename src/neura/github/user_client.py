"""PR write actions on GitHub, authenticated as a user (GitHub App user access token).

Distinct from :class:`neura.github.client.GitHubClient` (installation token, acts as
the App): everything here is attributed to the user on GitHub, so an approval is
that user's real review. GitHub enforces the user's own repository permission and
the App's installation permissions on every call.

Errors become :class:`GitHubUserAPIError` with a stable ``code`` and GitHub's short
``message`` field only. Request headers (the token) and raw response bodies never
reach an exception, a log line, or an API response.
"""

from __future__ import annotations

from typing import Any

import httpx
import structlog

logger = structlog.get_logger(__name__)

GITHUB_API_BASE = "https://api.github.com"
_HTTP_TIMEOUT = 30.0
_MAX_MESSAGE = 300

_THREAD_QUERY = """
query($id: ID!) {
  node(id: $id) {
    ... on PullRequestReviewThread {
      id
      isResolved
      pullRequest { number repository { nameWithOwner } }
    }
  }
}
"""

_REPLY_MUTATION = """
mutation($threadId: ID!, $body: String!) {
  addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $threadId, body: $body}) {
    comment { id databaseId url }
  }
}
"""

_RESOLVE_MUTATION = """
mutation($threadId: ID!) {
  resolveReviewThread(input: {threadId: $threadId}) { thread { id isResolved } }
}
"""

_UNRESOLVE_MUTATION = """
mutation($threadId: ID!) {
  unresolveReviewThread(input: {threadId: $threadId}) { thread { id isResolved } }
}
"""

_TO_DRAFT_MUTATION = """
mutation($id: ID!) {
  convertPullRequestToDraft(input: {pullRequestId: $id}) { pullRequest { id isDraft } }
}
"""

_READY_MUTATION = """
mutation($id: ID!) {
  markPullRequestReadyForReview(input: {pullRequestId: $id}) { pullRequest { id isDraft } }
}
"""


class GitHubUserAPIError(Exception):
    """A GitHub call made as the user failed. ``str(exc)`` is safe to show."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        self.status_code = status_code
        self.code = code
        super().__init__(message)


def _short(text: Any) -> str:
    value = str(text or "").strip()
    return value[:_MAX_MESSAGE]


def _rest_error(response: httpx.Response) -> GitHubUserAPIError:
    status = response.status_code
    try:
        body = response.json()
    except ValueError:
        body = {}
    message = _short(body.get("message") if isinstance(body, dict) else "") or f"HTTP {status}"
    if status == 401:
        return GitHubUserAPIError(401, "github_unauthorized", "GitHub rejected the user token")
    if status in (403, 429) and (
        response.headers.get("x-ratelimit-remaining") == "0" or "rate limit" in message.lower()
    ):
        return GitHubUserAPIError(429, "github_rate_limited", message)
    if status == 403:
        return GitHubUserAPIError(403, "github_forbidden", message)
    if status == 404:
        return GitHubUserAPIError(404, "github_not_found", message)
    if status == 405:
        return GitHubUserAPIError(405, "not_mergeable", message)
    if status == 409:
        return GitHubUserAPIError(409, "github_conflict", message)
    if status == 422:
        return GitHubUserAPIError(422, "github_validation", message)
    if status >= 500:
        return GitHubUserAPIError(502, "github_unavailable", f"GitHub returned {status}")
    return GitHubUserAPIError(status, "github_error", message)


_GRAPHQL_TYPE_STATUS = {
    "FORBIDDEN": (403, "github_forbidden"),
    "NOT_FOUND": (404, "github_not_found"),
    "RATE_LIMITED": (429, "github_rate_limited"),
}


class GitHubUserClient:
    """Async GitHub REST + GraphQL client bound to one user access token."""

    def __init__(self, token: str, *, http: httpx.AsyncClient | None = None) -> None:
        self._token = token
        self._http = http
        self._owns_http = http is None

    def __repr__(self) -> str:
        return "GitHubUserClient(<token redacted>)"

    async def __aenter__(self) -> GitHubUserClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=_HTTP_TIMEOUT)
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._owns_http and self._http is not None:
            await self._http.aclose()
            self._http = None

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    async def _send(self, method: str, path: str, *, json: Any = None) -> httpx.Response:
        if self._http is None:
            raise RuntimeError("GitHubUserClient used outside 'async with'")
        try:
            return await self._http.request(
                method, f"{GITHUB_API_BASE}{path}", headers=self._headers(), json=json
            )
        except httpx.HTTPError:
            # httpx exceptions can carry the request; never let it reach a log.
            raise GitHubUserAPIError(502, "github_unreachable", "Could not reach GitHub") from None

    async def _rest(self, method: str, path: str, *, json: Any = None) -> Any:
        response = await self._send(method, path, json=json)
        if response.status_code >= 400:
            raise _rest_error(response)
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()

    async def _graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        response = await self._send(
            "POST", "/graphql", json={"query": query, "variables": variables}
        )
        if response.status_code >= 400:
            raise _rest_error(response)
        body = response.json() if response.content else {}
        errors = body.get("errors") if isinstance(body, dict) else None
        if errors:
            first = errors[0] if isinstance(errors[0], dict) else {}
            status, code = _GRAPHQL_TYPE_STATUS.get(
                str(first.get("type") or ""), (422, "github_validation")
            )
            raise GitHubUserAPIError(status, code, _short(first.get("message")) or "GraphQL error")
        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------ pulls

    async def get_pull(self, owner: str, repo: str, number: int) -> dict[str, Any]:
        return await self._rest("GET", f"/repos/{owner}/{repo}/pulls/{number}")

    async def merge_pull(
        self,
        owner: str,
        repo: str,
        number: int,
        *,
        merge_method: str,
        sha: str,
        commit_title: str | None = None,
        commit_message: str | None = None,
    ) -> dict[str, Any]:
        """``PUT .../merge`` pinned to ``sha``: GitHub answers 409 if the head moved."""
        payload: dict[str, Any] = {"merge_method": merge_method, "sha": sha}
        if commit_title:
            payload["commit_title"] = commit_title
        if commit_message:
            payload["commit_message"] = commit_message
        return await self._rest("PUT", f"/repos/{owner}/{repo}/pulls/{number}/merge", json=payload)

    async def create_review(
        self,
        owner: str,
        repo: str,
        number: int,
        *,
        event: str,
        body: str | None,
        commit_id: str | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"event": event}
        if body:
            payload["body"] = body
        if commit_id:
            payload["commit_id"] = commit_id
        return await self._rest(
            "POST", f"/repos/{owner}/{repo}/pulls/{number}/reviews", json=payload
        )

    async def create_issue_comment(
        self, owner: str, repo: str, number: int, body: str
    ) -> dict[str, Any]:
        return await self._rest(
            "POST", f"/repos/{owner}/{repo}/issues/{number}/comments", json={"body": body}
        )

    async def request_reviewers(
        self,
        owner: str,
        repo: str,
        number: int,
        *,
        reviewers: list[str],
        team_reviewers: list[str],
    ) -> dict[str, Any]:
        return await self._rest(
            "POST",
            f"/repos/{owner}/{repo}/pulls/{number}/requested_reviewers",
            json={"reviewers": reviewers, "team_reviewers": team_reviewers},
        )

    async def set_state(self, owner: str, repo: str, number: int, state: str) -> dict[str, Any]:
        return await self._rest(
            "PATCH", f"/repos/{owner}/{repo}/pulls/{number}", json={"state": state}
        )

    async def set_draft(self, pull_node_id: str, *, draft: bool) -> bool:
        """Convert to draft or mark ready for review. Returns the new ``isDraft``."""
        if draft:
            data = await self._graphql(_TO_DRAFT_MUTATION, {"id": pull_node_id})
            pr = (data.get("convertPullRequestToDraft") or {}).get("pullRequest") or {}
        else:
            data = await self._graphql(_READY_MUTATION, {"id": pull_node_id})
            pr = (data.get("markPullRequestReadyForReview") or {}).get("pullRequest") or {}
        return bool(pr.get("isDraft"))

    # ------------------------------------------------------------------ review threads

    async def get_review_thread(self, thread_id: str) -> dict[str, Any] | None:
        """The thread with its PR number and ``owner/repo``, or ``None`` if not a thread."""
        data = await self._graphql(_THREAD_QUERY, {"id": thread_id})
        node = data.get("node")
        if not isinstance(node, dict) or not node.get("id"):
            return None
        pr = node.get("pullRequest") or {}
        return {
            "id": str(node["id"]),
            "is_resolved": bool(node.get("isResolved")),
            "pr_number": pr.get("number"),
            "repo": str((pr.get("repository") or {}).get("nameWithOwner") or ""),
        }

    async def reply_to_thread(self, thread_id: str, body: str) -> dict[str, Any]:
        data = await self._graphql(_REPLY_MUTATION, {"threadId": thread_id, "body": body})
        comment = (data.get("addPullRequestReviewThreadReply") or {}).get("comment") or {}
        return {
            "node_id": comment.get("id"),
            "comment_id": comment.get("databaseId"),
            "html_url": comment.get("url"),
        }

    async def set_thread_resolved(self, thread_id: str, *, resolved: bool) -> bool:
        """Resolve or unresolve a review thread. Returns the new ``isResolved``."""
        if resolved:
            data = await self._graphql(_RESOLVE_MUTATION, {"threadId": thread_id})
            thread = (data.get("resolveReviewThread") or {}).get("thread") or {}
        else:
            data = await self._graphql(_UNRESOLVE_MUTATION, {"threadId": thread_id})
            thread = (data.get("unresolveReviewThread") or {}).get("thread") or {}
        return bool(thread.get("isResolved"))
