"""Tests for LinearScopedTools (NEURA-339)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from neura.linear.scoped import LinearScopedTools
from neura.projects.context import ProjectContext
from neura.tools.executor import ToolResult


@pytest.fixture
def project_context() -> ProjectContext:
    return ProjectContext(
        project_id="proj-1",
        notion_root_page_id="notion-root",
        linear_project_id="lin-proj-123",
        allowed_notion_page_ids=frozenset(),
        repo_bindings=(),
    )


@pytest.fixture
def mock_executor() -> AsyncMock:
    return AsyncMock(spec_set=["execute"])


@pytest.fixture
def scoped_tools(
    project_context: ProjectContext, mock_executor: AsyncMock
) -> LinearScopedTools:
    return LinearScopedTools(project_context, mock_executor)


class TestProjectCreateIssues:
    @pytest.mark.asyncio
    async def test_always_injects_project_id(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        mock_executor.execute = AsyncMock(
            return_value=ToolResult(output="created")
        )

        issues = [{"title": "Test issue", "team": "team-1"}]
        results = await scoped_tools.project_create_issues(issues)

        assert len(results) == 1
        call_args = mock_executor.execute.call_args_list[0]
        assert call_args[0][0] == "save_issue"
        assert call_args[0][1]["project"] == "lin-proj-123"

    @pytest.mark.asyncio
    async def test_creates_multiple_issues(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        mock_executor.execute = AsyncMock(
            return_value=ToolResult(output="created")
        )

        issues = [
            {"title": "Issue 1", "team": "team-1"},
            {"title": "Issue 2", "team": "team-1"},
        ]
        results = await scoped_tools.project_create_issues(issues)

        assert len(results) == 2
        assert mock_executor.execute.call_count == 2

    @pytest.mark.asyncio
    async def test_overrides_user_supplied_project(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        """Even if the caller tries to set a different project, we override."""
        mock_executor.execute = AsyncMock(
            return_value=ToolResult(output="created")
        )

        issues = [{"title": "Sneaky", "project": "other-proj"}]
        await scoped_tools.project_create_issues(issues)

        call_args = mock_executor.execute.call_args_list[0]
        assert call_args[0][1]["project"] == "lin-proj-123"


class TestProjectListIssues:
    @pytest.mark.asyncio
    async def test_scopes_query_to_project(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        mock_executor.execute = AsyncMock(
            return_value=ToolResult(output="[]")
        )

        await scoped_tools.project_list_issues(status="In Progress")

        call_args = mock_executor.execute.call_args
        assert call_args[0][1]["project"] == "lin-proj-123"
        assert call_args[0][1]["status"] == "In Progress"

    @pytest.mark.asyncio
    async def test_injects_project_without_other_filters(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        mock_executor.execute = AsyncMock(
            return_value=ToolResult(output="[]")
        )

        await scoped_tools.project_list_issues()

        call_args = mock_executor.execute.call_args
        assert call_args[0][1] == {"project": "lin-proj-123"}


class TestIssueUpdate:
    @pytest.mark.asyncio
    async def test_rejects_cross_project_issue(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        # get_issue returns an issue from a DIFFERENT project
        mock_executor.execute = AsyncMock(
            return_value=ToolResult(
                output=json.dumps(
                    {"id": "issue-1", "projectId": "lin-proj-OTHER"}
                )
            )
        )

        result = await scoped_tools.issue_update("issue-1", state="Done")
        assert result.error is not None
        assert "Cross-project" in result.error

    @pytest.mark.asyncio
    async def test_allows_in_project_issue(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        mock_executor.execute = AsyncMock(
            side_effect=[
                ToolResult(
                    output=json.dumps(
                        {"id": "issue-1", "projectId": "lin-proj-123"}
                    )
                ),
                ToolResult(output="updated"),
            ]
        )

        result = await scoped_tools.issue_update("issue-1", state="Done")
        assert result.error is None
        assert result.output == "updated"

    @pytest.mark.asyncio
    async def test_propagates_get_issue_error(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        mock_executor.execute = AsyncMock(
            return_value=ToolResult(error="Issue not found")
        )

        result = await scoped_tools.issue_update("issue-1", state="Done")
        assert result.error == "Issue not found"

    @pytest.mark.asyncio
    async def test_passes_issue_id_in_update_call(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        mock_executor.execute = AsyncMock(
            side_effect=[
                ToolResult(
                    output=json.dumps(
                        {"id": "issue-1", "projectId": "lin-proj-123"}
                    )
                ),
                ToolResult(output="updated"),
            ]
        )

        await scoped_tools.issue_update("issue-1", state="Done")

        # Second call is the save_issue update
        update_call = mock_executor.execute.call_args_list[1]
        assert update_call[0][0] == "save_issue"
        assert update_call[0][1]["id"] == "issue-1"
        assert update_call[0][1]["state"] == "Done"


class TestIssueAddRunLink:
    @pytest.mark.asyncio
    async def test_rejects_cross_project_issue(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        mock_executor.execute = AsyncMock(
            return_value=ToolResult(
                output=json.dumps(
                    {"id": "issue-1", "projectId": "lin-proj-OTHER"}
                )
            )
        )

        result = await scoped_tools.issue_add_run_link(
            "issue-1", "run-1", "http://example.com"
        )
        assert result.error is not None
        assert "Cannot add run link" in result.error

    @pytest.mark.asyncio
    async def test_creates_comment_for_in_project_issue(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        mock_executor.execute = AsyncMock(
            side_effect=[
                ToolResult(
                    output=json.dumps(
                        {"id": "issue-1", "projectId": "lin-proj-123"}
                    )
                ),
                ToolResult(output="comment created"),
            ]
        )

        result = await scoped_tools.issue_add_run_link(
            "issue-1", "run-42", "http://example.com/runs/42"
        )
        assert result.error is None

        # Verify comment creation call
        comment_call = mock_executor.execute.call_args_list[1]
        assert comment_call[0][0] == "create_comment"
        assert comment_call[0][1]["issueId"] == "issue-1"
        assert "run-42" in comment_call[0][1]["body"]
        assert "http://example.com/runs/42" in comment_call[0][1]["body"]

    @pytest.mark.asyncio
    async def test_propagates_get_issue_error(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        mock_executor.execute = AsyncMock(
            return_value=ToolResult(error="Issue not found")
        )

        result = await scoped_tools.issue_add_run_link(
            "issue-1", "run-1", "http://example.com"
        )
        assert result.error == "Issue not found"


class TestProjectCreateOrAttach:
    @pytest.mark.asyncio
    async def test_returns_existing_project(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        mock_executor.execute = AsyncMock(
            return_value=ToolResult(
                output=json.dumps(
                    {"id": "lin-proj-123", "name": "Test"}
                )
            )
        )

        result = await scoped_tools.project_create_or_attach(
            "Test", "team-1"
        )
        assert result.output is not None
        assert result.error is None
        # Should only call get_project, not save_project
        assert mock_executor.execute.call_count == 1

    @pytest.mark.asyncio
    async def test_creates_new_project_when_not_found(
        self, scoped_tools: LinearScopedTools, mock_executor: AsyncMock
    ) -> None:
        mock_executor.execute = AsyncMock(
            side_effect=[
                ToolResult(output="", error="Project not found"),
                ToolResult(
                    output=json.dumps(
                        {"id": "new-proj", "name": "New Project"}
                    )
                ),
            ]
        )

        result = await scoped_tools.project_create_or_attach(
            "New Project", "team-1"
        )
        assert result.error is None

        # Verify save_project was called
        create_call = mock_executor.execute.call_args_list[1]
        assert create_call[0][0] == "save_project"
        assert create_call[0][1]["name"] == "New Project"
        assert create_call[0][1]["team"] == "team-1"


class TestVerifyIssueOwnership:
    def test_matches_project_id(
        self, scoped_tools: LinearScopedTools
    ) -> None:
        output = json.dumps({"projectId": "lin-proj-123"})
        assert scoped_tools._verify_issue_ownership(output) is True

    def test_rejects_different_project_id(
        self, scoped_tools: LinearScopedTools
    ) -> None:
        output = json.dumps({"projectId": "lin-proj-OTHER"})
        assert scoped_tools._verify_issue_ownership(output) is False

    def test_matches_nested_project_id(
        self, scoped_tools: LinearScopedTools
    ) -> None:
        output = json.dumps(
            {"project": {"id": "lin-proj-123"}}
        )
        assert scoped_tools._verify_issue_ownership(output) is True

    def test_denies_on_invalid_json(
        self, scoped_tools: LinearScopedTools
    ) -> None:
        assert scoped_tools._verify_issue_ownership("not json") is False

    def test_denies_on_empty_output(
        self, scoped_tools: LinearScopedTools
    ) -> None:
        assert scoped_tools._verify_issue_ownership("") is False

    def test_denies_on_missing_project_fields(
        self, scoped_tools: LinearScopedTools
    ) -> None:
        output = json.dumps({"id": "issue-1", "title": "No project"})
        assert scoped_tools._verify_issue_ownership(output) is False
