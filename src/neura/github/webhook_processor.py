"""Process GitHub webhook events and update the local PR + comment cache.

Mirrors :mod:`neura.linear.webhook_processor`. The handler resolves the
event's repo to one or more Neura projects (a single repo can be linked
to multiple projects), then for each project:

1. Upserts the parent PR row. For ``issue_comment`` events the payload
   doesn't carry the full PR record, so we call ``client.get_pr_status``
   to fetch it before persisting — guarantees the parent row exists
   before any comment ``recount`` is invoked (Phase 1 risk #2).
2. Upserts the comment with the right ``kind``.
3. Calls ``pr_repo.recount(pr_id)`` so the denormalized counts stay
   current.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import structlog

from neura.github.sync import (
    _map_issue_comment_fields,
    _map_pr_fields,
    _map_review_comment_fields,
    _map_review_fields,
)
from neura.projects.integrations import list_projects_for_github_repo

if TYPE_CHECKING:
    from neura.db.repositories.github_pr_comment_repo import (
        GitHubPRCommentRepository,
    )
    from neura.db.repositories.github_pr_repo import GitHubPRRepository
    from neura.db.repositories.project_integration_repo import (
        ProjectIntegrationRepository,
    )
    from neura.github.client import GitHubClient

logger = structlog.get_logger(__name__)

# GitHub events this processor knows how to handle.
_HANDLED_EVENTS = frozenset(
    {"pull_request", "issue_comment", "pull_request_review_comment", "pull_request_review"}
)


class GitHubWebhookProcessor:
    """Persist PR + comment cache updates triggered by GitHub webhooks."""

    def __init__(
        self,
        *,
        pr_repo: GitHubPRRepository,
        comment_repo: GitHubPRCommentRepository,
        project_integration_repo: ProjectIntegrationRepository,
        client: GitHubClient | None = None,
    ) -> None:
        self._pr_repo = pr_repo
        self._comment_repo = comment_repo
        self._project_integration_repo = project_integration_repo
        self._client = client

    async def process(self, event_type: str, payload: dict[str, Any]) -> None:
        """Dispatch a single GitHub webhook delivery to its handler.

        No-op when the event type isn't one we care about or the
        payload has no repository.

        For repos that *are* linked to one or more Neura projects via
        ``project_integrations``, we upsert one row per linked project
        (legacy behavior — preserves per-project rollups). For repos
        with no project link we upsert a single row with
        ``project_id=NULL`` so the org-wide ``/repos`` page can surface
        them. This is the fix for the silent-drop documented in
        NEURA-620: previously the processor returned early whenever
        ``list_projects_for_github_repo`` was empty.
        """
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

        # Single ``project_id=None`` write for unlinked repos so the
        # org-wide rollup includes them. Handlers iterate
        # ``effective_ids`` and treat ``None`` as a normal target.
        effective_ids: list[str | None] = list(project_ids) if project_ids else [None]

        owner, _, repo_name = repo_full_name.partition("/")
        if not owner or not repo_name:
            return

        try:
            if event_type == "pull_request":
                await self._handle_pull_request(payload, repo_full_name, effective_ids)
            elif event_type == "issue_comment":
                issue = payload.get("issue") or {}
                # Only PR-attached issue comments matter — the same event
                # type also fires for plain issues. ``issue.pull_request``
                # is a non-empty dict when the issue is actually a PR.
                if isinstance(issue, dict) and isinstance(issue.get("pull_request"), dict):
                    await self._handle_issue_comment(
                        payload, repo_full_name, effective_ids, owner, repo_name
                    )
            elif event_type == "pull_request_review_comment":
                await self._handle_review_comment(payload, repo_full_name, effective_ids)
            elif event_type == "pull_request_review":
                await self._handle_review(payload, repo_full_name, effective_ids)
        except Exception:  # noqa: BLE001 — webhook must never crash the caller
            logger.warning(
                "github.webhook_process_failed",
                event_type=event_type,
                repo=repo_full_name,
                exc_info=True,
            )

    # ------------------------------------------------------------------
    # Per-event handlers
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
        logger.info(
            "github.webhook_pr_cached",
            action=payload.get("action"),
            pr_number=pr_number,
            repo=repo_full_name,
            project_count=len(project_ids),
        )

    async def _handle_issue_comment(
        self,
        payload: dict[str, Any],
        repo_full_name: str,
        project_ids: list[str | None],
        owner: str,
        repo_name: str,
    ) -> None:
        """``issue_comment`` payload carries the issue ref but not the full PR.

        The ``issue`` object on the payload has the PR ``number`` and basic
        metadata, but not the additions/deletions/draft fields the cache
        needs. To honor Phase 1 risk #2 (parent PR must exist before we
        touch its comments) we fetch the full PR via the client when one
        is wired in; without a client we fall back to a thin upsert using
        the issue object so the row exists in some form.
        """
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
            if action == "dismissed":
                # GitHub flips the review state to DISMISSED — re-upsert
                # rather than delete so the audit trail survives.
                await self._comment_repo.upsert(
                    github_comment_id=review_id,
                    kind="review",
                    pr_id=pr_id,
                    **_map_review_fields(review),
                )
            else:
                await self._comment_repo.upsert(
                    github_comment_id=review_id,
                    kind="review",
                    pr_id=pr_id,
                    **_map_review_fields(review),
                )
            await self._pr_repo.recount(pr_id)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    async def _fetch_pr_or_none(
        self, owner: str, repo: str, pr_number: int
    ) -> dict[str, Any] | None:
        """Best-effort PR fetch — returns ``None`` when no client is wired
        or the call fails. Used by ``_handle_issue_comment`` to enrich the
        PR row beyond the minimal ``issue`` payload.
        """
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
