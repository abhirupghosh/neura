"""PR Comment Reviewer flow — end-to-end pipeline from webhook to GitHub response.

Handles pull_request_review_comment and issue_comment events on PRs.
Pipeline: webhook -> queue -> router -> flow -> worktree -> agent -> GitHub response.
"""

from __future__ import annotations

import time
from typing import Any

import structlog

from neura.agents.base import AgentResult
from neura.agents.lifecycle import AgentLifecycleManager
from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition, FlowResult
from neura.git.repo import RepoManager
from neura.git.worktree import WorktreeManager
from neura.github.client import GitHubClient
from neura.github.comments import (
    format_error_response,
    format_review_response,
    truncate_to_github_limit,
)
from neura.queue.manager import QueueManager

logger = structlog.get_logger(__name__)

# Default agent name to use for PR comment reviews
DEFAULT_AGENT_NAME = "pr-reviewer"


def _build_prompt(
    comment_body: str,
    diff: str,
    changed_files: list[dict[str, Any]],
) -> str:
    """Build the prompt to send to the review agent."""
    file_list = "\n".join(f"- {f.get('filename', 'unknown')}" for f in changed_files)
    return (
        "You are a code reviewer. A user has left a comment on a pull request and "
        "is requesting your review.\n\n"
        f"## Comment\n{comment_body}\n\n"
        f"## Changed Files\n{file_list}\n\n"
        f"## Diff\n```diff\n{diff}\n```\n\n"
        "Please provide a thorough review addressing the comment. "
        "Include specific suggestions for improvement if applicable."
    )


