"""GitHub REST and GraphQL calls the live review poster makes (LIVE-CONTRACT 3.6).

A thin layer over :class:`neura.github.client.GitHubClient`: it reuses that client's
authentication, rate-limit handling and GraphQL error normalization, and adds only the review
write paths (a review with inline comments, the sticky summary, the advisory check run, thread
replies, thread resolve/unresolve) plus the reads the poster needs to stay idempotent (existing
comments and their markers, review thread ids).

Nothing here decides *whether* to post. :mod:`neura.reviews.poster` owns the posting flag, the
idempotency lookups and the database bookkeeping; this module only speaks HTTP.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

CHECK_RUN_NAME = "neura-review"
_PER_PAGE = 100
_MAX_PAGES = 50


class _Transport(Protocol):
    """The two private entry points of :class:`GitHubClient` this module relies on."""

    async def _request(self, method: str, url: str, **kwargs: Any) -> Any: ...

    async def _graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class ReviewThread:
    """One PR review thread as GraphQL reports it, keyed by its root comment."""

    thread_id: str
    is_resolved: bool
    is_outdated: bool
    root_comment_id: int | None
    root_comment_node_id: str | None
    root_body: str
    comments: tuple[dict[str, Any], ...]


_THREADS_QUERY = """
query($owner: String!, $repo: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          isResolved
          isOutdated
          comments(first: 100) {
            nodes { id databaseId body author { __typename login } }
          }
        }
      }
    }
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


def split_repo(repo: str) -> tuple[str, str]:
    """``owner/name`` into its two parts; refuses anything else."""
    owner, sep, name = repo.partition("/")
    if not sep or not owner or not name or "/" in name:
        raise ValueError(f"repo must be 'owner/name', got {repo!r}")
    return owner, name


