"""Tests for scoped Notion tool wrappers (NEURA-337)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.notion.journal import RunJournal
from neura.notion.scoped import NotionScopedTools
from neura.notion.scratchpad import ProjectScratchpad
from neura.projects.context import ProjectContext, RepoBinding
from neura.tools.executor import ToolResult


@pytest.fixture
def project_context() -> ProjectContext:
    return ProjectContext(
        project_id="proj-1",
        notion_root_page_id="root-page",
        linear_project_id="lin-1",
        allowed_notion_page_ids=frozenset(),
        repo_bindings=(),
    )


@pytest.fixture
def mock_executor() -> AsyncMock:
    executor = AsyncMock()
    executor.execute = AsyncMock(return_value=ToolResult(output="ok"))
    return executor


class TestNotionScopedTools:
    def test_scratchpad_resolves_from_registry(
        self, project_context: ProjectContext, mock_executor: AsyncMock
    ) -> None:
        tools = NotionScopedTools(project_context, mock_executor)
        tools.register_page("scratchpad", "sp-page-id")
        assert tools._pages["scratchpad"] == "sp-page-id"

    @pytest.mark.asyncio
    async def test_scratchpad_append(
        self, project_context: ProjectContext, mock_executor: AsyncMock
    ) -> None:
        tools = NotionScopedTools(project_context, mock_executor)
        tools.register_page("scratchpad", "sp-page-id")
        result = await tools.project_append_scratchpad("test note")
        assert result.output == "ok"
        mock_executor.execute.assert_called_once()
        call_args = mock_executor.execute.call_args
        assert call_args[0][0] == "append_block_children"
        assert call_args[0][1]["block_id"] == "sp-page-id"

    @pytest.mark.asyncio
    async def test_scratchpad_append_with_tags_and_severity(
        self, project_context: ProjectContext, mock_executor: AsyncMock
    ) -> None:
        tools = NotionScopedTools(project_context, mock_executor)
        tools.register_page("scratchpad", "sp-page-id")
        result = await tools.project_append_scratchpad(
            "test note", tags=["bug", "urgent"], severity="high"
        )
        assert result.output == "ok"
        call_args = mock_executor.execute.call_args
        children = call_args[0][1]["children"]
        text = children[0]["paragraph"]["text"]
        assert "**HIGH**" in text
        assert "[bug, urgent]" in text

    @pytest.mark.asyncio
    async def test_scratchpad_not_registered_returns_error(
        self, project_context: ProjectContext, mock_executor: AsyncMock
    ) -> None:
        tools = NotionScopedTools(project_context, mock_executor)
        result = await tools.project_append_scratchpad("test")
        assert result.error is not None
        assert "not registered" in result.error

    @pytest.mark.asyncio
    async def test_issue_append_with_index(
        self, project_context: ProjectContext, mock_executor: AsyncMock
    ) -> None:
        tools = NotionScopedTools(project_context, mock_executor)
        tools.register_page("issue_scratchpads", "idx-page")
        result = await tools.issue_append("issue-1", "notes here")
        assert result.error is None

    @pytest.mark.asyncio
    async def test_issue_append_no_index_returns_error(
        self, project_context: ProjectContext, mock_executor: AsyncMock
    ) -> None:
        tools = NotionScopedTools(project_context, mock_executor)
        result = await tools.issue_append("issue-1", "notes")
        assert result.error is not None
        assert "not registered" in result.error

    @pytest.mark.asyncio
    async def test_issue_append_with_direct_page(
        self, project_context: ProjectContext, mock_executor: AsyncMock
    ) -> None:
        tools = NotionScopedTools(project_context, mock_executor)
        tools.register_page("issue:issue-1", "direct-page-id")
        result = await tools.issue_append("issue-1", "notes here")
        assert result.error is None
        call_args = mock_executor.execute.call_args
        assert call_args[0][1]["block_id"] == "direct-page-id"

    @pytest.mark.asyncio
    async def test_add_decision(
        self, project_context: ProjectContext, mock_executor: AsyncMock
    ) -> None:
        tools = NotionScopedTools(project_context, mock_executor)
        tools.register_page("decisions", "dec-page")
        result = await tools.project_add_decision(
            "ADR-1", "Use X", "Because Y"
        )
        assert result.error is None
        call_args = mock_executor.execute.call_args
        assert call_args[0][1]["block_id"] == "dec-page"

    @pytest.mark.asyncio
    async def test_add_decision_not_registered_returns_error(
        self, project_context: ProjectContext, mock_executor: AsyncMock
    ) -> None:
        tools = NotionScopedTools(project_context, mock_executor)
        result = await tools.project_add_decision(
            "ADR-1", "Use X", "Because Y"
        )
        assert result.error is not None
        assert "not registered" in result.error

    @pytest.mark.asyncio
    async def test_read_project_memory(
        self, project_context: ProjectContext, mock_executor: AsyncMock
    ) -> None:
        tools = NotionScopedTools(project_context, mock_executor)
        tools.register_page("scratchpad", "sp-id")
        tools.register_page("decisions", "dec-id")
        result = await tools.read_project_memory()
        assert result.output is not None
        assert "scratchpad" in result.output

    @pytest.mark.asyncio
    async def test_read_project_memory_no_pages(
        self, project_context: ProjectContext, mock_executor: AsyncMock
    ) -> None:
        tools = NotionScopedTools(project_context, mock_executor)
        result = await tools.read_project_memory()
        assert result.output == "No memory found"

    @pytest.mark.asyncio
    async def test_page_registry_via_constructor(
        self, project_context: ProjectContext, mock_executor: AsyncMock
    ) -> None:
        registry = {"scratchpad": "sp-1", "decisions": "dec-1"}
        tools = NotionScopedTools(
            project_context, mock_executor, page_registry=registry
        )
        assert tools._pages["scratchpad"] == "sp-1"
        assert tools._pages["decisions"] == "dec-1"


class TestRunJournal:
    @pytest.mark.asyncio
    async def test_run_create(self, mock_executor: AsyncMock) -> None:
        journal = RunJournal(mock_executor, "journal-idx")
        result = await journal.run_create(
            "run-1", ["issue-1"], "neura/branch"
        )
        assert result.error is None

    @pytest.mark.asyncio
    async def test_run_create_stores_page_id(
        self, mock_executor: AsyncMock
    ) -> None:
        journal = RunJournal(mock_executor, "journal-idx")
        await journal.run_create(
            "run-1", ["issue-1"], "neura/branch"
        )
        assert "run-1" in journal._run_pages

    @pytest.mark.asyncio
    async def test_run_append_existing(
        self, mock_executor: AsyncMock
    ) -> None:
        journal = RunJournal(mock_executor, "journal-idx")
        journal._run_pages["run-1"] = "page-1"
        result = await journal.run_append("run-1", "new content")
        assert result.error is None

    @pytest.mark.asyncio
    async def test_run_append_missing_returns_error(
        self, mock_executor: AsyncMock
    ) -> None:
        journal = RunJournal(mock_executor, "journal-idx")
        result = await journal.run_append("unknown-run", "content")
        assert result.error is not None
        assert "not found" in result.error

    @pytest.mark.asyncio
    async def test_run_create_with_metadata(
        self, mock_executor: AsyncMock
    ) -> None:
        journal = RunJournal(mock_executor, "journal-idx")
        result = await journal.run_create(
            "run-2",
            ["issue-1", "issue-2"],
            "neura/feature",
            agent="claude",
            priority="high",
        )
        assert result.error is None


class TestProjectScratchpad:
    @pytest.mark.asyncio
    async def test_append(self, mock_executor: AsyncMock) -> None:
        sp = ProjectScratchpad(mock_executor, "sp-page")
        result = await sp.append("test note")
        assert result.error is None

    @pytest.mark.asyncio
    async def test_append_with_tags(
        self, mock_executor: AsyncMock
    ) -> None:
        sp = ProjectScratchpad(mock_executor, "sp-page")
        result = await sp.append("note", tags=["bug", "urgent"])
        assert result.error is None
        call_args = mock_executor.execute.call_args
        children = call_args[0][1]["children"]
        text = children[0]["paragraph"]["text"]
        assert "[bug, urgent]" in text

    @pytest.mark.asyncio
    async def test_append_with_severity(
        self, mock_executor: AsyncMock
    ) -> None:
        sp = ProjectScratchpad(mock_executor, "sp-page")
        result = await sp.append("note", severity="critical")
        assert result.error is None
        call_args = mock_executor.execute.call_args
        children = call_args[0][1]["children"]
        text = children[0]["paragraph"]["text"]
        assert "**CRITICAL**" in text

    @pytest.mark.asyncio
    async def test_read(self, mock_executor: AsyncMock) -> None:
        mock_executor.execute = AsyncMock(
            return_value=ToolResult(output="scratchpad content")
        )
        sp = ProjectScratchpad(mock_executor, "sp-page")
        content = await sp.read()
        assert content == "scratchpad content"

    @pytest.mark.asyncio
    async def test_read_empty(self, mock_executor: AsyncMock) -> None:
        mock_executor.execute = AsyncMock(
            return_value=ToolResult(output="")
        )
        sp = ProjectScratchpad(mock_executor, "sp-page")
        content = await sp.read()
        assert content == ""


class TestRepoBinding:
    def test_frozen_dataclass(self) -> None:
        binding = RepoBinding(
            name="neura", path="/repos/neura", branch="main"
        )
        assert binding.name == "neura"
        assert binding.path == "/repos/neura"
        assert binding.branch == "main"
        with pytest.raises(AttributeError):
            binding.name = "other"  # type: ignore[misc]


class TestProjectContext:
    def test_frozen_dataclass(self) -> None:
        ctx = ProjectContext(
            project_id="proj-1",
            notion_root_page_id="root-page",
            linear_project_id="lin-1",
            allowed_notion_page_ids=frozenset({"page-1", "page-2"}),
            repo_bindings=(
                RepoBinding(
                    name="neura", path="/repos/neura", branch="main"
                ),
            ),
        )
        assert ctx.project_id == "proj-1"
        assert len(ctx.allowed_notion_page_ids) == 2
        assert len(ctx.repo_bindings) == 1
        with pytest.raises(AttributeError):
            ctx.project_id = "other"  # type: ignore[misc]
