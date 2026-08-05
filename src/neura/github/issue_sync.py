"""GitHub Issues sync service — backfill plain issues into the local cache.

Mirrors :mod:`neura.github.sync` (PR backfill). Filters out pull requests
from the Issues API (GitHub returns both on ``/issues``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import structlog

from neura.projects.integrations import list_github_integrations

if TYPE_CHECKING:
    from neura.db.repositories.github_issue_comment_repo import (
        GitHubIssueCommentRepository,
    )
    from neura.db.repositories.github_issue_repo import GitHubIssueRepository
    from neura.db.repositories.project_integration_repo import (
        ProjectIntegrationRepository,
    )
    from neura.github.client import GitHubClient

logger = structlog.get_logger(__name__)


@dataclass
class IssueSyncStats:
    """Result counters for a single issue sync run."""

    issues: int = 0
    comments: int = 0
    errors: list[str] = field(default_factory=list)


class GitHubIssueSync:
    """Backfill plain issues (+ optional comments) for a project's linked repos."""

    def __init__(
        self,
        *,
        client: GitHubClient,
        issue_repo: GitHubIssueRepository,
        comment_repo: GitHubIssueCommentRepository | None = None,
        project_integration_repo: ProjectIntegrationRepository,
        sync_comments: bool = False,
    ) -> None:
        self._client = client
        self._issue_repo = issue_repo
        self._comment_repo = comment_repo
        self._project_integration_repo = project_integration_repo
        self._sync_comments = sync_comments

    async def sync_project(self, project_id: str) -> IssueSyncStats:
        """Walk every plain issue across all linked repos."""
        cfgs = await list_github_integrations(self._project_integration_repo, project_id)
        if not cfgs:
            logger.info("github.issue_sync_skipped_no_integration", project_id=project_id)
            return IssueSyncStats()

        total = IssueSyncStats()
        for cfg in cfgs:
            repo_stats = await self.sync_repo(project_id, cfg.repo_full_name)
            total.issues += repo_stats.issues
            total.comments += repo_stats.comments
            total.errors.extend(repo_stats.errors)
        return total

    async def sync_repo(self, project_id: str, repo_full_name: str) -> IssueSyncStats:
        """Walk every plain issue in a single repo and cache under ``project_id``."""
        try:
            owner, repo = repo_full_name.split("/", 1)
        except ValueError:
            logger.warning(
                "github.issue_sync_invalid_repo_full_name",
                project_id=project_id,
                repo_full_name=repo_full_name,
            )
            return IssueSyncStats(errors=[f"invalid repo_full_name: {repo_full_name!r}"])

        logger.info(
            "github.issue_sync_start",
            project_id=project_id,
            repo=repo_full_name,
        )
        stats = IssueSyncStats()
        synced_at = datetime.now(UTC)

        try:
            async for page in self._client.list_all_issues(owner, repo, state="all"):
                for issue in page:
                    if is_pull_request_payload(issue):
                        continue
                    issue_number = issue.get("number")
                    if issue_number is None:
                        continue
                    try:
                        issue_row = await self._issue_repo.upsert(
                            project_id=project_id,
                            repo_full_name=repo_full_name,
                            issue_number=int(issue_number),
                            **map_issue_fields(issue, synced_at=synced_at),
                        )
                        issue_id = issue_row.get("id")
                        stats.issues += 1
                        if self._sync_comments and self._comment_repo is not None and issue_id:
                            added = await self._sync_issue_comments(
                                issue_id=str(issue_id),
                                owner=owner,
                                repo=repo,
                                issue_number=int(issue_number),
                            )
                            await self._issue_repo.recount(str(issue_id))
                            stats.comments += added
                    except Exception as exc:  # noqa: BLE001 — per-issue resilience
                        msg = f"issue #{issue_number}: {type(exc).__name__}: {exc}"
                        logger.warning(
                            "github.issue_sync_issue_failed",
                            project_id=project_id,
                            repo=repo_full_name,
                            issue_number=issue_number,
                            error=msg,
                            exc_info=True,
                        )
                        stats.errors.append(msg)
        except Exception as exc:  # noqa: BLE001 — outer resilience
            msg = f"issue sync aborted: {type(exc).__name__}: {exc}"
            logger.warning(
                "github.issue_sync_aborted",
                project_id=project_id,
                repo=repo_full_name,
                error=msg,
                exc_info=True,
            )
            stats.errors.append(msg)

        logger.info(
            "github.issue_sync_complete",
            project_id=project_id,
            repo=repo_full_name,
            issues=stats.issues,
            comments=stats.comments,
            errors=len(stats.errors),
        )
        return stats

    async def _sync_issue_comments(
        self,
        *,
        issue_id: str,
        owner: str,
        repo: str,
        issue_number: int,
    ) -> int:
        """Fetch and upsert conversation comments for one issue."""
        assert self._comment_repo is not None
        total = 0
        result = await self._client.get_issue_comments(owner, repo, issue_number)
        for c in result.items:
            await self._comment_repo.upsert(
                github_comment_id=int(c.get("id") or 0),
                issue_id=issue_id,
                **map_issue_comment_fields(c),
            )
            total += 1
        return total


