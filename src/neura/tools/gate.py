"""ProjectToolGate — enforces project scope boundaries on tool invocations (NEURA-334).

Checks:
- Notion tools: page_id must be root, descendant, or in allowlist
- Linear tools: project_id must match context's linear_project_id
- File/repo tools: path must be within repo_bindings, no ../ traversal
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
    """Enforces project scope boundaries on tool invocations.

    Validates that each tool call targets resources belonging to the
    project described by the given ``ProjectContext``.  Three categories
    of tools are scope-checked:

    * **Notion** — ``page_id`` / ``block_id`` must match the root page or
      appear in the explicit allowlist.
    * **Linear** — ``project`` / ``projectId`` must match the context's
      ``linear_project_id``.
    * **Repo / file** — ``path`` / ``file_path`` must fall within one of
      the context's ``repo_bindings`` and must not contain ``..`` traversal.

    Tools that do not belong to any of these categories are allowed by
    default.
    """

    # Tools that require Notion scope checking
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

    # Tools that require Linear scope checking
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

    def __init__(self, project_context: ProjectContext) -> None:
        self._ctx = project_context

    def check(self, tool_name: str, tool_args: dict[str, Any]) -> GateResult:
        """Check if a tool invocation is within project scope.

        Args:
            tool_name: Name of the tool being invoked.
            tool_args: Arguments to the tool.

        Returns:
            GateResult indicating whether the invocation is allowed.
        """
        if tool_name in self.NOTION_TOOLS:
            return self._check_notion_scope(tool_name, tool_args)

        if tool_name in self.LINEAR_TOOLS:
            return self._check_linear_scope(tool_name, tool_args)

        if tool_name in self.REPO_TOOLS:
            return self._check_repo_scope(tool_name, tool_args)

        # Tools not in any scope list are allowed by default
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

        if project_id and project_id != self._ctx.linear_project_id:
            return GateResult(
                allowed=False,
                reason=(
                    f"Linear project '{project_id}' does not match "
                    f"project scope '{self._ctx.linear_project_id}'. "
                    "Cross-project access denied."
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
