"""CodingTaskFlow -- end-to-end pipeline from task trigger to PR creation.

Pipeline: receive trigger (Slack mention or Linear webhook) -> determine task
from event -> lookup repo config -> select provider -> start coding session
-> push -> create PR -> post Slack update.

NEURA-287
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import structlog

from neura.flows.base import FlowDefinition, FlowResult, NormalizedEvent

logger = structlog.get_logger(__name__)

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
    ) -> None:
        self._github = github_client
        self._slack = slack_client
        self._lifecycle = lifecycle_manager
        self._repo = repo_manager
        self._agent_name = agent_name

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

            # Step 2: Build prompt and spawn agent
            prompt = _build_coding_prompt(task_description, repo_full)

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
                        "coding_task.agent_done",
                        success=agent_result.success if agent_result else False,
                        duration=agent_result.duration_seconds if agent_result else 0,
                    )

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

            # Step 3: Create pull request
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

            # Step 4: Post completion to Slack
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
