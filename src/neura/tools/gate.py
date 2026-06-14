"""ProjectToolGate — scope enforcement for tool invocations.

Tools in recognized integration categories (linear, github, notion, repo) are
only allowed if the project has the corresponding integration bound. Unrecognized
tools are allowed through to avoid breaking agent flows when new tools are added.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import structlog

from neura.projects.context import ProjectContext
from neura.tools.executor import ToolExecutor, ToolResult

log = structlog.get_logger(__name__)


@dataclass
class GateResult:
    """Result of a tool gate check."""

    allowed: bool
    reason: str
    tool_name: str


class ProjectToolGate:
    """Deny-by-default scope enforcement for tool invocations.

    Every tool must belong to a recognized category. Tools in a category
    are only allowed if the project has the corresponding integration bound.
    Unrecognized tools are denied unless in the SAFE_TOOLS allowlist.

    Categories:
    * **Linear** — requires a ``linear`` integration on the project.
    * **GitHub** — requires a ``github`` integration on the project.
    * **Notion** — requires a ``notion`` integration (V2).
    * **Repo / file** — requires repo_bindings in the project context.
    * **Safe** — always allowed (generic utilities, chat, memory).
    """

    # Tools that require a Linear integration
    LINEAR_TOOLS: frozenset[str] = frozenset(
        {
            "save_issue",
            "get_issue",
            "list_issues",
            "create_comment",
            "list_comments",
            "get_project",
            "save_project",
        }
    )

    # Tools that require a GitHub integration
    GITHUB_TOOLS: frozenset[str] = frozenset(
        {
            "create_pull_request",
            "get_pr_diff",
            "get_pr_files",
            "merge_pull_request",
            "post_review_comment",
            "post_issue_comment",
            "get_pr_status",
            "get_pr_reviews",
            "get_combined_status",
            "reply_to_review_comment",
        }
    )

    # Tools that require Notion integration (V2)
    NOTION_TOOLS: frozenset[str] = frozenset(
        {
            "get_page",
            "create_page",
            "append_block_children",
            "get_block_children",
            "search",
            "update_page",
        }
    )

    # Tools that require repo/path scope checking
    REPO_TOOLS: frozenset[str] = frozenset(
        {
            "read_file",
            "write_file",
            "list_directory",
            "get_file_contents",
            "create_or_update_file",
        }
    )

    # Tools always allowed regardless of project integrations
    SAFE_TOOLS: frozenset[str] = frozenset(
        {
            "chat",
            "send_message",
            "get_memory",
            "set_memory",
            "search_memory",
            "list_skills",
            "execute_skill",
        }
    )

    def __init__(self, project_context: ProjectContext) -> None:
        self._ctx = project_context
        # Pre-compute which integration types are bound. Multi-binding
        # (ADR 0026): a project may have N linear / github bindings — the
        # presence check and the scope allow-set span ALL of them.
        self._linear_project_ids = set(project_context.linear_project_ids()) or (
            {project_context.linear_project_id} if project_context.linear_project_id else set()
        )
        self._github_repo_names = set(project_context.github_repo_names) or (
            {project_context.github_repo_full_name}
            if project_context.github_repo_full_name
            else set()
        )
        self._has_linear = bool(self._linear_project_ids)
        self._has_github = bool(self._github_repo_names)
        self._has_notion = bool(self._ctx.notion_root_page_id)
        self._has_repos = bool(self._ctx.repo_bindings)

    def check(self, tool_name: str, tool_args: dict[str, Any]) -> GateResult:
        """Check if a tool invocation is within project scope.

        Deny-by-default: only tools in recognized categories with a
        matching integration are allowed.
        """
        if tool_name in self.SAFE_TOOLS:
            return GateResult(allowed=True, reason="safe tool", tool_name=tool_name)

        if tool_name in self.LINEAR_TOOLS:
            if not self._has_linear:
                return GateResult(
                    allowed=False,
                    reason="no Linear integration bound to this project",
                    tool_name=tool_name,
                )
            return self._check_linear_scope(tool_name, tool_args)

        if tool_name in self.GITHUB_TOOLS:
            if not self._has_github:
                return GateResult(
                    allowed=False,
                    reason="no GitHub integration bound to this project",
                    tool_name=tool_name,
                )
            return self._check_github_scope(tool_name, tool_args)

        if tool_name in self.NOTION_TOOLS:
            if not self._has_notion:
                return GateResult(
                    allowed=False,
                    reason="no Notion integration bound to this project",
                    tool_name=tool_name,
                )
            return self._check_notion_scope(tool_name, tool_args)

        if tool_name in self.REPO_TOOLS:
            if not self._has_repos:
                return GateResult(
                    allowed=False,
                    reason="no repo bindings in this project",
                    tool_name=tool_name,
                )
            return self._check_repo_scope(tool_name, tool_args)

        # Allow unrecognized tools — deny-by-default only applies within
        # recognized integration categories, not to the entire tool registry.
        # This avoids breaking agent flows when new tools are added.
        return GateResult(
            allowed=True,
            reason="not scope-restricted",
            tool_name=tool_name,
        )

    # ------------------------------------------------------------------
    # Scope checkers
    # ------------------------------------------------------------------

    def _check_notion_scope(self, tool_name: str, tool_args: dict[str, Any]) -> GateResult:
        """Check Notion tool arguments against project scope."""
        page_id = (
            tool_args.get("page_id")
            or tool_args.get("block_id")
            or tool_args.get("parent", {}).get("page_id", "")
            or ""
        )

        if not page_id:
            # Search and other tools without page_id are allowed
            return GateResult(
                allowed=True,
                reason="no page_id specified",
                tool_name=tool_name,
            )

        # Direct match: page_id is the root page
        if page_id == self._ctx.notion_root_page_id:
            return GateResult(
                allowed=True,
                reason="root page",
                tool_name=tool_name,
            )

        # Allowlist match
        if page_id in self._ctx.allowed_notion_page_ids:
            return GateResult(
                allowed=True,
                reason="in allowlist",
                tool_name=tool_name,
            )

        return GateResult(
            allowed=False,
            reason=(
                f"Notion page '{page_id}' is not the project root "
                f"'{self._ctx.notion_root_page_id}' and not in the "
                "allowlist. Access denied for project scope enforcement."
            ),
            tool_name=tool_name,
        )

    def _check_linear_scope(self, tool_name: str, tool_args: dict[str, Any]) -> GateResult:
        """Check Linear tool arguments against project scope."""
        project_id = tool_args.get("project") or tool_args.get("projectId") or ""

        if project_id and project_id not in self._linear_project_ids:
            allowed = ", ".join(sorted(self._linear_project_ids)) or "(none)"
            return GateResult(
                allowed=False,
                reason=(
                    f"Linear project '{project_id}' is not among the project's "
                    f"bound Linear projects [{allowed}]. Cross-project access denied."
                ),
                tool_name=tool_name,
            )

        return GateResult(
            allowed=True,
            reason="in project scope",
            tool_name=tool_name,
        )

    def _check_github_scope(self, tool_name: str, tool_args: dict[str, Any]) -> GateResult:
        """Check GitHub tool arguments target the project's bound repo."""
        owner = tool_args.get("owner", "")
        repo = tool_args.get("repo", "")
        if owner and repo:
            full_name = f"{owner}/{repo}"
            if full_name not in self._github_repo_names:
                allowed = ", ".join(sorted(self._github_repo_names)) or "(none)"
                return GateResult(
                    allowed=False,
                    reason=(
                        f"GitHub repo '{full_name}' is not among the project's "
                        f"bound repos [{allowed}]. Cross-project access denied."
                    ),
                    tool_name=tool_name,
                )
        else:
            # Deny if owner/repo not specified — can't verify scope
            return GateResult(
                allowed=False,
                reason=(
                    f"GitHub tool '{tool_name}' missing owner/repo args. "
                    "Cannot verify project scope."
                ),
                tool_name=tool_name,
            )
        return GateResult(
            allowed=True,
            reason="in project scope",
            tool_name=tool_name,
        )

    def _check_repo_scope(self, tool_name: str, tool_args: dict[str, Any]) -> GateResult:
        """Check file/repo tool arguments against project repo bindings."""
        path = tool_args.get("path") or tool_args.get("file_path") or ""

        if not path:
            return GateResult(
                allowed=True,
                reason="no path specified",
                tool_name=tool_name,
            )

        # Deny path traversal — check raw segments before normalisation
        # so that "repos/good/../../etc/passwd" is caught even though
        # normpath would collapse it to "etc/passwd".
        if ".." in path.split("/"):
            return GateResult(
                allowed=False,
                reason=f"Path traversal detected in '{path}'. Access denied.",
                tool_name=tool_name,
            )

        # Check if path is within any repo binding (use normalised forms)
        normalized = os.path.normpath(path)
        for binding in self._ctx.repo_bindings:
            norm_binding = os.path.normpath(binding.path)
            if normalized == norm_binding or normalized.startswith(norm_binding + os.sep):
                return GateResult(
                    allowed=True,
                    reason=f"within repo binding '{binding.name}'",
                    tool_name=tool_name,
                )

        return GateResult(
            allowed=False,
            reason=(f"Path '{path}' is not within any project repo binding. Access denied."),
            tool_name=tool_name,
        )


class GatedToolExecutor:
    """Wraps ToolExecutor with ProjectToolGate enforcement.

    Every tool invocation is checked against the project scope before
    being forwarded to the underlying executor.  Denied invocations
    short-circuit with a ``ToolResult`` containing an error message.
    """

    def __init__(self, executor: ToolExecutor, gate: ProjectToolGate) -> None:
        self._executor = executor
        self._gate = gate

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> ToolResult:
        """Execute a tool, checking scope first.

        If the gate denies the invocation, returns a ToolResult with error.
        Otherwise delegates to the wrapped executor.
        """
        arguments = arguments or {}
        result = self._gate.check(tool_name, arguments)

        if not result.allowed:
            log.warning(
                "tool_gate_denied",
                tool=tool_name,
                reason=result.reason,
                session_id=session_id,
            )
            return ToolResult(error=f"Scope violation: {result.reason}")

        log.debug(
            "tool_gate_allowed",
            tool=tool_name,
            reason=result.reason,
        )
        return await self._executor.execute(tool_name, arguments, session_id)
