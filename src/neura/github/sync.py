"""GitHub repo sync service — backfill PRs + comments into the local cache.

Mirrors :mod:`neura.linear.sync` in shape and intent. One ``sync_project``
call walks the entire PR history for a project's linked repo, upserts
each PR into ``github_prs``, then fans out three comment fetches
(issue comments, review comments, reviews) into ``github_pr_comments``
and recounts the denormalized totals.

The sync is expected to run as a FastAPI background task because large
repos can take minutes to backfill — the HTTP caller returns
``{"status": "queued"}`` immediately and the actual work happens here.

Error handling: a single bad PR (e.g. a deleted user causing a 404 on
its review comments) must not abort the rest of the sync. Per-PR errors
are caught, logged with the PR number, recorded on the returned
:class:`SyncStats`, and the loop continues.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

import structlog

from neura.projects.integrations import list_github_integrations

if TYPE_CHECKING:
    from neura.db.repositories.github_pr_comment_repo import GitHubPRCommentRepository
    from neura.db.repositories.github_pr_repo import GitHubPRRepository
    from neura.db.repositories.project_integration_repo import (
        ProjectIntegrationRepository,
    )
    from neura.github.client import GitHubClient

logger = structlog.get_logger(__name__)


@dataclass
class SyncStats:
    """Result counters for a single sync run.

    ``errors`` is a list (not a count) so the caller can surface per-PR
    failure context in logs and API responses without a second query.
    """

    prs: int = 0
    comments: int = 0
    errors: list[str] = field(default_factory=list)


class GitHubRepoSync:
    """Backfill PRs + comments for a project's linked GitHub repo."""

    def __init__(
        self,
        *,
        client: GitHubClient,
        pr_repo: GitHubPRRepository,
        comment_repo: GitHubPRCommentRepository,
        project_integration_repo: ProjectIntegrationRepository,
    ) -> None:
        self._client = client
        self._pr_repo = pr_repo
        self._comment_repo = comment_repo
        self._project_integration_repo = project_integration_repo

    async def sync_project(self, project_id: str) -> SyncStats:
        """Walk every PR across ALL of the project's linked repos and cache it.

        Multi-binding (ADR 0026): a project may link N GitHub repos. This
        fans out over every binding, summing the per-repo :class:`SyncStats`.
        No-op (empty stats) when the project has no GitHub integration. The
        shared ``self._client`` is reused for every repo — callers that need
        per-owner GitHub App installations should resolve a client per repo
        and call :meth:`sync_repo` directly (see the project-create backfill).
        """
        cfgs = await list_github_integrations(self._project_integration_repo, project_id)
        if not cfgs:
            logger.info("github.sync_skipped_no_integration", project_id=project_id)
            return SyncStats()

        total = SyncStats()
        for cfg in cfgs:
            repo_stats = await self.sync_repo(project_id, cfg.repo_full_name)
            total.prs += repo_stats.prs
            total.comments += repo_stats.comments
            total.errors.extend(repo_stats.errors)
        return total

    async def sync_repo(self, project_id: str, repo_full_name: str) -> SyncStats:
        """Walk every PR in a single repo and cache it under ``project_id``.

        The per-repo unit of work. ``sync_project`` calls this once per linked
        repo; the project-create backfill calls it directly so it can resolve
        a fresh GitHub App client per repo owner.
        """
        try:
            owner, repo = repo_full_name.split("/", 1)
        except ValueError:
            logger.warning(
                "github.sync_invalid_repo_full_name",
                project_id=project_id,
                repo_full_name=repo_full_name,
            )
            return SyncStats(errors=[f"invalid repo_full_name: {repo_full_name!r}"])

        logger.info(
            "github.sync_start",
            project_id=project_id,
            repo=repo_full_name,
        )
        stats = SyncStats()

        try:
            async for page in self._client.list_all_prs(owner, repo, state="all"):
                for pr in page:
                    pr_number = pr.get("number")
                    if pr_number is None:
                        continue
                    try:
                        pr_row = await self._pr_repo.upsert(
                            project_id=project_id,
                            repo_full_name=repo_full_name,
                            pr_number=pr_number,
                            **_map_pr_fields(pr),
                        )
                        pr_id = pr_row.get("id")
                        if not pr_id:
                            # Tests with no real DB may return a partial
                            # dict without the server-assigned UUID; skip
                            # comments + recount in that case.
                            stats.prs += 1
                            continue
                        comments_added = await self._sync_comments(
                            pr_id=pr_id,
                            owner=owner,
                            repo=repo,
                            pr_number=pr_number,
                        )
                        await self._pr_repo.recount(pr_id)
                        stats.prs += 1
                        stats.comments += comments_added
                    except Exception as exc:  # noqa: BLE001 — per-PR resilience
                        msg = f"PR #{pr_number}: {type(exc).__name__}: {exc}"
                        logger.warning(
                            "github.sync_pr_failed",
                            project_id=project_id,
                            repo=repo_full_name,
                            pr_number=pr_number,
                            error=msg,
                            exc_info=True,
                        )
                        stats.errors.append(msg)
        except Exception as exc:  # noqa: BLE001 — outer resilience
            msg = f"sync aborted: {type(exc).__name__}: {exc}"
            logger.warning(
                "github.sync_aborted",
                project_id=project_id,
                repo=repo_full_name,
                error=msg,
                exc_info=True,
            )
            stats.errors.append(msg)

        logger.info(
            "github.sync_complete",
            project_id=project_id,
            repo=repo_full_name,
            prs=stats.prs,
            comments=stats.comments,
            errors=len(stats.errors),
        )
        return stats

    async def _sync_comments(
        self,
        *,
        pr_id: str,
        owner: str,
        repo: str,
        pr_number: int,
    ) -> int:
        """Fetch all three comment surfaces for a PR and upsert each.

        Returns the total number of comments persisted across the three
        kinds. The PR row must already exist (caller upserts before
        invoking this) so the recount in ``sync_project`` sees a row to
        update.
        """
        total = 0

        # Issue comments — PR-level conversation thread.
        issue_result = await self._client.get_pr_issue_comments(owner, repo, pr_number)
        for c in issue_result.items:
            await self._comment_repo.upsert(
                github_comment_id=c.get("id", 0),
                kind="issue_comment",
                pr_id=pr_id,
                **_map_issue_comment_fields(c),
            )
            total += 1

        # Inline review comments — file/line-anchored.
        review_comment_result = await self._client.get_pr_review_comments(owner, repo, pr_number)
        for c in review_comment_result.items:
            await self._comment_repo.upsert(
                github_comment_id=c.get("id", 0),
                kind="review_comment",
                pr_id=pr_id,
                **_map_review_comment_fields(c),
            )
            total += 1

        # Reviews — APPROVED / CHANGES_REQUESTED / COMMENTED / DISMISSED.
        reviews = await self._client.list_pr_reviews(owner, repo, pr_number)
        for r in reviews:
            await self._comment_repo.upsert(
                github_comment_id=r.get("id", 0),
                kind="review",
                pr_id=pr_id,
                **_map_review_fields(r),
            )
            total += 1

        return total