def is_pull_request_payload(item: dict[str, Any]) -> bool:
    """True when a GitHub Issues API item is actually a pull request."""
    pr = item.get("pull_request")
    return isinstance(pr, dict) and bool(pr)


def map_issue_fields(
    issue: dict[str, Any],
    *,
    synced_at: datetime | None = None,
) -> dict[str, Any]:
    """Project a raw issue payload into ``github_issues`` columns."""
    user = issue.get("user") or {}
    labels = issue.get("labels") or []
    labels_json = json.dumps(
        [
            {"name": lb.get("name", ""), "color": lb.get("color", "")}
            for lb in labels
            if isinstance(lb, dict)
        ]
    )
    assignees = issue.get("assignees") or []
    assignees_json = json.dumps(
        [
            {
                "login": a.get("login", ""),
                "avatar_url": a.get("avatar_url", ""),
            }
            for a in assignees
            if isinstance(a, dict)
        ]
    )
    milestone = issue.get("milestone")
    milestone_json: str | None = None
    if isinstance(milestone, dict):
        milestone_json = json.dumps(
            {
                "title": milestone.get("title") or "",
                "number": milestone.get("number"),
                "state": milestone.get("state") or "",
            }
        )

    parent = issue.get("parent")
    parent_github_id: int | None = None
    parent_issue_number: int | None = None
    if isinstance(parent, dict):
        if parent.get("id") is not None:
            try:
                parent_github_id = int(parent["id"])
            except (TypeError, ValueError):
                parent_github_id = None
        if parent.get("number") is not None:
            try:
                parent_issue_number = int(parent["number"])
            except (TypeError, ValueError):
                parent_issue_number = None

    issue_type_val: str | None = None
    raw_type = issue.get("type") or issue.get("issue_type")
    if isinstance(raw_type, dict):
        issue_type_val = str(raw_type.get("name") or raw_type.get("id") or "") or None
    elif isinstance(raw_type, str) and raw_type:
        issue_type_val = raw_type

    github_id: int | None = None
    if issue.get("id") is not None:
        try:
            github_id = int(issue["id"])
        except (TypeError, ValueError):
            github_id = None

    fields: dict[str, Any] = {
        "github_id": github_id,
        "node_id": issue.get("node_id") or None,
        "title": issue.get("title") or "",
        "body": issue.get("body") or "",
        "state": (issue.get("state") or "open").lower(),
        "state_reason": issue.get("state_reason"),
        "locked": bool(issue.get("locked", False)),
        "author_login": _user_login(user if isinstance(user, dict) else None),
        "author_avatar_url": _user_avatar(user if isinstance(user, dict) else None),
        "assignees_json": assignees_json,
        "labels_json": labels_json,
        "milestone_json": milestone_json,
        "issue_type": issue_type_val,
        "parent_github_id": parent_github_id,
        "parent_issue_number": parent_issue_number,
        "comments_count": int(issue.get("comments") or 0),
        "url": issue.get("html_url") or issue.get("url") or "",
        "created_at_remote": _parse_ts(issue.get("created_at")),
        "updated_at_remote": _parse_ts(issue.get("updated_at")),
        "closed_at_remote": _parse_ts(issue.get("closed_at")),
    }
    if synced_at is not None:
        fields["synced_at"] = synced_at
    return fields


def map_issue_comment_fields(c: dict[str, Any]) -> dict[str, Any]:
    """Project a raw issue-comment payload into ``github_issue_comments`` columns."""
    user = c.get("user") or {}
    return {
        "author_login": _user_login(user if isinstance(user, dict) else None),
        "author_avatar_url": _user_avatar(user if isinstance(user, dict) else None),
        "body": c.get("body") or "",
        "url": c.get("html_url") or "",
        "created_at_remote": _parse_ts(c.get("created_at")),
        "updated_at_remote": _parse_ts(c.get("updated_at")),
    }


def _user_login(user: dict[str, Any] | None) -> str:
    return (user or {}).get("login", "") if isinstance(user, dict) else ""


def _user_avatar(user: dict[str, Any] | None) -> str:
    return (user or {}).get("avatar_url", "") if isinstance(user, dict) else ""


def _parse_ts(value: Any) -> datetime | None:
    """Parse a GitHub ISO-8601 timestamp into an aware datetime."""
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
