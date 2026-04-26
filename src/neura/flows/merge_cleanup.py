"""MergeCleanupFlow -- merges approved PRs and cleans up resources.

Triggered when PR checks pass and reviews are approved. Performs safety
validations, merges the PR, cleans up worktrees, and posts completion
to Slack.

NEURA-290
"""

from __future__ import annotations

import time
from typing import Any

import structlog

from neura.flows.base import FlowDefinition, FlowResult, NormalizedEvent

logger = structlog.get_logger(__name__)

# Branches that must never be merged *from* (i.e. used as the PR head).
PROTECTED_BRANCHES = frozenset({"main", "master", "staging", "production"})

# CI states that we consider "passing".
PASSING_CI_STATES = frozenset({"success"})

# Review states that count as approval.
APPROVED_REVIEW_STATE = "APPROVED"


class MergeCleanupFlow(FlowDefinition):
    """Flow that merges an approved PR and tears down associated resources."""

    def __init__(
        self,
        github_client: Any | None = None,
        slack_client: Any | None = None,
        repo_manager: Any | None = None,
    ) -> None:
        self._github = github_client
        self._slack = slack_client
        self._repo = repo_manager

    @property
    def name(self) -> str:
        return "merge-cleanup"

    @property
    def description(self) -> str:
        return "Merges approved PRs whose CI checks pass, then cleans up worktrees"

    def matches(self, event: NormalizedEvent) -> bool:
        """Match check_suite/check_run completed events and pull_request_review approved."""
        if event.source != "github":
            return False

        # CI completed
        if event.event_type in ("check_suite", "check_run"):
            return event.action == "completed"

        # Review submitted (we only care about approvals)
        if event.event_type == "pull_request_review":
            review_state = event.payload.get("review", {}).get("state", "")
            return event.action == "submitted" and review_state.lower() == "approved"

        return False

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        """Execute the merge-cleanup pipeline."""
        start = time.monotonic()

        github = self._github or context.get("github_client")
        slack = self._slack or context.get("slack_client")
        repo_mgr = self._repo or context.get("repo_manager")

        owner = event.repo_owner
        repo_name = event.repo_name
        repo_full = f"{owner}/{repo_name}"

        if github is None and owner:
            from neura.github.app_auth import resolve_github_client_for_repo

            github = await resolve_github_client_for_repo(owner)

        pr_number = self._extract_pr_number(event)
        if pr_number is None:
            return FlowResult(
                success=False,
                output="",
                duration_seconds=time.monotonic() - start,
                error="Could not determine PR number from event",
            )

        pr_key = f"{repo_full}#{pr_number}"
        logger.info("merge_cleanup.start", pr_key=pr_key)

        if not github:
            return FlowResult(
                success=False,
                output="",
                duration_seconds=time.monotonic() - start,
                error="GitHubClient not available",
            )

        try:
            # Step 1: Get PR status
            pr_data = await github.get_pr_status(owner, repo_name, pr_number)
            pr_state = pr_data.get("state", "")
            head_branch = pr_data.get("head", {}).get("ref", "")
            head_sha = pr_data.get("head", {}).get("sha", "")
            base_branch = pr_data.get("base", {}).get("ref", "")
            mergeable = pr_data.get("mergeable")

            # Safety: PR must be open
            if pr_state != "open":
                logger.info("merge_cleanup.skip_not_open", pr_key=pr_key, state=pr_state)
                return FlowResult(
                    success=True,
                    output=f"PR {pr_key} is not open (state={pr_state}), skipping",
                    duration_seconds=time.monotonic() - start,
                )

            # Safety: head branch must not be protected
            if head_branch in PROTECTED_BRANCHES:
                error_msg = (
                    f"Refusing to merge PR {pr_key}: head branch '{head_branch}' is protected"
                )
                logger.warning("merge_cleanup.protected_branch", pr_key=pr_key, branch=head_branch)
                return FlowResult(
                    success=False,
                    output="",
                    duration_seconds=time.monotonic() - start,
                    error=error_msg,
                )

            # Safety: check GitHub's mergeable flag
            if mergeable is False:
                return FlowResult(
                    success=False,
                    output="",
                    duration_seconds=time.monotonic() - start,
                    error=f"PR {pr_key} has merge conflicts",
                )

            # Step 2: Verify CI status is passing
            if head_sha:
                combined = await github.get_combined_status(owner, repo_name, head_sha)
                ci_state = combined.get("state", "")
                if ci_state not in PASSING_CI_STATES:
                    logger.info(
                        "merge_cleanup.ci_not_passing",
                        pr_key=pr_key,
                        ci_state=ci_state,
                    )
                    return FlowResult(
                        success=False,
                        output="",
                        duration_seconds=time.monotonic() - start,
                        error=f"CI status is '{ci_state}', not passing",
                    )

            # Step 3: Verify at least one approved review
            reviews = await github.get_pr_reviews(owner, repo_name, pr_number)
            has_approval = any(r.get("state", "").upper() == APPROVED_REVIEW_STATE for r in reviews)
            if not has_approval:
                logger.info("merge_cleanup.no_approval", pr_key=pr_key)
                return FlowResult(
                    success=False,
                    output="",
                    duration_seconds=time.monotonic() - start,
                    error=f"PR {pr_key} does not have an approved review",
                )

            # Step 4: Merge the PR
            merge_result = await github.merge_pull_request(
                owner,
                repo_name,
                pr_number,
                merge_method="squash",
            )
            merged = merge_result.get("merged", False)
            if not merged:
                merge_msg = merge_result.get("message", "Unknown merge failure")
                return FlowResult(
                    success=False,
                    output="",
                    duration_seconds=time.monotonic() - start,
                    error=f"Merge failed: {merge_msg}",
                )

            logger.info("merge_cleanup.merged", pr_key=pr_key)

            # Step 5: Clean up worktree (if repo_manager is available)
            if repo_mgr:
                try:
                    from neura.git.worktree import WorktreeManager

                    repo_url = context.get("repo_url", f"https://github.com/{repo_full}.git")
                    bare_path = await repo_mgr.ensure_clone(repo_url)
                    worktrees_path = context.get("worktrees_path", bare_path.parent / "worktrees")
                    worktree_mgr = WorktreeManager(bare_path, worktrees_path)
                    pruned = await worktree_mgr.cleanup_stale()
                    logger.info("merge_cleanup.worktrees_pruned", count=pruned)
                except Exception as wt_err:
                    logger.warning("merge_cleanup.worktree_cleanup_failed", error=str(wt_err))

            # Step 6: Post completion to Slack
            slack_channel = context.get("slack_channel", "")
            if slack and slack_channel:
                pr_url = pr_data.get("html_url", "")
                await _safe_slack_post(
                    slack,
                    slack_channel,
                    (
                        f"PR merged and cleaned up: "
                        f"<{pr_url}|{pr_key}> (`{head_branch}` -> `{base_branch}`)"
                    ),
                    None,
                )

            elapsed = time.monotonic() - start
            logger.info("merge_cleanup.complete", pr_key=pr_key, duration=elapsed)
            return FlowResult(
                success=True,
                output=f"PR {pr_key} merged successfully",
                duration_seconds=elapsed,
            )

        except Exception as exc:
            elapsed = time.monotonic() - start
            error_msg = f"Merge cleanup failed: {exc}"
            logger.error("merge_cleanup.error", pr_key=pr_key, error=str(exc))
            return FlowResult(
                success=False,
                output="",
                duration_seconds=elapsed,
                error=error_msg,
            )

    # -----------------------------------------------------------------
    # Payload extraction
    # -----------------------------------------------------------------

    @staticmethod
    def _extract_pr_number(event: NormalizedEvent) -> int | None:
        payload = event.payload

        # pull_request_review events
        if event.event_type == "pull_request_review":
            return payload.get("pull_request", {}).get("number")

        # check_suite events carry pull_requests list
        if event.event_type == "check_suite":
            prs = payload.get("check_suite", {}).get("pull_requests", [])
            if prs:
                return prs[0].get("number")

        # check_run events also carry pull_requests
        if event.event_type == "check_run":
            prs = payload.get("check_run", {}).get("pull_requests", [])
            if prs:
                return prs[0].get("number")

        return None


async def _safe_slack_post(slack: Any, channel: str, text: str, thread_ts: str | None) -> None:
    """Post to Slack, swallowing errors so the merge flow is not interrupted."""
    try:
        await slack.post_message(channel=channel, text=text, thread_ts=thread_ts)
    except Exception as exc:
        logger.warning("merge_cleanup.slack_post_failed", error=str(exc))