def _derive_state(pr: dict[str, Any]) -> str:
    """Translate GitHub's ``state``/``merged_at`` pair into our enum.

    GitHub's PR state is only ``open`` or ``closed``. ``merged`` is a
    derived state: a closed PR with a non-null ``merged_at`` was merged
    rather than closed-without-merge.
    """
    if pr.get("merged_at"):
        return "merged"
    if pr.get("state") == "closed":
        return "closed"
    return "open"


def _user_login(user: dict[str, Any] | None) -> str:
    return (user or {}).get("login", "") if isinstance(user, dict) else ""


def _user_avatar(user: dict[str, Any] | None) -> str:
    return (user or {}).get("avatar_url", "") if isinstance(user, dict) else ""


def _map_pr_fields(pr: dict[str, Any]) -> dict[str, Any]:
    """Project a raw PR payload into the column set of ``github_prs``.

    Skips the natural-key columns (``project_id``, ``repo_full_name``,
    ``pr_number``) — the caller passes those positionally to
    :meth:`GitHubPRRepository.upsert`.
    """
    head = pr.get("head") or {}
    base = pr.get("base") or {}
    user = pr.get("user") or {}
    labels = pr.get("labels") or []
    labels_json = json.dumps(
        [
            {"name": lb.get("name", ""), "color": lb.get("color", "")}
            for lb in labels
            if isinstance(lb, dict)
        ]
    )
    return {
        "title": pr.get("title") or "",
        "body": pr.get("body") or "",
        "state": _derive_state(pr),
        "draft": bool(pr.get("draft", False)),
        "author_login": _user_login(user),
        "author_avatar_url": _user_avatar(user),
        "base_branch": (base.get("ref") or "") if isinstance(base, dict) else "",
        "head_branch": (head.get("ref") or "") if isinstance(head, dict) else "",
        "additions": int(pr.get("additions") or 0),
        "deletions": int(pr.get("deletions") or 0),
        "changed_files": int(pr.get("changed_files") or 0),
        "labels_json": labels_json,
        "url": pr.get("html_url") or pr.get("url") or "",
        "created_at_remote": _parse_ts(pr.get("created_at")),
        "updated_at_remote": _parse_ts(pr.get("updated_at")),
        "merged_at_remote": _parse_ts(pr.get("merged_at")),
        "closed_at_remote": _parse_ts(pr.get("closed_at")),
    }


