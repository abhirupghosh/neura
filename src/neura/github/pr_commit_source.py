"""A PR's commits and line blame from GitHub, for commit attribution (project 033).

:mod:`neura.github.comment_objective_derivation` needs, per PR, the full commit
messages (``github_pr_commits`` keeps only the headline, so trailers are lost) and,
per inline comment, which PR commit last touched the commented line. Both come from
the GitHub App installation that owns the repo:

* :meth:`GitHubPrCommitSource.commits` — ``GET /pulls/{n}/commits`` (≤ 250).
* :meth:`GitHubPrCommitSource.line_commit` — GraphQL ``blame`` of the file at the
  commit the comment was made on; the range covering the line names the commit.

Everything is cached for the run (one blame per ``(repo, ref, path)``), and every
GitHub failure degrades to ``None`` — the caller falls back to the stored commit
list and to PR-level rules; attribution never fails a comment because GitHub did.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import structlog

from neura.github.pr_details import map_commit_fields
from neura.telemetry.commit_attribution import PrCommit

logger = structlog.get_logger(__name__)

#: GraphQL blame calls per run; beyond it line-level attribution is skipped.
DEFAULT_MAX_BLAMES = 500

ClientResolver = Callable[[str], Awaitable[Any | None]]


class PrCommitSource(Protocol):
    async def commits(self, repo_full_name: str, pr_number: int) -> list[PrCommit] | None: ...

    async def line_commit(
        self, repo_full_name: str, ref: str, path: str, line: int
    ) -> str | None: ...

    async def aclose(self) -> None: ...


def commit_from_api(item: dict[str, Any]) -> PrCommit | None:
    fields = map_commit_fields(item)
    sha = (item.get("sha") or "").lower()
    if not sha:
        return None
    commit = item.get("commit") if isinstance(item.get("commit"), dict) else {}
    return PrCommit(
        sha=sha,
        message=commit.get("message") or "",
        committed_at=fields.get("committed_at"),
        author_login=fields.get("author_login"),
    )


def line_in_ranges(ranges: list[tuple[int, int, str]], line: int) -> str | None:
    for start, end, sha in ranges:
        if start <= line <= end:
            return sha
    return None


class GitHubPrCommitSource:
    """:class:`PrCommitSource` over per-owner GitHub App clients (``resolve_client(owner)``)."""

    def __init__(self, resolve_client: ClientResolver, *, max_blames: int = DEFAULT_MAX_BLAMES):
        self._resolve = resolve_client
        self._clients: dict[str, Any | None] = {}
        self._commits: dict[tuple[str, int], list[PrCommit] | None] = {}
        self._blames: dict[tuple[str, str, str], list[tuple[int, int, str]] | None] = {}
        self._blames_left = max_blames

    async def _client(self, owner: str) -> Any | None:
        if owner not in self._clients:
            try:
                self._clients[owner] = await self._resolve(owner)
            except Exception:  # noqa: BLE001 — no client means PR-level rules only
                logger.warning("pr_commit_source.client_failed", owner=owner, exc_info=True)
                self._clients[owner] = None
        return self._clients[owner]

    async def commits(self, repo_full_name: str, pr_number: int) -> list[PrCommit] | None:
        key = (repo_full_name.lower(), pr_number)
        if key in self._commits:
            return self._commits[key]
        owner, _, name = repo_full_name.partition("/")
        client = await self._client(owner.lower())
        out: list[PrCommit] | None = None
        if client is not None:
            try:
                page = await client.list_pr_commits(owner, name, pr_number)
                out = [c for c in (commit_from_api(i) for i in page.items) if c is not None]
            except Exception as exc:  # noqa: BLE001
                logger.warning("pr_commit_source.commits_failed", pr=key, error=type(exc).__name__)
        self._commits[key] = out
        return out

    async def line_commit(self, repo_full_name: str, ref: str, path: str, line: int) -> str | None:
        key = (repo_full_name.lower(), ref.lower(), path)
        if key not in self._blames:
            ranges: list[tuple[int, int, str]] | None = None
            owner, _, name = repo_full_name.partition("/")
            client = await self._client(owner.lower())
            if client is not None and self._blames_left > 0:
                self._blames_left -= 1
                try:
                    ranges = await client.get_blame_ranges(owner, name, ref, path)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "pr_commit_source.blame_failed",
                        repo=repo_full_name,
                        path=path,
                        error=type(exc).__name__,
                    )
            self._blames[key] = ranges
        ranges = self._blames[key]
        return line_in_ranges(ranges, line) if ranges else None

    async def aclose(self) -> None:
        for client in self._clients.values():
            if client is not None:
                try:
                    await client.close()
                except Exception:  # noqa: BLE001
                    logger.debug("pr_commit_source.close_failed", exc_info=True)
        self._clients.clear()


def from_app_installations() -> GitHubPrCommitSource:
    """Production wiring: one GitHub App installation client per repo owner."""
    from neura.github.app_auth import resolve_github_client_for_repo

    return GitHubPrCommitSource(resolve_github_client_for_repo)