class PRCommentReviewerFlow(FlowDefinition):
    """Flow that reviews PR comments by spawning an agent and posting back to GitHub."""

    def __init__(
        self,
        github_client: GitHubClient | None = None,
        queue_manager: QueueManager | None = None,
        repo_manager: RepoManager | None = None,
        lifecycle_manager: AgentLifecycleManager | None = None,
        agent_name: str = DEFAULT_AGENT_NAME,
    ) -> None:
        self._github = github_client
        self._queue = queue_manager
        self._repo = repo_manager
        self._lifecycle = lifecycle_manager
        self._agent_name = agent_name

    @property
    def name(self) -> str:
        return "pr-comment-reviewer"

    @property
    def description(self) -> str:
        return "Reviews PR comments by spawning an agent and posting results back to GitHub"

    def matches(self, event: NormalizedEvent) -> bool:
        """Match pull_request_review_comment and issue_comment events on PRs."""
        if event.source != "github":
            return False
        if event.event_type == "pull_request_review_comment":
            return event.action == "created"
        if event.event_type == "issue_comment":
            # Only match issue_comments that are on PRs (have pull_request key)
            issue = event.payload.get("issue", {})
            return event.action == "created" and "pull_request" in issue
        return False

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        """Execute the full PR comment review pipeline."""
        start = time.monotonic()
        owner = event.repo_owner
        repo_name = event.repo_name
        repo_full = f"{owner}/{repo_name}"

        # Extract PR number and comment body from the payload
        pr_number = self._extract_pr_number(event)
        comment_body = self._extract_comment_body(event)

        if pr_number is None:
            return FlowResult(
                success=False,
                output="",
                duration_seconds=time.monotonic() - start,
                error="Could not determine PR number from event",
            )

        pr_key = f"{repo_full}#{pr_number}"
        logger.info("pr_comment_review.start", pr_key=pr_key)

        # Resolve dependencies from context or instance
        github = self._github or context.get("github_client")
        queue = self._queue or context.get("queue_manager")
        repo_mgr = self._repo or context.get("repo_manager")
        lifecycle = self._lifecycle or context.get("lifecycle_manager")

        if github is None and event.repo_owner:
            from neura.github.app_auth import resolve_github_client_for_repo

            github = await resolve_github_client_for_repo(event.repo_owner)

        if not github:
            return FlowResult(
                success=False,
                output="",
                duration_seconds=time.monotonic() - start,
                error="GitHubClient not available",
            )

        # Step 1: Acquire PR lock
        lock_acquired = False
        if queue:
            lock_acquired = await queue.acquire_pr_lock(pr_key)
            if not lock_acquired:
                logger.info("pr_comment_review.lock_busy", pr_key=pr_key)
                return FlowResult(
                    success=False,
                    output="",
                    duration_seconds=time.monotonic() - start,
                    error=f"PR {pr_key} is already being processed",
                )

        worktree_path = None
        worktree_mgr = None
        try:
            # Step 2: Get PR diff and changed files
            diff = await github.get_pr_diff(owner, repo_name, pr_number)
            changed_files = await github.get_pr_files(owner, repo_name, pr_number)

            # Step 3: Build prompt
            prompt = _build_prompt(
                comment_body=comment_body or "",
                diff=diff,
                changed_files=changed_files,
            )

            # Step 4: Set up worktree if repo_manager is available
            if repo_mgr:
                repo_url = context.get("repo_url", f"https://github.com/{repo_full}.git")
                bare_path = await repo_mgr.ensure_clone(repo_url)
                await repo_mgr.fetch_latest(repo_url)

                worktrees_path = context.get("worktrees_path", bare_path.parent / "worktrees")
                worktree_mgr = WorktreeManager(bare_path, worktrees_path)

                pr_branch = self._extract_pr_branch(event)
                wt_result = await worktree_mgr.create_worktree(pr_branch)
                worktree_path = wt_result["worktree_path"]
                logger.info("pr_comment_review.worktree_created", path=str(worktree_path))

            # Step 5: Spawn agent
            agent_result: AgentResult | None = None
            if lifecycle:
                working_dir = worktree_path or context.get("working_dir")
                if working_dir:
                    _, agent_result = await lifecycle.spawn(
                        self._agent_name,
                        prompt,
                        working_dir,
                    )
                    logger.info(
                        "pr_comment_review.agent_done",
                        success=agent_result.success,
                        duration=agent_result.duration_seconds,
                    )

            # Step 6: Format and post response
            if agent_result and agent_result.success:
                body = format_review_response(agent_result.output, [])
            elif agent_result:
                error_msg = agent_result.error or "Agent failed without error details"
                body = format_error_response(error_msg)
            else:
                # No lifecycle manager — just post the prompt as context
                body = format_review_response(
                    "Review pipeline completed but no agent backend was configured.", []
                )

            body = truncate_to_github_limit(body)
            await github.post_issue_comment(owner, repo_name, pr_number, body)

            elapsed = time.monotonic() - start
            logger.info("pr_comment_review.complete", pr_key=pr_key, duration=elapsed)

            success = agent_result.success if agent_result else True
            return FlowResult(
                success=success,
                output=body,
                duration_seconds=elapsed,
                error=agent_result.error if agent_result and not agent_result.success else None,
            )

        except Exception as exc:
            elapsed = time.monotonic() - start
            error_msg = f"PR comment review failed: {exc}"
            logger.error("pr_comment_review.error", pr_key=pr_key, error=str(exc))

            # Post error comment to GitHub
            try:
                error_body = format_error_response(str(exc))
                error_body = truncate_to_github_limit(error_body)
                await github.post_issue_comment(owner, repo_name, pr_number, error_body)
            except Exception as post_err:
                logger.error("pr_comment_review.error_post_failed", error=str(post_err))

            return FlowResult(
                success=False,
                output="",
                duration_seconds=elapsed,
                error=error_msg,
            )

        finally:
            # Clean up worktree
            if worktree_path and worktree_mgr:
                try:
                    await worktree_mgr.remove_worktree(worktree_path)
                    logger.info("pr_comment_review.worktree_removed", path=str(worktree_path))
                except Exception as cleanup_err:
                    logger.warning(
                        "pr_comment_review.worktree_cleanup_failed", error=str(cleanup_err)
                    )

            # Release PR lock
            if queue and lock_acquired:
                await queue.release_pr_lock(pr_key)
                logger.info("pr_comment_review.lock_released", pr_key=pr_key)

    @staticmethod
    def _extract_pr_number(event: NormalizedEvent) -> int | None:
        """Extract PR number from the event, checking the top-level field first."""
        if event.pr_number is not None:
            return event.pr_number
        payload = event.payload
        if event.event_type == "pull_request_review_comment":
            return payload.get("pull_request", {}).get("number")
        if event.event_type == "issue_comment":
            return payload.get("issue", {}).get("number")
        return None

    @staticmethod
    def _extract_comment_body(event: NormalizedEvent) -> str | None:
        """Extract comment body from the event payload."""
        return event.payload.get("comment", {}).get("body")

    @staticmethod
    def _extract_pr_branch(event: NormalizedEvent) -> str:
        """Extract the PR head branch name from the event payload."""
        payload = event.payload
        if event.event_type == "pull_request_review_comment":
            return payload.get("pull_request", {}).get("head", {}).get("ref", "main")
        if event.event_type == "issue_comment":
            # issue_comment payloads don't include full PR head info,
            # fall back to a generated branch name
            return f"pr-{payload.get('issue', {}).get('number', 0)}"
        return "main"
