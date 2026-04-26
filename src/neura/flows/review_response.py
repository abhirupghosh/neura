"""ReviewResponseFlow -- handles GitHub PR review comments and drives fix iterations.

When a reviewer leaves comments on a Neura-created PR, this flow:
1. Looks up the active coding session associated with the PR.
2. Parses reviewer comment intent (request changes, approve, comment).
3. Sends a follow-up prompt to the coding agent via the provider.
4. Pushes fixes and replies to the GitHub review comment.
5. Supports multiple review rounds until the reviewer approves.

NEURA-288, NEURA-289, NEURA-343
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

import structlog

from neura.flows.base import FlowDefinition, FlowResult, NormalizedEvent
from neura.github.comments import format_error_response, truncate_to_github_limit
from neura.memory.loader import load_memory
from neura.memory.writeback import update_issue_scratchpad, write_run_journal
from neura.projects.context import ProjectContext, load_project_context
from neura.tools.gate import GatedToolExecutor, ProjectToolGate

# Type alias for the project context loader callable
ProjectContextLoader = Callable[..., Coroutine[Any, Any, ProjectContext]]

logger = structlog.get_logger(__name__)

# Background tasks set — prevent garbage collection of fire-and-forget tasks
_background_tasks: set[asyncio.Task[None]] = set()

# Agent definition name used for review-response tasks
DEFAULT_REVIEW_AGENT = "coder"

# Patterns that signal reviewer wants changes
_CHANGE_REQUEST_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\bplease\s+(fix|change|update|refactor|rename|move)\b", re.IGNORECASE),
    re.compile(r"\bshould\s+(be|use|have|return)\b", re.IGNORECASE),
    re.compile(r"\bnit\b", re.IGNORECASE),
    re.compile(r"\btodo\b", re.IGNORECASE),
    re.compile(r"\bcan\s+you\b", re.IGNORECASE),
]

# Review states from GitHub
REVIEW_STATE_CHANGES_REQUESTED = "changes_requested"
REVIEW_STATE_APPROVED = "approved"
REVIEW_STATE_COMMENTED = "commented"


def parse_review_intent(comment_body: str, review_state: str = "") -> str:
    """Determine the reviewer's intent from the comment body and review state.

    Returns one of: "fix", "acknowledge", "question", "approve".
    """
    if review_state.lower() == REVIEW_STATE_APPROVED:
        return "approve"

    if review_state.lower() == REVIEW_STATE_CHANGES_REQUESTED:
        return "fix"

    body_lower = comment_body.lower().strip()

    if not body_lower:
        return "acknowledge"

    # Check for explicit approval language
    if re.search(r"\b(lgtm|looks\s+good|approved?|ship\s+it)\b", body_lower):
        return "approve"

    # Check for change-request patterns
    for pattern in _CHANGE_REQUEST_PATTERNS:
        if pattern.search(body_lower):
            return "fix"

    # Check for questions
    if "?" in body_lower:
        return "question"

    return "acknowledge"


def _build_fix_prompt(
    comment_body: str,
    file_path: str,
    diff_hunk: str,
    repo_full: str,
    review_round: int,
) -> str:
    """Build the prompt to send to the agent for applying reviewer feedback."""
    return (
        f"You are working on a pull request in `{repo_full}`. "
        f"This is review round {review_round}.\n\n"
        "A reviewer has requested changes. Please address the following feedback:\n\n"
        f"## Reviewer Comment\n{comment_body}\n\n"
        f"## File\n`{file_path}`\n\n"
        f"## Relevant Diff\n```diff\n{diff_hunk}\n```\n\n"
        "Requirements:\n"
        "- Address the reviewer's feedback precisely.\n"
        "- Do not introduce unrelated changes.\n"
        "- Commit your changes with a clear message referencing the review."
    )


class ReviewResponseFlow(FlowDefinition):
    """Flow that handles PR review comments and drives fix iterations."""

    def __init__(
        self,
        github_client: Any | None = None,
        slack_client: Any | None = None,
        lifecycle_manager: Any | None = None,
        repo_manager: Any | None = None,
        agent_name: str = DEFAULT_REVIEW_AGENT,
        project_context_loader: ProjectContextLoader | None = None,
        tool_executor: Any | None = None,
    ) -> None:
        self._github = github_client
        self._slack = slack_client
        self._lifecycle = lifecycle_manager
        self._repo = repo_manager
        self._agent_name = agent_name
        self._project_context_loader = project_context_loader or load_project_context
        self._tool_executor = tool_executor
        # Track review rounds per PR key (guarded by _rounds_lock)
        self._review_rounds: dict[str, int] = {}
        self._rounds_lock = asyncio.Lock()

    @property
    def name(self) -> str:
        return "review-response"

    @property
    def description(self) -> str:
        return "Handles PR review comments and drives automated fix iterations"

    def matches(self, event: NormalizedEvent) -> bool:
        """Match GitHub pull_request_review and pull_request_review_comment events."""
        if event.source != "github":
            return False

        if event.event_type == "pull_request_review":
            return event.action == "submitted"

        if event.event_type == "pull_request_review_comment":
            return event.action == "created"

        return False

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        """Execute the review-response pipeline."""
        start = time.monotonic()

        github = self._github or context.get("github_client")
        slack = self._slack or context.get("slack_client")
        lifecycle = self._lifecycle or context.get("lifecycle_manager")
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
        comment_body = self._extract_comment_body(event)
        review_state = self._extract_review_state(event)
        comment_id = self._extract_comment_id(event)
        file_path = event.payload.get("comment", {}).get("path", "")
        diff_hunk = event.payload.get("comment", {}).get("diff_hunk", "")

        intent = parse_review_intent(comment_body or "", review_state)

        logger.info(
            "review_response.start",
            pr_key=pr_key,
            intent=intent,
            review_state=review_state,
        )

        if not github:
            return FlowResult(
                success=False,
                output="",
                duration_seconds=time.monotonic() - start,
                error="GitHubClient not available",
            )

        # Handle approval: just acknowledge
        if intent == "approve":
            logger.info("review_response.approved", pr_key=pr_key)
            async with self._rounds_lock:
                self._review_rounds.pop(pr_key, None)

            slack_channel = context.get("slack_channel", "")
            if slack and slack_channel:
                await _safe_slack_post(
                    slack,
                    slack_channel,
                    f"PR {pr_key} has been approved by reviewer.",
                    None,
                )

            return FlowResult(
                success=True,
                output="Review approved",
                duration_seconds=time.monotonic() - start,
            )

        # Handle question: post a clarifying reply
        if intent == "question":
            if github and comment_id:
                reply = (
                    "Thanks for the question! I'll look into this and respond "
                    "with the relevant context."
                )
                await github.reply_to_review_comment(
                    owner,
                    repo_name,
                    pr_number,
                    comment_id,
                    reply,
                )
            return FlowResult(
                success=True,
                output="Replied to reviewer question",
                duration_seconds=time.monotonic() - start,
            )

        # Handle acknowledgement (no action needed)
        if intent == "acknowledge":
            return FlowResult(
                success=True,
                output="Comment acknowledged",
                duration_seconds=time.monotonic() - start,
            )

        # intent == "fix": drive a fix iteration
        async with self._rounds_lock:
            review_round = self._review_rounds.get(pr_key, 0) + 1
            self._review_rounds[pr_key] = review_round

        worktree_path = None
        worktree_mgr = None
        try:
            # Step 1: Set up worktree
            pr_branch = self._extract_pr_branch(event)
            if repo_mgr:
                from neura.git.worktree import WorktreeManager

                repo_url = context.get("repo_url", f"https://github.com/{repo_full}.git")
                bare_path = await repo_mgr.ensure_clone(repo_url)
                await repo_mgr.fetch_latest(repo_url)

                worktrees_path = context.get("worktrees_path", bare_path.parent / "worktrees")
                worktree_mgr = WorktreeManager(bare_path, worktrees_path)
                wt_result = await worktree_mgr.create_worktree(pr_branch)
                worktree_path = wt_result["worktree_path"]

            # Step 2: Project scoping (opt-in via project_id)
            project_id = context.get("project_id") or event.payload.get("project_id")
            project_context = None
            memory = None
            active_tool_executor = self._tool_executor

            if project_id:
                # 2a: Load project context
                try:
                    workspace = worktree_path or context.get("workspace_path")
                    workspace_p = (
                        Path(workspace)
                        if workspace and not isinstance(workspace, Path)
                        else workspace
                    )
                    project_context = await self._project_context_loader(
                        project_id,
                        context.get("db_pool"),
                        workspace_p,
                    )
                    logger.info(
                        "review_response.project_context_loaded",
                        project_id=project_id,
                    )
                except Exception as exc:
                    logger.warning(
                        "review_response.project_context_failed",
                        project_id=project_id,
                        error=str(exc),
                    )

                # 2b: Load cascading memory
                if project_context:
                    issue_id = event.issue_id or event.payload.get("issue_id", "")
                    try:
                        memory = await load_memory(
                            issue_id=issue_id,
                            project_context=project_context,
                            tool_executor=active_tool_executor,
                            page_registry=context.get("page_registry"),
                        )
                    except Exception as exc:
                        logger.warning(
                            "review_response.memory_load_failed",
                            error=str(exc),
                        )

                # 2c: Wrap tool executor with gate
                if project_context and active_tool_executor:
                    gate = ProjectToolGate(project_context)
                    active_tool_executor = GatedToolExecutor(active_tool_executor, gate)
                    logger.info(
                        "review_response.tool_gate_applied",
                        project_id=project_id,
                    )

            # Step 3: Build prompt and run agent
            prompt = _build_fix_prompt(
                comment_body=comment_body or "",
                file_path=file_path,
                diff_hunk=diff_hunk,
                repo_full=repo_full,
                review_round=review_round,
            )

            # Inject memory context into the prompt if available
            if memory and not memory.is_empty:
                memory_context = memory.to_prompt_context()
                prompt = f"{prompt}\n\n## Project Context\n{memory_context}"

            agent_result = None
            if lifecycle:
                working_dir = worktree_path or context.get("working_dir")
                if working_dir:
                    _, agent_result = await lifecycle.spawn(
                        self._agent_name,
                        prompt,
                        working_dir,
                    )
                    logger.info(
                        "review_response.agent_done",
                        success=agent_result.success if agent_result else False,
                        review_round=review_round,
                    )

            # Step 3a: Fire-and-forget write-back after agent completion
            if project_id and project_context and active_tool_executor:
                issue_id = event.issue_id or event.payload.get("issue_id", "")
                run_context_data = {
                    "project_id": project_id,
                    "pr_key": pr_key,
                    "review_round": review_round,
                    "repo": repo_full,
                    "success": agent_result.success if agent_result else True,
                }
                task = asyncio.create_task(
                    _safe_writeback(
                        run_context=run_context_data,
                        issue_id=issue_id,
                        tool_executor=active_tool_executor,
                        project_context=project_context,
                        agent_output=agent_result.output if agent_result else "",
                    )
                )
                _background_tasks.add(task)
                task.add_done_callback(_background_tasks.discard)

            # Step 4: Reply to the review comment on GitHub
            if agent_result and agent_result.success:
                reply_body = (
                    f"Applied fix (round {review_round}).\n\nChanges pushed to `{pr_branch}`."
                )
            elif agent_result:
                error_detail = agent_result.error or "Agent could not apply the fix"
                reply_body = format_error_response(error_detail)
            else:
                reply_body = (
                    f"Acknowledged review feedback (round {review_round}). "
                    "No agent backend configured to apply fixes automatically."
                )

            reply_body = truncate_to_github_limit(reply_body)

            if comment_id:
                await github.reply_to_review_comment(
                    owner,
                    repo_name,
                    pr_number,
                    comment_id,
                    reply_body,
                )
            else:
                await github.post_issue_comment(
                    owner,
                    repo_name,
                    pr_number,
                    reply_body,
                )

            # Step 5: Notify Slack
            slack_channel = context.get("slack_channel", "")
            if slack and slack_channel:
                await _safe_slack_post(
                    slack,
                    slack_channel,
                    f"Review round {review_round} for {pr_key}: fix applied.",
                    None,
                )

            elapsed = time.monotonic() - start
            success = agent_result.success if agent_result else True
            logger.info(
                "review_response.complete",
                pr_key=pr_key,
                review_round=review_round,
                duration=elapsed,
            )
            return FlowResult(
                success=success,
                output=reply_body,
                duration_seconds=elapsed,
                error=agent_result.error if agent_result and not agent_result.success else None,
            )

        except Exception as exc:
            elapsed = time.monotonic() - start
            error_msg = f"Review response failed: {exc}"
            logger.error("review_response.error", pr_key=pr_key, error=str(exc))

            try:
                error_body = format_error_response(str(exc))
                error_body = truncate_to_github_limit(error_body)
                await github.post_issue_comment(owner, repo_name, pr_number, error_body)
            except Exception as post_err:
                logger.error("review_response.error_post_failed", error=str(post_err))

            return FlowResult(
                success=False,
                output="",
                duration_seconds=elapsed,
                error=error_msg,
            )

        finally:
            if worktree_path and worktree_mgr:
                try:
                    await worktree_mgr.remove_worktree(worktree_path)
                except Exception as cleanup_err:
                    logger.warning(
                        "review_response.worktree_cleanup_failed",
                        error=str(cleanup_err),
                    )

    async def get_review_round(self, pr_key: str) -> int:
        """Return the current review round for a given PR key."""
        async with self._rounds_lock:
            return self._review_rounds.get(pr_key, 0)

    # -----------------------------------------------------------------
    # Payload extraction helpers
    # -----------------------------------------------------------------

    @staticmethod
    def _extract_pr_number(event: NormalizedEvent) -> int | None:
        # Prefer the top-level NormalizedEvent.pr_number when set.
        if event.pr_number is not None:
            return event.pr_number
        payload = event.payload
        if event.event_type == "pull_request_review":
            return payload.get("pull_request", {}).get("number")
        if event.event_type == "pull_request_review_comment":
            return payload.get("pull_request", {}).get("number")
        return None

    @staticmethod
    def _extract_comment_body(event: NormalizedEvent) -> str | None:
        payload = event.payload
        if event.event_type == "pull_request_review":
            return payload.get("review", {}).get("body")
        return payload.get("comment", {}).get("body")

    @staticmethod
    def _extract_review_state(event: NormalizedEvent) -> str:
        if event.event_type == "pull_request_review":
            return event.payload.get("review", {}).get("state", "")
        return ""

    @staticmethod
    def _extract_comment_id(event: NormalizedEvent) -> int | None:
        comment = event.payload.get("comment", {})
        return comment.get("id")

    @staticmethod
    def _extract_pr_branch(event: NormalizedEvent) -> str:
        return event.payload.get("pull_request", {}).get("head", {}).get("ref", "main")


async def _safe_slack_post(slack: Any, channel: str, text: str, thread_ts: str | None) -> None:
    """Post to Slack, swallowing errors so the main flow is not interrupted."""
    try:
        await slack.post_message(channel=channel, text=text, thread_ts=thread_ts)
    except Exception as exc:
        logger.warning("review_response.slack_post_failed", error=str(exc))


async def _safe_writeback(
    run_context: dict[str, Any],
    issue_id: str,
    tool_executor: Any | None,
    project_context: ProjectContext,
    agent_output: str,
) -> None:
    """Fire-and-forget write-back -- never raises."""
    journal_page = project_context.get_page_id("Run Journal") or project_context.notion_root_page_id
    scratchpad_page = (
        project_context.get_page_id("Issue Scratchpads") or project_context.notion_root_page_id
    )

    try:
        await write_run_journal(
            run_context=run_context,
            tool_executor=tool_executor,
            journal_page_id=journal_page,
        )
    except Exception as exc:
        logger.warning("review_response.writeback_journal_failed", error=str(exc))

    try:
        await update_issue_scratchpad(
            issue_id=issue_id,
            notes=agent_output,
            tool_executor=tool_executor,
            scratchpad_page_id=scratchpad_page,
        )
    except Exception as exc:
        logger.warning("review_response.writeback_scratchpad_failed", error=str(exc))
