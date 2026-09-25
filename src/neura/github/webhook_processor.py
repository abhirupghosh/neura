"""Process GitHub webhook events and update the local PR + Issues caches.

PR path mirrors the original processor. Issues path (Linear replacement
Phase A) handles plain ``issues`` events and plain ``issue_comment``
deliveries (no ``issue.pull_request`` marker).
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any

import structlog

from neura.github.issue_sync import map_issue_comment_fields, map_issue_fields
from neura.github.sync import (
    _map_issue_comment_fields,
    _map_pr_fields,
    _map_review_comment_fields,
    _map_review_fields,
)
from neura.projects.integrations import list_projects_for_github_repo

if TYPE_CHECKING:
    from neura.db.repositories.github_issue_comment_repo import (
        GitHubIssueCommentRepository,
    )
    from neura.db.repositories.github_issue_repo import GitHubIssueRepository
    from neura.db.repositories.github_pr_comment_repo import (
        GitHubPRCommentRepository,
    )
    from neura.db.repositories.github_pr_commit_repo import GitHubPRCommitRepository
    from neura.db.repositories.github_pr_repo import GitHubPRRepository
    from neura.db.repositories.project_integration_repo import (
        ProjectIntegrationRepository,
    )
    from neura.github.client import GitHubClient

logger = structlog.get_logger(__name__)

# ``pull_request`` actions after which a PR's commit list may differ.
_COMMIT_CHANGING_ACTIONS = frozenset({"opened", "synchronize", "reopened", "closed"})

# GitHub events this processor knows how to handle.
_HANDLED_EVENTS = frozenset(
    {
        "pull_request",
        "issue_comment",
        "pull_request_review_comment",
        "pull_request_review",
        "issues",
        "sub_issues",
    }
)


class GitHubWebhookProcessor:
    """Persist PR + Issues cache updates triggered by GitHub webhooks."""

    def __init__(
        self,
        *,
        pr_repo: GitHubPRRepository,
        comment_repo: GitHubPRCommentRepository,
        project_integration_repo: ProjectIntegrationRepository,
        client: GitHubClient | None = None,
        issue_repo: GitHubIssueRepository | None = None,
        issue_comment_repo: GitHubIssueCommentRepository | None = None,
        commit_repo: GitHubPRCommitRepository | None = None,
    ) -> None:
        self._pr_repo = pr_repo
        self._comment_repo = comment_repo
        self._project_integration_repo = project_integration_repo
        self._client = client
        self._issue_repo = issue_repo
        self._issue_comment_repo = issue_comment_repo
        self._commit_repo = commit_repo

    async def process(self, event_type: str, payload: dict[str, Any]) -> None:
        """Dispatch a single GitHub webhook delivery to its handler."""
        if event_type not in _HANDLED_EVENTS:
            return

        repository = payload.get("repository")
        if not isinstance(repository, dict):
            return
        repo_full_name = repository.get("full_name")
        if not repo_full_name:
            return

        try:
            project_ids = await list_projects_for_github_repo(
                self._project_integration_repo, repo_full_name
            )
        except Exception:  # noqa: BLE001 — lookup must not crash the webhook
            logger.warning(
                "github.webhook_project_lookup_failed",
                event_type=event_type,
                repo=repo_full_name,
                exc_info=True,
            )
            project_ids = []

        effective_ids: list[str | None] = list(project_ids) if project_ids else [None]

        owner, _, repo_name = repo_full_name.partition("/")
        if not owner or not repo_name:
            return

        try:
            if event_type == "pull_request":
                await self._handle_pull_request(payload, repo_full_name, effective_ids)
            elif event_type == "issue_comment":
                issue = payload.get("issue") or {}
                if isinstance(issue, dict) and isinstance(issue.get("pull_request"), dict):
                    await self._handle_pr_issue_comment(
                        payload, repo_full_name, effective_ids, owner, repo_name
                    )
                elif isinstance(issue, dict):
                    await self._handle_plain_issue_comment(payload, repo_full_name, effective_ids)
            elif event_type == "pull_request_review_comment":
                await self._handle_review_comment(payload, repo_full_name, effective_ids)
            elif event_type == "pull_request_review":
                await self._handle_review(payload, repo_full_name, effective_ids)
            elif event_type == "issues":
                await self._handle_issues(payload, repo_full_name, effective_ids)
            elif event_type == "sub_issues":
                await self._handle_sub_issues(payload, repo_full_name, effective_ids)
        except Exception:  # noqa: BLE001 — webhook must never crash the caller
            logger.warning(
                "github.webhook_process_failed",
                event_type=event_type,
                repo=repo_full_name,
                exc_info=True,
            )

    # ------------------------------------------------------------------
    # PR handlers
    # ------------------------------------------------------------------

    async def _handle_pull_request(
        self,
        payload: dict[str, Any],
        repo_full_name: str,
        project_ids: list[str | None],
    ) -> None:
        """``pull_request`` events carry the full PR object — just upsert."""
        pr = payload.get("pull_request") or {}
        pr_number = pr.get("number")
        if pr_number is None:
            return
        fields = _map_pr_fields(pr)
        for project_id in project_ids:
            await self._pr_repo.upsert(
                project_id=project_id,
                repo_full_name=repo_full_name,
                pr_number=pr_number,
                **fields,
            )
        await self._sync_pr_commits(payload, repo_full_name, pr)
        logger.info(
            "github.webhook_pr_cached",
            action=payload.get("action"),
            pr_number=pr_number,
            repo=repo_full_name,
            project_count=len(project_ids),
        )

    async def _sync_pr_commits(
        self,
        payload: dict[str, Any],
        repo_full_name: str,
        pr: dict[str, Any],
    ) -> None:
        """Refresh the PR's commit list when its commits can have changed.

        The ``pull_request`` payload is already the full single-PR shape
        (size, ``head.sha``, ``merge_commit_sha``, ``commits`` total), so
        only ``/pulls/{n}/commits`` is fetched. Best-effort: a failure here
        leaves ``details_synced_at`` stale for the backfill to pick up.
        """
        if self._commit_repo is None or self._client is None:
            return
        if payload.get("action") not in _COMMIT_CHANGING_ACTIONS:
            return
        owner, _, name = repo_full_name.partition("/")
        pr_number = pr.get("number")
        if not owner or not name or not isinstance(pr_number, int):
            return
        from neura.github.pr_details import PRDetailsSync

        details = PRDetailsSync(
            client=self._client, pr_repo=self._pr_repo, commit_repo=self._commit_repo
        )
        try:
            await details.sync_pr(owner=owner, repo=name, pr_number=pr_number, pr_payload=pr)
        except Exception:  # noqa: BLE001 — commits are an enrichment, not the cache
            logger.warning(
                "github.webhook_pr_commits_failed",
                repo=repo_full_name,
                pr_number=pr_number,
                exc_info=True,
            )

    async def _handle_pr_issue_comment(
        self,
        payload: dict[str, Any],
        repo_full_name: str,
        project_ids: list[str | None],
        owner: str,
        repo_name: str,
    ) -> None:
        """PR-attached ``issue_comment`` (``issue.pull_request`` present)."""
        issue = payload.get("issue") or {}
        comment = payload.get("comment") or {}
        pr_number = issue.get("number")
        comment_id = comment.get("id")
        action = payload.get("action") or ""
        if pr_number is None or comment_id is None:
            return

        pr_full = await self._fetch_pr_or_none(owner, repo_name, pr_number) or issue
        pr_fields = _map_pr_fields(pr_full)

        for project_id in project_ids:
            pr_row = await self._pr_repo.upsert(
                project_id=project_id,
                repo_full_name=repo_full_name,
                pr_number=pr_number,
                **pr_fields,
            )
            pr_id = pr_row.get("id")
            if not pr_id:
                continue
            if action == "deleted":
                await self._comment_repo.delete(comment_id, "issue_comment")
            else:
                await self._comment_repo.upsert(
                    github_comment_id=comment_id,
                    kind="issue_comment",
                    pr_id=pr_id,
                    **_map_issue_comment_fields(comment),
                )
            await self._pr_repo.recount(pr_id)

    async def _handle_review_comment(
        self,
        payload: dict[str, Any],
        repo_full_name: str,
        project_ids: list[str | None],
    ) -> None:
        """``pull_request_review_comment`` carries the full PR alongside the comment."""
        pr = payload.get("pull_request") or {}
        comment = payload.get("comment") or {}
        action = payload.get("action") or ""
        pr_number = pr.get("number")
        comment_id = comment.get("id")
        if pr_number is None or comment_id is None:
            return

        pr_fields = _map_pr_fields(pr)
        for project_id in project_ids:
            pr_row = await self._pr_repo.upsert(
                project_id=project_id,
                repo_full_name=repo_full_name,
                pr_number=pr_number,
                **pr_fields,
            )
            pr_id = pr_row.get("id")
            if not pr_id:
                continue
            if action == "deleted":
                await self._comment_repo.delete(comment_id, "review_comment")
            else:
                await self._comment_repo.upsert(
                    github_comment_id=comment_id,
                    kind="review_comment",
                    pr_id=pr_id,
                    **_map_review_comment_fields(comment),
                )
            await self._pr_repo.recount(pr_id)

    async def _handle_review(
        self,
        payload: dict[str, Any],
        repo_full_name: str,
        project_ids: list[str | None],
    ) -> None:
        """``pull_request_review`` is an APPROVED/COMMENTED/CHANGES_REQUESTED row."""
        pr = payload.get("pull_request") or {}
        review = payload.get("review") or {}
        action = payload.get("action") or ""
        pr_number = pr.get("number")
        review_id = review.get("id")
        if pr_number is None or review_id is None:
            return

        pr_fields = _map_pr_fields(pr)
        for project_id in project_ids:
            pr_row = await self._pr_repo.upsert(
                project_id=project_id,
                repo_full_name=repo_full_name,
                pr_number=pr_number,
                **pr_fields,
            )
            pr_id = pr_row.get("id")
            if not pr_id:
                continue
            # dismissed re-upserts with DISMISSED state; create/edit upsert too.
            _ = action
            await self._comment_repo.upsert(
                github_comment_id=review_id,
                kind="review",
                pr_id=pr_id,
                **_map_review_fields(review),
            )
            await self._pr_repo.recount(pr_id)

    # ------------------------------------------------------------------
    # Issues handlers
    # ------------------------------------------------------------------

    async def _handle_issues(
        self,
        payload: dict[str, Any],
        repo_full_name: str,
        project_ids: list[str | None],
    ) -> None:
        """``issues`` events: opened/edited/closed/reopened/deleted/…"""
        if self._issue_repo is None:
            return
        issue = payload.get("issue") or {}
        if not isinstance(issue, dict):
            return
        # Defensive: never cache a PR that arrived on the issues event.
        if isinstance(issue.get("pull_request"), dict):
            return
        issue_number = issue.get("number")
        if issue_number is None:
            return
        action = (payload.get("action") or "").lower()
        fields = map_issue_fields(issue)

        for project_id in project_ids:
            if action == "deleted":
                await self._issue_repo.delete(project_id, repo_full_name, int(issue_number))
            else:
                await self._issue_repo.upsert(
                    project_id=project_id,
                    repo_full_name=repo_full_name,
                    issue_number=int(issue_number),
                    **fields,
                )
        logger.info(
            "github.webhook_issue_cached",
            action=action,
            issue_number=issue_number,
            repo=repo_full_name,
            project_count=len(project_ids),
        )

    async def _handle_plain_issue_comment(
        self,
        payload: dict[str, Any],
        repo_full_name: str,
        project_ids: list[str | None],
    ) -> None:
        """Plain-issue ``issue_comment`` (no ``issue.pull_request``)."""
        if self._issue_repo is None or self._issue_comment_repo is None:
            return
        issue = payload.get("issue") or {}
        comment = payload.get("comment") or {}
        issue_number = issue.get("number")
        comment_id = comment.get("id")
        action = (payload.get("action") or "").lower()
        if issue_number is None or comment_id is None:
            return

        fields = map_issue_fields(issue)
        for project_id in project_ids:
            issue_row = await self._issue_repo.upsert(
                project_id=project_id,
                repo_full_name=repo_full_name,
                issue_number=int(issue_number),
                **fields,
            )
            issue_id = issue_row.get("id")
            if not issue_id:
                continue
            if action == "deleted":
                await self._issue_comment_repo.delete(int(comment_id))
            else:
                await self._issue_comment_repo.upsert(
                    github_comment_id=int(comment_id),
                    issue_id=str(issue_id),
                    **map_issue_comment_fields(comment),
                )
            await self._issue_repo.recount(str(issue_id))

    async def _handle_sub_issues(
        self,
        payload: dict[str, Any],
        repo_full_name: str,
        project_ids: list[str | None],
    ) -> None:
        """Best-effort parent/child pointer update for sub-issues webhooks."""
        if self._issue_repo is None:
            return
        # GitHub sub-issues payloads vary; accept common shapes.
        parent = payload.get("parent_issue") or payload.get("parent") or {}
        sub = payload.get("sub_issue") or payload.get("issue") or {}
        if not isinstance(sub, dict):
            return
        issue_number = sub.get("number")
        if issue_number is None:
            return
        fields = map_issue_fields(sub)
        if isinstance(parent, dict):
            if parent.get("id") is not None:
                with contextlib.suppress(TypeError, ValueError):
                    fields["parent_github_id"] = int(parent["id"])
            if parent.get("number") is not None:
                with contextlib.suppress(TypeError, ValueError):
                    fields["parent_issue_number"] = int(parent["number"])
        for project_id in project_ids:
            await self._issue_repo.upsert(
                project_id=project_id,
                repo_full_name=repo_full_name,
                issue_number=int(issue_number),
                **fields,
            )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    async def _fetch_pr_or_none(
        self, owner: str, repo: str, pr_number: int
    ) -> dict[str, Any] | None:
        """Best-effort PR fetch — returns ``None`` when no client is wired."""
        if self._client is None:
            return None
        try:
            return await self._client.get_pr_status(owner, repo, pr_number)
        except Exception:  # noqa: BLE001 — fall back to the issue payload
            logger.warning(
                "github.webhook_pr_fetch_failed",
                owner=owner,
                repo=repo,
                pr_number=pr_number,
                exc_info=True,
            )
            return None
