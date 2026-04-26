"""CodingTaskFlow -- end-to-end pipeline from task trigger to PR creation.

Pipeline: receive trigger (Slack mention or Linear webhook) -> determine task
from event -> lookup repo config -> select provider -> start coding session
-> push -> create PR -> post Slack update.

NEURA-287, NEURA-343
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

import structlog

from neura.flows.base import FlowDefinition, FlowResult, NormalizedEvent
from neura.memory.loader import load_memory
from neura.memory.writeback import update_issue_scratchpad, write_run_journal
from neura.projects.context import ProjectContext, load_project_context
from neura.tools.gate import GatedToolExecutor, ProjectToolGate

# Type alias for the project context loader callable
ProjectContextLoader = Callable[..., Coroutine[Any, Any, ProjectContext]]

logger = structlog.get_logger(__name__)

# Background tasks set — prevent garbage collection of fire-and-forget tasks
_background_tasks: set[asyncio.Task[None]] = set()

# Agent definition name used for coding tasks
DEFAULT_CODING_AGENT = "coder"

# Protected branches that should never be used as head
PROTECTED_BRANCHES = frozenset({"main", "master", "staging", "production"})


def _generate_branch_name(task_id: str) -> str:
    """Generate a unique branch name for the coding task."""
    short_id = uuid.uuid4().hex[:8]
    safe_id = task_id.replace(" ", "-").lower()[:40]
    return f"neura/{safe_id}-{short_id}"


def _extract_task_description(event: NormalizedEvent) -> str:
    """Extract a human-readable task description from the event payload."""
    payload = event.payload

    if event.source == "slack":
        return payload.get("text", "").strip()

    if event.source == "linear":
        # The Linear adapter flattens data into payload, but raw webhooks
        # may nest it under a "data" key.  Check both paths.
        data = payload.get("data", payload) if isinstance(payload.get("data"), dict) else payload
        title = data.get("title", "") or payload.get("title", "")
        description = data.get("description", "") or payload.get("description", "")
        return f"{title}\n\n{description}".strip()

    # Generic fallback
    return payload.get("title", "") or payload.get("body", "") or str(payload)


def _build_coding_prompt(task_description: str, repo_full: str) -> str:
    """Build the prompt sent to the coding agent."""
    return (
        "You are a software engineer working on the repository "
        f"`{repo_full}`. Complete the following task:\n\n"
        f"## Task\n{task_description}\n\n"
        "Requirements:\n"
        "- Write clean, well-tested code.\n"
        "- Follow existing project conventions.\n"
        "- Include docstrings and type hints.\n"
        "- Commit your changes with a clear commit message."
    )


class CodingTaskFlow(FlowDefinition):
    """Flow that receives a coding task, spawns an agent, and opens a PR."""

    def __init__(
        self,
        github_client: Any | None = None,
        slack_client: Any | None = None,
        lifecycle_manager: Any | None = None,
        repo_manager: Any | None = None,
        agent_name: str = DEFAULT_CODING_AGENT,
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

    @property
    def name(self) -> str:
        return "coding-task"

    @property
    def description(self) -> str:
        return (
            "Receives a coding task trigger, spawns an agent to implement it, "
            "pushes changes, and creates a pull request"
        )

    def matches(self, event: NormalizedEvent) -> bool:
        """Match Slack mentions with coding intent or Linear issue assignments."""
        if event.source == "slack" and event.event_type == "app_mention":
            text = event.payload.get("text", "").lower()
            coding_keywords = ("implement", "build", "create", "fix", "code", "write", "add")
            return any(kw in text for kw in coding_keywords)

        if event.source == "linear" and event.event_type == "issue":
            return event.action in ("created", "updated")

        return False

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        """Execute the full coding-task pipeline."""
        start = time.monotonic()

        # Resolve dependencies from init args or context dict
        github = self._github or context.get("github_client")
        slack = self._slack or context.get("slack_client")
        lifecycle = self._lifecycle or context.get("lifecycle_manager")
        repo_mgr = self._repo or context.get("repo_manager")

        owner = event.repo_owner or context.get("repo_owner", "")
        repo_name = event.repo_name or context.get("repo_name", "")
        repo_full = f"{owner}/{repo_name}"

        if github is None and owner:
            from neura.github.app_auth import resolve_github_client_for_repo

            github = await resolve_github_client_for_repo(owner)

        task_description = _extract_task_description(event)
        task_id = event.payload.get("task_id", uuid.uuid4().hex[:12])
        branch_name = _generate_branch_name(task_id)

        slack_channel = event.payload.get("channel", context.get("slack_channel", ""))
        thread_ts = event.payload.get("thread_ts")

        logger.info(
            "coding_task.start",
            repo=repo_full,
            branch=branch_name,
            task_id=task_id,
        )

        # Post initial status to Slack
        if slack and slack_channel:
            try:
                await slack.post_message(
                    channel=slack_channel,
                    text=f"Starting coding task on `{repo_full}`...\nBranch: `{branch_name}`",
                    thread_ts=thread_ts,
                )
            except Exception as exc:
                logger.warning("coding_task.slack_status_failed", error=str(exc))

        if not github:
            return FlowResult(
                success=False,
                output="",
                duration_seconds=time.monotonic() - start,
                error="GitHubClient not available",
            )

        worktree_path = None
        worktree_mgr = None
        try:
            # Step 1: Set up worktree
            if repo_mgr:
                from neura.git.worktree import WorktreeManager

                repo_url = context.get("repo_url", f"https://github.com/{repo_full}.git")
                bare_path = await repo_mgr.ensure_clone(repo_url)
                await repo_mgr.fetch_latest(repo_url)

                worktrees_path = context.get("worktrees_path", bare_path.parent / "worktrees")
                worktree_mgr = WorktreeManager(bare_path, worktrees_path)
                wt_result = await worktree_mgr.create_worktree(branch_name)
                worktree_path = wt_result["worktree_path"]
                logger.info("coding_task.worktree_created", path=str(worktree_path))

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
                        "coding_task.project_context_loaded",
                        project_id=project_id,
                    )
                except Exception as exc:
                    logger.warning(
                        "coding_task.project_context_failed",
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
                            "coding_task.memory_load_failed",
                            error=str(exc),
                        )

                # 2c: Wrap tool executor with gate
                if project_context and active_tool_executor:
                    gate = ProjectToolGate(project_context)
                    active_tool_executor = GatedToolExecutor(active_tool_executor, gate)
                    logger.info("coding_task.tool_gate_applied", project_id=project_id)

            # Step 3: Build prompt and spawn agent
            prompt = _build_coding_prompt(task_description, repo_full)

            # Inject memory context into the prompt if available
            if memory and not memory.is_empty:
                memory_context = memory.to_prompt_context()
                prompt = f"{prompt}\n\n## Project Context\n{memory_context}"

            # Resolve the triggering user's Linear token for MCP injection
            linear_token: str | None = None
            slack_user_id = event.payload.get("user", "")
            if slack_user_id:
                try:
                    from neura.auth.resolve_user import resolve_neura_user_id

                    neura_user_id = await resolve_neura_user_id(
                        slack_user_id=slack_user_id,
                        user_slack_tokens_repo=context.get("user_slack_tokens_repo"),
                    )
                    token_mgr = context.get("linear_token_manager")
                    if neura_user_id and token_mgr:
                        linear_token = await token_mgr.get_valid_token(neura_user_id)
                except Exception:
                    pass  # Fall back to workspace/env token

            agent_result = None
            if lifecycle:
                working_dir = worktree_path or context.get("working_dir")
                if working_dir:
                    _, agent_result = await lifecycle.spawn(
                        self._agent_name,
                        prompt,
                        working_dir,
                        linear_token=linear_token,
                    )
                    logger.info(
                        "coding_task.agent_done",
                        success=agent_result.success if agent_result else False,
                        duration=agent_result.duration_seconds if agent_result else 0,
                    )

            # Step 3a: Fire-and-forget write-back after agent completion
            if project_id and project_context and active_tool_executor:
                issue_id = event.issue_id or event.payload.get("issue_id", "")
                run_context = {
                    "project_id": project_id,
                    "task_id": task_id,
                    "branch": branch_name,
                    "repo": repo_full,
                    "success": agent_result.success if agent_result else True,
                }
                task = asyncio.create_task(
                    _safe_writeback(
                        run_context=run_context,
                        issue_id=issue_id,
                        tool_executor=active_tool_executor,
                        project_context=project_context,
                        agent_output=agent_result.output if agent_result else "",
                    )
                )
                _background_tasks.add(task)
                task.add_done_callback(_background_tasks.discard)

            if agent_result and not agent_result.success:
                error_msg = agent_result.error or "Agent failed to complete the coding task"
                if slack and slack_channel:
                    await _safe_slack_post(
                        slack,
                        slack_channel,
                        f"Coding task failed: {error_msg}",
                        thread_ts,
                    )
                return FlowResult(
                    success=False,
                    output=agent_result.output,
                    duration_seconds=time.monotonic() - start,
                    error=error_msg,
                )

            # Step 4: Create pull request
            default_base = context.get("default_branch", "main")
            pr_body = (
                f"## Automated PR\n\n"
                f"**Task:** {task_description[:500]}\n\n"
                f"**Agent:** `{self._agent_name}`\n\n"
                f"---\n_Created by Neura_"
            )
            pr_title = f"[Neura] {task_description[:80]}"

            pr_data = await github.create_pull_request(
                owner=owner,
                repo=repo_name,
                title=pr_title,
                body=pr_body,
                head=branch_name,
                base=default_base,
            )
            pr_number = pr_data.get("number", 0)
            pr_url = pr_data.get("html_url", "")

            logger.info(
                "coding_task.pr_created",
                pr_number=pr_number,
                pr_url=pr_url,
            )

            # Step 5: Post completion to Slack
            if slack and slack_channel:
                await _safe_slack_post(
                    slack,
                    slack_channel,
                    f"PR created: <{pr_url}|#{pr_number} {pr_title}>",
                    thread_ts,
                )

            elapsed = time.monotonic() - start
            logger.info("coding_task.complete", pr_number=pr_number, duration=elapsed)
            return FlowResult(
                success=True,
                output=pr_url,
                duration_seconds=elapsed,
            )

        except Exception as exc:
            elapsed = time.monotonic() - start
            error_msg = f"Coding task failed: {exc}"
            logger.error("coding_task.error", error=str(exc))

            if slack and slack_channel:
                await _safe_slack_post(
                    slack,
                    slack_channel,
                    f"Coding task failed: {exc}",
                    thread_ts,
                )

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
                    logger.info("coding_task.worktree_removed", path=str(worktree_path))
                except Exception as cleanup_err:
                    logger.warning(
                        "coding_task.worktree_cleanup_failed",
                        error=str(cleanup_err),
                    )


async def _safe_slack_post(slack: Any, channel: str, text: str, thread_ts: str | None) -> None:
    """Post to Slack, swallowing errors so the main flow is not interrupted."""
    try:
        await slack.post_message(channel=channel, text=text, thread_ts=thread_ts)
    except Exception as exc:
        logger.warning("coding_task.slack_post_failed", error=str(exc))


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
        logger.warning("coding_task.writeback_journal_failed", error=str(exc))

    try:
        await update_issue_scratchpad(
            issue_id=issue_id,
            notes=agent_output,
            tool_executor=tool_executor,
            scratchpad_page_id=scratchpad_page,
        )
    except Exception as exc:
        logger.warning("coding_task.writeback_scratchpad_failed", error=str(exc))