def _parse_ts(value: Any) -> datetime | None:
    """Parse a GitHub ISO-8601 timestamp string into an aware datetime.

    The ``github_prs`` ``*_remote`` columns are ``timestamptz``; asyncpg
    binds them via a prepared statement and rejects raw strings with
    ``DataError``. GitHub emits ``...Z``-suffixed UTC timestamps, which
    ``datetime.fromisoformat`` only accepts once normalized to ``+00:00``.
    Returns ``None`` for null/blank/malformed input so the column nulls out.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _map_issue_comment_fields(c: dict[str, Any]) -> dict[str, Any]:
    """Project a raw issue-comment payload into ``github_pr_comments`` columns."""
    user = c.get("user") or {}
    return {
        "author_login": _user_login(user),
        "author_avatar_url": _user_avatar(user),
        "body": c.get("body") or "",
        "url": c.get("html_url") or "",
        "created_at_remote": c.get("created_at"),
        "updated_at_remote": c.get("updated_at"),
    }


def _map_review_comment_fields(c: dict[str, Any]) -> dict[str, Any]:
    """Project a raw inline-review-comment payload into ``github_pr_comments``."""
    user = c.get("user") or {}
    return {
        "author_login": _user_login(user),
        "author_avatar_url": _user_avatar(user),
        "body": c.get("body") or "",
        "path": c.get("path") or "",
        "diff_hunk": c.get("diff_hunk") or "",
        "url": c.get("html_url") or "",
        "created_at_remote": c.get("created_at"),
        "updated_at_remote": c.get("updated_at"),
    }


def _map_review_fields(r: dict[str, Any]) -> dict[str, Any]:
    """Project a raw review payload into ``github_pr_comments``.

    Reviews use ``submitted_at`` instead of ``created_at`` / ``updated_at``
    and their ``state`` is upper-cased (``APPROVED``,
    ``CHANGES_REQUESTED``, …) — we lowercase to match the cached enum.
    """
    user = r.get("user") or {}
    submitted_at = r.get("submitted_at")
    state = (r.get("state") or "").lower() or None
    # GitHub uses CHANGES_REQUESTED; the cache schema uses
    # changes_requested. Same shape after .lower().
    return {
        "author_login": _user_login(user),
        "author_avatar_url": _user_avatar(user),
        "body": r.get("body") or "",
        "state": state,
        "url": r.get("html_url") or "",
        "created_at_remote": submitted_at,
        "updated_at_remote": submitted_at,
    }
