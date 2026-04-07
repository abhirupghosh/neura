"""Tests for ProjectToolGate and GatedToolExecutor (NEURA-334)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.projects.context import ProjectContext, RepoBinding
from neura.tools.executor import ToolResult
from neura.tools.gate import (
    GatedToolExecutor,
    GateResult,
    ProjectToolGate,
)


@pytest.fixture
def project_context() -> ProjectContext:
    return ProjectContext(
        project_id="proj-123",
        linear_project_id="lin-proj-456",
        linear_team_id="team-789",
        github_repo_full_name="abhirupghosh/neura",
        github_default_branch="main",
        repo_bindings=(RepoBinding(name="main-repo", path="repos/main-repo", branch="main"),),
        notion_root_page_id="notion-root-abc",
        allowed_notion_page_ids=frozenset({"notion-allowed-1", "notion-allowed-2"}),
    )


@pytest.fixture
def gate(project_context: ProjectContext) -> ProjectToolGate:
    return ProjectToolGate(project_context)


# ------------------------------------------------------------------
# GateResult sanity
# ------------------------------------------------------------------


class TestGateResult:
    def test_allowed_result(self) -> None:
        result = GateResult(allowed=True, reason="ok", tool_name="t")
        assert result.allowed is True
        assert result.reason == "ok"
        assert result.tool_name == "t"

    def test_denied_result(self) -> None:
        result = GateResult(allowed=False, reason="nope", tool_name="t")
        assert result.allowed is False


# ------------------------------------------------------------------
# Notion scope
# ------------------------------------------------------------------


class TestNotionScope:
    def test_root_page_allowed(self, gate: ProjectToolGate) -> None:
        result = gate.check("get_page", {"page_id": "notion-root-abc"})
        assert result.allowed is True
        assert "root page" in result.reason

    def test_out_of_scope_page_denied(self, gate: ProjectToolGate) -> None:
        result = gate.check("get_page", {"page_id": "notion-random-xyz"})
        assert result.allowed is False
        assert "not the project root" in result.reason

    def test_allowlisted_page_allowed(self, gate: ProjectToolGate) -> None:
        result = gate.check("get_page", {"page_id": "notion-allowed-1"})
        assert result.allowed is True
        assert "allowlist" in result.reason

    def test_second_allowlisted_page_allowed(self, gate: ProjectToolGate) -> None:
        result = gate.check("update_page", {"page_id": "notion-allowed-2"})
        assert result.allowed is True
        assert "allowlist" in result.reason

    def test_no_page_id_allowed(self, gate: ProjectToolGate) -> None:
        result = gate.check("search", {})
        assert result.allowed is True

    def test_block_id_checked(self, gate: ProjectToolGate) -> None:
        result = gate.check("get_block_children", {"block_id": "notion-root-abc"})
        assert result.allowed is True
        assert "root page" in result.reason

    def test_block_id_out_of_scope(self, gate: ProjectToolGate) -> None:
        result = gate.check("get_block_children", {"block_id": "foreign-block"})
        assert result.allowed is False

    def test_create_page_denied_for_foreign_page(self, gate: ProjectToolGate) -> None:
        result = gate.check("create_page", {"page_id": "foreign-page"})
        assert result.allowed is False

    def test_create_page_nested_parent_allowed(self, gate: ProjectToolGate) -> None:
        result = gate.check(
            "create_page",
            {"parent": {"page_id": "notion-root-abc"}, "properties": {}},
        )
        assert result.allowed is True

    def test_create_page_nested_parent_denied(self, gate: ProjectToolGate) -> None:
        result = gate.check(
            "create_page",
            {"parent": {"page_id": "foreign-page"}, "properties": {}},
        )
        assert result.allowed is False

    def test_append_block_children_root(self, gate: ProjectToolGate) -> None:
        result = gate.check("append_block_children", {"block_id": "notion-root-abc"})
        assert result.allowed is True


# ------------------------------------------------------------------
# Linear scope
# ------------------------------------------------------------------


class TestLinearScope:
    def test_in_scope_project_allowed(self, gate: ProjectToolGate) -> None:
        result = gate.check("list_issues", {"project": "lin-proj-456"})
        assert result.allowed is True

    def test_cross_project_denied(self, gate: ProjectToolGate) -> None:
        result = gate.check("list_issues", {"project": "lin-proj-OTHER"})
        assert result.allowed is False
        assert "Cross-project" in result.reason

    def test_no_project_id_allowed(self, gate: ProjectToolGate) -> None:
        result = gate.check("get_issue", {"id": "issue-1"})
        assert result.allowed is True

    def test_project_id_key_checked(self, gate: ProjectToolGate) -> None:
        result = gate.check("save_issue", {"projectId": "lin-proj-456"})
        assert result.allowed is True

    def test_project_id_cross_project_denied(self, gate: ProjectToolGate) -> None:
        result = gate.check("save_issue", {"projectId": "lin-proj-WRONG"})
        assert result.allowed is False

    def test_save_project_in_scope(self, gate: ProjectToolGate) -> None:
        result = gate.check("save_project", {"project": "lin-proj-456"})
        assert result.allowed is True

    def test_create_comment_no_project(self, gate: ProjectToolGate) -> None:
        result = gate.check("create_comment", {"body": "hello"})
        assert result.allowed is True


# ------------------------------------------------------------------
# GitHub scope
# ------------------------------------------------------------------


class TestGitHubScope:
    def test_in_scope_repo_allowed(self, gate: ProjectToolGate) -> None:
        result = gate.check(
            "create_pull_request",
            {"owner": "abhirupghosh", "repo": "neura", "title": "PR"},
        )
        assert result.allowed is True
        assert "in project scope" in result.reason

    def test_cross_repo_denied(self, gate: ProjectToolGate) -> None:
        result = gate.check(
            "create_pull_request",
            {"owner": "OtherOrg", "repo": "other-repo", "title": "PR"},
        )
        assert result.allowed is False
        assert "Cross-project" in result.reason

    def test_missing_owner_repo_denied(self, gate: ProjectToolGate) -> None:
        result = gate.check("create_pull_request", {"title": "PR"})
        assert result.allowed is False
        assert "missing owner/repo" in result.reason

    def test_only_owner_denied(self, gate: ProjectToolGate) -> None:
        result = gate.check(
            "get_pr_diff", {"owner": "abhirupghosh"}
        )
        assert result.allowed is False
        assert "missing owner/repo" in result.reason


# ------------------------------------------------------------------
# Repo scope
# ------------------------------------------------------------------


class TestRepoScope:
    def test_valid_repo_path_allowed(self, gate: ProjectToolGate) -> None:
        result = gate.check("read_file", {"path": "repos/main-repo/src/main.py"})
        assert result.allowed is True
        assert "main-repo" in result.reason

    def test_path_traversal_denied(self, gate: ProjectToolGate) -> None:
        result = gate.check("read_file", {"path": "repos/main-repo/../../etc/passwd"})
        assert result.allowed is False
        assert "Path traversal" in result.reason

    def test_outside_repo_denied(self, gate: ProjectToolGate) -> None:
        result = gate.check("read_file", {"path": "/etc/passwd"})
        assert result.allowed is False

    def test_file_path_key_checked(self, gate: ProjectToolGate) -> None:
        result = gate.check(
            "write_file",
            {"file_path": "repos/main-repo/README.md"},
        )
        assert result.allowed is True

    def test_no_path_allowed(self, gate: ProjectToolGate) -> None:
        result = gate.check("list_directory", {})
        assert result.allowed is True

    def test_get_file_contents_in_repo(self, gate: ProjectToolGate) -> None:
        result = gate.check(
            "get_file_contents",
            {"path": "repos/main-repo/pyproject.toml"},
        )
        assert result.allowed is True

    def test_create_or_update_file_outside_repo(self, gate: ProjectToolGate) -> None:
        result = gate.check("create_or_update_file", {"path": "/tmp/malicious.py"})
        assert result.allowed is False

    def test_dotdot_in_middle_denied(self, gate: ProjectToolGate) -> None:
        result = gate.check("read_file", {"path": "repos/main-repo/../other-repo/secret"})
        assert result.allowed is False
        assert "Path traversal" in result.reason


# ------------------------------------------------------------------
# Unrestricted tools
# ------------------------------------------------------------------


class TestUnrestrictedTools:
    def test_unknown_tool_allowed(self, gate: ProjectToolGate) -> None:
        result = gate.check("some_other_tool", {"arg": "value"})
        assert result.allowed is True
        assert "not scope-restricted" in result.reason

    def test_another_unknown_tool(self, gate: ProjectToolGate) -> None:
        result = gate.check("send_message", {"text": "hi"})
        assert result.allowed is True


# ------------------------------------------------------------------
# GatedToolExecutor
# ------------------------------------------------------------------


class TestGatedToolExecutor:
    @pytest.mark.asyncio
    async def test_allowed_tool_delegates_to_executor(
        self, project_context: ProjectContext
    ) -> None:
        mock_executor = AsyncMock()
        mock_executor.execute = AsyncMock(return_value=ToolResult(output="success"))
        gate = ProjectToolGate(project_context)
        gated = GatedToolExecutor(mock_executor, gate)

        result = await gated.execute("get_page", {"page_id": "notion-root-abc"})
        assert result.output == "success"
        mock_executor.execute.assert_called_once_with(
            "get_page", {"page_id": "notion-root-abc"}, None
        )

    @pytest.mark.asyncio
    async def test_denied_tool_returns_error(self, project_context: ProjectContext) -> None:
        mock_executor = AsyncMock()
        gate = ProjectToolGate(project_context)
        gated = GatedToolExecutor(mock_executor, gate)

        result = await gated.execute("get_page", {"page_id": "notion-random"})
        assert result.error is not None
        assert "Scope violation" in result.error
        mock_executor.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_unrestricted_tool_passes_through(self, project_context: ProjectContext) -> None:
        mock_executor = AsyncMock()
        mock_executor.execute = AsyncMock(return_value=ToolResult(output="ok"))
        gate = ProjectToolGate(project_context)
        gated = GatedToolExecutor(mock_executor, gate)

        result = await gated.execute("some_other_tool", {"arg": "value"})
        assert result.output == "ok"
        mock_executor.execute.assert_called_once()

    @pytest.mark.asyncio
    async def test_session_id_forwarded(self, project_context: ProjectContext) -> None:
        mock_executor = AsyncMock()
        mock_executor.execute = AsyncMock(return_value=ToolResult(output="done"))
        gate = ProjectToolGate(project_context)
        gated = GatedToolExecutor(mock_executor, gate)

        result = await gated.execute("some_tool", {"x": 1}, session_id="sess-99")
        assert result.output == "done"
        mock_executor.execute.assert_called_once_with("some_tool", {"x": 1}, "sess-99")

    @pytest.mark.asyncio
    async def test_none_arguments_default_to_empty(self, project_context: ProjectContext) -> None:
        mock_executor = AsyncMock()
        mock_executor.execute = AsyncMock(return_value=ToolResult(output="ok"))
        gate = ProjectToolGate(project_context)
        gated = GatedToolExecutor(mock_executor, gate)

        result = await gated.execute("some_tool", None)
        assert result.output == "ok"
        mock_executor.execute.assert_called_once_with("some_tool", {}, None)

    @pytest.mark.asyncio
    async def test_linear_denied_returns_scope_violation(
        self, project_context: ProjectContext
    ) -> None:
        mock_executor = AsyncMock()
        gate = ProjectToolGate(project_context)
        gated = GatedToolExecutor(mock_executor, gate)

        result = await gated.execute("list_issues", {"project": "wrong-project"})
        assert result.error is not None
        assert "Scope violation" in result.error
        assert "Cross-project" in result.error
        mock_executor.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_repo_path_traversal_denied(self, project_context: ProjectContext) -> None:
        mock_executor = AsyncMock()
        gate = ProjectToolGate(project_context)
        gated = GatedToolExecutor(mock_executor, gate)

        result = await gated.execute("read_file", {"path": "repos/main-repo/../../etc/passwd"})
        assert result.error is not None
        assert "Scope violation" in result.error
        mock_executor.execute.assert_not_called()
