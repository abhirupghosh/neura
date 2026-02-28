"""Project-scoped wrappers around Linear MCP tools (NEURA-339).

All operations are automatically scoped to the project's linear_project_id.
Cross-project access is denied at the wrapper level.
"""

from __future__ import annotations

import json
from typing import Any

import structlog

from neura.projects.context import ProjectContext
from neura.tools.executor import ToolExecutor, ToolResult

log = structlog.get_logger(__name__)


class LinearScopeError(Exception):
    """Raised when a Linear operation violates project scope."""


class LinearScopedTools:
    """Project-scoped wrappers around Linear MCP tools.

    All operations are automatically scoped to the project's linear_project_id.
    Cross-project access is denied at the wrapper level.
    """

    def __init__(
        self,
        project_context: ProjectContext,
        tool_executor: ToolExecutor,
    ) -> None:
        self._ctx = project_context
        self._executor = tool_executor

    async def project_create_issues(
        self, issues: list[dict[str, Any]]
    ) -> list[ToolResult]:
        """Create issues scoped to the project.

        Always injects the project's linear_project_id.
        """
        results = []
        for issue_data in issues:
            # Always inject project scope
            issue_data["project"] = self._ctx.linear_project_id
            result = await self._executor.execute("save_issue", issue_data)
            results.append(result)
            log.info(
                "linear_issue_created",
                project_id=self._ctx.linear_project_id,
                title=issue_data.get("title", ""),
            )
        return results

    async def project_list_issues(self, **filters: Any) -> ToolResult:
        """List issues scoped to the project."""
        filters["project"] = self._ctx.linear_project_id
        return await self._executor.execute("list_issues", filters)

    async def issue_update(
        self, issue_id: str, **fields: Any
    ) -> ToolResult:
        """Update an issue, verifying it belongs to the project first.

        Returns a ToolResult with an error if the issue belongs to another
        project (cross-project update denied).
        """
        # Verify ownership
        get_result = await self._executor.execute(
            "get_issue", {"id": issue_id}
        )
        if get_result.error:
            return get_result

        # Check project ownership from response
        if not self._verify_issue_ownership(get_result.output):
            log.warning(
                "linear_scope_violation",
                issue_id=issue_id,
                project_id=self._ctx.linear_project_id,
            )
            return ToolResult(
                error=(
                    f"Issue '{issue_id}' does not belong to project "
                    f"'{self._ctx.linear_project_id}'. "
                    f"Cross-project update denied."
                )
            )

        fields["id"] = issue_id
        return await self._executor.execute("save_issue", fields)

    async def issue_add_run_link(
        self, issue_id: str, run_id: str, url: str
    ) -> ToolResult:
        """Add a run link to an issue as a comment.

        Only works for issues in the project scope.
        """
        # Verify ownership
        get_result = await self._executor.execute(
            "get_issue", {"id": issue_id}
        )
        if get_result.error:
            return get_result

        if not self._verify_issue_ownership(get_result.output):
            return ToolResult(
                error=(
                    f"Issue '{issue_id}' does not belong to project "
                    f"'{self._ctx.linear_project_id}'. "
                    f"Cannot add run link."
                )
            )

        comment_body = f"Agent run [{run_id}]({url})"
        return await self._executor.execute(
            "create_comment",
            {"issueId": issue_id, "body": comment_body},
        )

    async def project_create_or_attach(
        self, name: str, team_id: str
    ) -> ToolResult:
        """Create or find existing Linear project."""
        # Try to get existing project first
        get_result = await self._executor.execute(
            "get_project", {"id": self._ctx.linear_project_id}
        )
        if get_result.output and not get_result.error:
            log.info(
                "linear_project_found",
                project_id=self._ctx.linear_project_id,
            )
            return get_result

        # Create new project
        return await self._executor.execute(
            "save_project",
            {"name": name, "team": team_id},
        )

    def _verify_issue_ownership(self, issue_output: str) -> bool:
        """Check if issue output indicates it belongs to this project.

        Parses the tool output string to find projectId.
        """
        try:
            data = (
                json.loads(issue_output)
                if isinstance(issue_output, str)
                else issue_output
            )

            issue_project = (
                data.get("projectId")
                or data.get("project", {}).get("id", "")
                if isinstance(data, dict)
                else ""
            )
            return issue_project == self._ctx.linear_project_id
        except (json.JSONDecodeError, AttributeError, TypeError):
            # If we can't parse, deny by default
            return False
