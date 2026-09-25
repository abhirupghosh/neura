"""Per-PR details the list endpoint omits: size, SHAs and the PR's commits.

``GET /repos/{o}/{r}/pulls`` (what :class:`neura.github.sync.GitHubRepoSync`
walks) returns no ``additions`` / ``deletions`` / ``changed_files`` and says
nothing about which commits a PR carried. Project 033's SZZ pass needs both,
so this module fetches, per PR:

* ``GET /pulls/{n}`` — real size, ``head.sha``, ``merge_commit_sha``, and
  GitHub's own ``commits`` total;
* ``GET /pulls/{n}/commits`` — the commit list (server-capped at 250).

and writes them to **every** ``github_prs`` row for that PR (one per linked
project) plus ``github_pr_commits`` in one transaction, rejecting the whole
write when a newer snapshot (``updated_at_remote``) is already stored. It
stamps ``details_synced_at`` with the instant the fetch *started*, so an edit
racing the fetch leaves the row stale rather than falsely fresh.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import structlog

from neura.github.sync import _map_pr_fields, _parse_ts

if TYPE_CHECKING:
    from neura.db.repositories.github_pr_commit_repo import GitHubPRCommitRepository
    from neura.db.repositories.github_pr_repo import GitHubPRRepository
    from neura.github.client import GitHubClient

logger = structlog.get_logger(__name__)

# GET /pulls/{n}/commits never returns more than this many commits.
PR_COMMITS_API_MAX = 250


@dataclass(frozen=True)
class PRDetailsOutcome:
    """What one detail pass wrote.

    ``commit_count`` is GitHub's total from the PR detail (``None`` when the
    payload lacked it); ``commits_truncated`` is ``True`` when the stored list
    is known to be shorter than that total (the 250-commit API cap).
    ``applied`` is ``False`` when the snapshot was older than the stored
    row and was rejected wholesale (see :meth:`GitHubPRRepository.apply_details`).
    """

    commits: int
    commit_count: int | None
    commits_truncated: bool
    applied: bool = True


def map_commit_fields(c: dict[str, Any]) -> dict[str, Any]:
    """Project one ``/pulls/{n}/commits`` item into ``github_pr_commits`` columns.

    The top-level ``author`` is the GitHub account and is ``null`` when the
    commit email is not linked to one; ``commit.author`` is the git identity
    and is always present.
    """
    commit = c.get("commit") if isinstance(c.get("commit"), dict) else {}
    git_author = commit.get("author") if isinstance(commit.get("author"), dict) else {}
    git_committer = commit.get("committer") if isinstance(commit.get("committer"), dict) else {}
    account = c.get("author") if isinstance(c.get("author"), dict) else {}
    parents = c.get("parents") if isinstance(c.get("parents"), list) else []
    message = commit.get("message") or ""
    return {
        "sha": c.get("sha") or "",
        "author_login": account.get("login") or None,
        "author_email": git_author.get("email") or None,
        "authored_at": _parse_ts(git_author.get("date")),
        "committed_at": _parse_ts(git_committer.get("date")),
        "message_headline": message.split("\n", 1)[0],
        "parent_count": len(parents),
        "is_merge": len(parents) > 1,
    }


def _commit_total(pr: dict[str, Any]) -> int | None:
    value = pr.get("commits")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def details_stale(row: dict[str, Any]) -> bool:
    """Whether a ``github_prs`` row needs its detail pass (re-)run.

    Fresh means ``details_synced_at >= updated_at_remote``. A NULL marker, or
    a NULL remote timestamp (cannot prove freshness), is stale.
    """
    synced = _as_aware(row.get("details_synced_at"))
    updated = _as_aware(row.get("updated_at_remote"))
    if synced is None or updated is None:
        return True
    return synced < updated


def _as_aware(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        parsed = _parse_ts(value)
        if parsed is not None:
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


class PRDetailsSync:
    """Fetch and persist size, SHAs and commits for one PR at a time."""

    def __init__(
        self,
        *,
        client: GitHubClient,
        pr_repo: GitHubPRRepository,
        commit_repo: GitHubPRCommitRepository,
    ) -> None:
        self._client = client
        self._pr_repo = pr_repo
        self._commit_repo = commit_repo

    async def sync_pr(
        self,
        *,
        owner: str,
        repo: str,
        pr_number: int,
        fetched_at: datetime | None = None,
        pr_payload: dict[str, Any] | None = None,
    ) -> PRDetailsOutcome:
        """Run the detail + commits pass for one PR. Exceptions propagate.

        ``pr_payload`` skips the detail GET when the caller already holds the
        full single-PR shape (the ``pull_request`` webhook does).
        """
        repo_full_name = f"{owner}/{repo}"
        started = fetched_at or datetime.now(UTC)
        pr = pr_payload
        if pr is None:
            pr = await self._client.get_pr_status(owner, repo, pr_number)
        listed = await self._client.list_pr_commits(owner, repo, pr_number)
        rows = [map_commit_fields(c) for c in listed.items if isinstance(c, dict)]
        rows = [r for r in rows if r["sha"]]

        total = _commit_total(pr)
        if total is not None:
            truncated = total > len(rows)
        else:
            truncated = listed.has_more or len(rows) >= PR_COMMITS_API_MAX
        truncated = truncated or listed.has_more

        written = await self._pr_repo.apply_details(
            repo_full_name=repo_full_name,
            pr_number=pr_number,
            fields={
                **_map_pr_fields(pr),
                "commit_count": total,
                "commits_truncated": truncated,
                "details_synced_at": started,
            },
            commits=rows,
            prune=not truncated,
        )
        if written is None:
            # A newer snapshot (usually a ``pull_request`` webhook) already
            # landed; ours would roll it back. Nothing was written, so the
            # marker stays stale and the next pass refetches.
            logger.info(
                "github.pr_details_stale_snapshot",
                repo=repo_full_name,
                pr_number=pr_number,
                snapshot_updated_at=pr.get("updated_at"),
            )
            return PRDetailsOutcome(
                commits=0, commit_count=total, commits_truncated=truncated, applied=False
            )
        if truncated:
            logger.info(
                "github.pr_commits_truncated",
                repo=repo_full_name,
                pr_number=pr_number,
                stored=len(rows),
                total=total,
            )
        return PRDetailsOutcome(commits=written, commit_count=total, commits_truncated=truncated)