class ReviewGitHubClient:
    """Review write and read calls for one installation (or token) over a ``GitHubClient``."""

    def __init__(self, transport: _Transport) -> None:
        self._t = transport

    # ------------------------------------------------------------------ helpers

    async def _json(self, method: str, url: str, **kwargs: Any) -> Any:
        response = await self._t._request(method, url, **kwargs)
        if getattr(response, "status_code", 200) == 204:
            return None
        return response.json()

    async def _paginate(self, url: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for page in range(1, _MAX_PAGES + 1):
            batch = await self._json("GET", url, params={"per_page": _PER_PAGE, "page": page})
            if not isinstance(batch, list):
                break
            items.extend(b for b in batch if isinstance(b, dict))
            if len(batch) < _PER_PAGE:
                break
        return items

    # ------------------------------------------------------------------ reviews

    async def create_review(
        self,
        repo: str,
        pr_number: int,
        *,
        commit_id: str,
        body: str,
        comments: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """One ``COMMENT`` review with every inline comment (never approve or request changes)."""
        owner, name = split_repo(repo)
        payload: dict[str, Any] = {"commit_id": commit_id, "event": "COMMENT", "comments": comments}
        if body:
            payload["body"] = body
        result = await self._json(
            "POST", f"/repos/{owner}/{name}/pulls/{pr_number}/reviews", json=payload
        )
        return result if isinstance(result, dict) else {}

    async def list_review_comments_for_review(
        self, repo: str, pr_number: int, review_id: int
    ) -> list[dict[str, Any]]:
        owner, name = split_repo(repo)
        return await self._paginate(
            f"/repos/{owner}/{name}/pulls/{pr_number}/reviews/{review_id}/comments"
        )

    async def list_review_comments(self, repo: str, pr_number: int) -> list[dict[str, Any]]:
        owner, name = split_repo(repo)
        return await self._paginate(f"/repos/{owner}/{name}/pulls/{pr_number}/comments")

    async def create_review_comment(
        self,
        repo: str,
        pr_number: int,
        *,
        commit_id: str,
        path: str,
        start_line: int,
        end_line: int,
        body: str,
        side: str = "RIGHT",
    ) -> dict[str, Any]:
        """A standalone inline comment (used for suggestions outside an existing thread)."""
        owner, name = split_repo(repo)
        payload: dict[str, Any] = {
            "commit_id": commit_id,
            "path": path,
            "line": end_line,
            "side": side,
            "body": body,
        }
        if start_line != end_line:
            payload["start_line"] = start_line
            payload["start_side"] = side
        result = await self._json(
            "POST", f"/repos/{owner}/{name}/pulls/{pr_number}/comments", json=payload
        )
        return result if isinstance(result, dict) else {}

    async def reply_to_review_comment(
        self, repo: str, pr_number: int, comment_id: int, body: str
    ) -> dict[str, Any]:
        owner, name = split_repo(repo)
        result = await self._json(
            "POST",
            f"/repos/{owner}/{name}/pulls/{pr_number}/comments/{comment_id}/replies",
            json={"body": body},
        )
        return result if isinstance(result, dict) else {}

    # ------------------------------------------------------------------ issue comments

    async def get_pr_head(self, repo: str, pr_number: int) -> str | None:
        owner, name = split_repo(repo)
        result = await self._json("GET", f"/repos/{owner}/{name}/pulls/{pr_number}")
        head = (result.get("head") or {}).get("sha") if isinstance(result, dict) else None
        return head if isinstance(head, str) else None

    async def list_pr_reactions(self, repo: str, pr_number: int) -> list[dict[str, Any]]:
        owner, name = split_repo(repo)
        return await self._paginate(f"/repos/{owner}/{name}/issues/{pr_number}/reactions")

    async def add_pr_reaction(self, repo: str, pr_number: int, content: str) -> dict[str, Any]:
        if content not in {"eyes", "+1"}:
            raise ValueError("review status reactions must be eyes or +1")
        owner, name = split_repo(repo)
        result = await self._json(
            "POST", f"/repos/{owner}/{name}/issues/{pr_number}/reactions", json={"content": content}
        )
        return result if isinstance(result, dict) else {}

    async def delete_pr_reaction(self, repo: str, pr_number: int, reaction_id: int) -> None:
        owner, name = split_repo(repo)
        await self._json(
            "DELETE", f"/repos/{owner}/{name}/issues/{pr_number}/reactions/{reaction_id}"
        )

    async def list_issue_comments(self, repo: str, pr_number: int) -> list[dict[str, Any]]:
        owner, name = split_repo(repo)
        return await self._paginate(f"/repos/{owner}/{name}/issues/{pr_number}/comments")

    async def create_issue_comment(self, repo: str, pr_number: int, body: str) -> dict[str, Any]:
        owner, name = split_repo(repo)
        result = await self._json(
            "POST", f"/repos/{owner}/{name}/issues/{pr_number}/comments", json={"body": body}
        )
        return result if isinstance(result, dict) else {}

    async def update_issue_comment(self, repo: str, comment_id: int, body: str) -> dict[str, Any]:
        owner, name = split_repo(repo)
        result = await self._json(
            "PATCH", f"/repos/{owner}/{name}/issues/comments/{comment_id}", json={"body": body}
        )
        return result if isinstance(result, dict) else {}

    # ------------------------------------------------------------------ check runs

    async def create_check_run(
        self,
        repo: str,
        *,
        head_sha: str,
        external_id: str,
        status: str,
        conclusion: str | None,
        title: str,
        summary: str,
    ) -> dict[str, Any]:
        owner, name = split_repo(repo)
        payload: dict[str, Any] = {
            "name": CHECK_RUN_NAME,
            "head_sha": head_sha,
            "external_id": external_id,
            "status": status,
            "output": {"title": title, "summary": summary},
        }
        if conclusion is not None:
            payload["conclusion"] = conclusion
        result = await self._json("POST", f"/repos/{owner}/{name}/check-runs", json=payload)
        return result if isinstance(result, dict) else {}

    async def update_check_run(
        self,
        repo: str,
        check_run_id: int,
        *,
        status: str,
        conclusion: str | None,
        title: str,
        summary: str,
    ) -> dict[str, Any]:
        owner, name = split_repo(repo)
        payload: dict[str, Any] = {"status": status, "output": {"title": title, "summary": summary}}
        if conclusion is not None:
            payload["conclusion"] = conclusion
        result = await self._json(
            "PATCH", f"/repos/{owner}/{name}/check-runs/{check_run_id}", json=payload
        )
        return result if isinstance(result, dict) else {}

    # ------------------------------------------------------------------ threads (GraphQL)

    async def list_review_threads(self, repo: str, pr_number: int) -> list[ReviewThread]:
        owner, name = split_repo(repo)
        threads: list[ReviewThread] = []
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            data = await self._t._graphql(
                _THREADS_QUERY,
                {"owner": owner, "repo": name, "number": pr_number, "cursor": cursor},
            )
            conn = (
                ((data.get("repository") or {}).get("pullRequest") or {}).get("reviewThreads")
            ) or {}
            for node in conn.get("nodes") or []:
                comments = tuple(c for c in ((node.get("comments") or {}).get("nodes") or []) if c)
                root = comments[0] if comments else {}
                threads.append(
                    ReviewThread(
                        thread_id=str(node["id"]),
                        is_resolved=bool(node.get("isResolved")),
                        is_outdated=bool(node.get("isOutdated")),
                        root_comment_id=root.get("databaseId"),
                        root_comment_node_id=root.get("id"),
                        root_body=root.get("body") or "",
                        comments=comments,
                    )
                )
            page = conn.get("pageInfo") or {}
            if not page.get("hasNextPage"):
                break
            cursor = page.get("endCursor")
        return threads

    async def resolve_thread(self, thread_id: str) -> bool:
        data = await self._t._graphql(_RESOLVE_MUTATION, {"threadId": thread_id})
        thread = ((data.get("resolveReviewThread") or {}).get("thread")) or {}
        return bool(thread.get("isResolved"))

    async def unresolve_thread(self, thread_id: str) -> bool:
        data = await self._t._graphql(_UNRESOLVE_MUTATION, {"threadId": thread_id})
        thread = ((data.get("unresolveReviewThread") or {}).get("thread")) or {}
        return not bool(thread.get("isResolved", True))
