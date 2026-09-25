"""Repository for ``github_pr_commits`` (migration ``075_github_pr_details``).

One row per ``(repo_full_name, pr_number, sha)`` — the commits GitHub lists
for a PR. Keyed by repo + number rather than ``github_prs.id`` because a PR's
commits are a property of the PR on GitHub, not of the per-project fan-out
rows in ``github_prs``. Project 033 uses this table to map blamed commits
back to the PR that introduced them (SZZ).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from neura.db.repositories.base import BaseRepository

_COLUMNS = (
    "repo_full_name",
    "pr_number",
    "sha",
    "author_login",
    "author_email",
    "authored_at",
    "committed_at",
    "message_headline",
    "parent_count",
    "is_merge",
)
_MUTABLE = _COLUMNS[3:]

_TABLE = "github_pr_commits"


async def write_commits(
    execute: Callable[[str, tuple], Awaitable[Any]],
    *,
    repo_full_name: str,
    pr_number: int,
    commits: Sequence[dict[str, Any]],
    prune: bool,
) -> int:
    """Upsert one PR's commits through ``execute``; optionally prune the rest.

    Shared by :meth:`GitHubPRCommitRepository.replace_for_pr` (pool-level
    statements) and :meth:`GitHubPRRepository.apply_details` (inside its
    transaction, where ``execute`` is the transaction cursor's). Returns the
    number of commits written.
    """
    placeholders = "(" + ", ".join(["%s"] * len(_COLUMNS)) + ")"
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in _MUTABLE)
    written = 0
    for commit in commits:
        sha = commit.get("sha")
        if not sha:
            continue
        values = [repo_full_name, pr_number, sha, *(commit.get(c) for c in _COLUMNS[3:])]
        await execute(
            f"INSERT INTO {_TABLE} ({', '.join(_COLUMNS)}) VALUES {placeholders} "
            "ON CONFLICT (repo_full_name, pr_number, sha) "
            f"DO UPDATE SET {updates}, updated_at = now()",
            tuple(values),
        )
        written += 1
    if prune:
        keep = [c["sha"] for c in commits if c.get("sha")]
        await execute(
            f"DELETE FROM {_TABLE} "
            "WHERE repo_full_name = %s AND pr_number = %s AND NOT (sha = ANY(%s))",
            (repo_full_name, pr_number, keep),
        )
    return written


class GitHubPRCommitRepository(BaseRepository):
    """Idempotent writes and reads for ``github_pr_commits``."""

    TABLE = _TABLE

    async def replace_for_pr(
        self,
        *,
        repo_full_name: str,
        pr_number: int,
        commits: Sequence[dict[str, Any]],
        prune: bool,
    ) -> int:
        """Upsert ``commits`` for one PR; optionally drop SHAs no longer listed.

        ``prune`` must only be ``True`` when ``commits`` is the PR's complete
        list: a force-push removes commits from a PR, but a list truncated at
        GitHub's 250-commit cap would otherwise delete real history. Returns
        the number of commits written.
        """
        return await write_commits(
            self._execute,
            repo_full_name=repo_full_name,
            pr_number=pr_number,
            commits=commits,
            prune=prune,
        )

    async def list_for_pr(self, repo_full_name: str, pr_number: int) -> list[dict]:
        """Commits for one PR, oldest authored first."""
        return await self._execute(
            f"SELECT * FROM {self.TABLE} WHERE repo_full_name = %s AND pr_number = %s "
            "ORDER BY authored_at NULLS LAST, id",
            (repo_full_name, pr_number),
        )

    async def list_prs_for_sha(self, sha: str) -> list[dict]:
        """Every ``(repo_full_name, pr_number)`` that lists ``sha``."""
        return await self._execute(
            f"SELECT repo_full_name, pr_number FROM {self.TABLE} WHERE sha = %s",
            (sha,),
        )
