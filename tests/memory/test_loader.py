"""Tests for cascading memory types and loader (NEURA-341)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from neura.memory.loader import load_memory
from neura.memory.types import CascadedMemory, MemoryLayer
from neura.projects.context import ProjectContext, RepoBinding
from neura.tools.executor import ToolResult


@pytest.fixture
def project_context(tmp_path: Path) -> ProjectContext:
    return ProjectContext(
        project_id="proj-1",
        notion_root_page_id="root-page",
        linear_project_id="lin-1",
        allowed_notion_page_ids=frozenset(),
        repo_bindings=(
            RepoBinding(
                name="main-repo",
                path=str(tmp_path / "repos" / "main"),
                branch="main",
            ),
        ),
    )


@pytest.fixture
def mock_executor() -> AsyncMock:
    executor = AsyncMock()
    executor.execute = AsyncMock(
        return_value=ToolResult(output="content"),
    )
    return executor


# ------------------------------------------------------------------
# CascadedMemory
# ------------------------------------------------------------------


class TestCascadedMemory:
    def test_to_prompt_context_with_content(self) -> None:
        memory = CascadedMemory()
        memory.add_layer("L0", "issue notes", "issue_scratchpad")
        memory.add_layer("L1", "project notes", "project_scratchpad")
        output = memory.to_prompt_context()
        assert "Project Memory Context" in output
        assert "issue notes" in output
        assert "project notes" in output
        assert "[L0]" in output
        assert "[L1]" in output

    def test_to_prompt_context_empty(self) -> None:
        memory = CascadedMemory()
        assert memory.to_prompt_context() == ""

    def test_is_empty(self) -> None:
        memory = CascadedMemory()
        assert memory.is_empty is True
        memory.add_layer("L0", "content", "source")
        assert memory.is_empty is False

    def test_empty_content_is_empty(self) -> None:
        memory = CascadedMemory()
        memory.add_layer("L0", "   ", "source")
        assert memory.is_empty is True

    def test_to_prompt_context_skips_blank_layers(self) -> None:
        memory = CascadedMemory()
        memory.add_layer("L0", "   ", "blank")
        memory.add_layer("L1", "real content", "project_scratchpad")
        output = memory.to_prompt_context()
        assert "[L0]" not in output
        assert "[L1]" in output
        assert "real content" in output


# ------------------------------------------------------------------
# MemoryLayer
# ------------------------------------------------------------------


class TestMemoryLayer:
    def test_creation(self) -> None:
        layer = MemoryLayer(
            level="L0",
            content="notes",
            source="issue_scratchpad",
        )
        assert layer.level == "L0"
        assert layer.content == "notes"
        assert layer.source == "issue_scratchpad"


# ------------------------------------------------------------------
# load_memory
# ------------------------------------------------------------------


class TestLoadMemory:
    @pytest.mark.asyncio
    async def test_all_layers_load(
        self,
        project_context: ProjectContext,
        mock_executor: AsyncMock,
    ) -> None:
        page_registry = {
            "scratchpad": "sp-page",
            "decisions": "dec-page",
            "issue:issue-1": "issue-page",
        }
        memory = await load_memory(
            "issue-1",
            project_context,
            mock_executor,
            page_registry,
        )
        assert len(memory.layers) > 0
        assert not memory.is_empty

    @pytest.mark.asyncio
    async def test_missing_issue_id_skips_l0(
        self,
        project_context: ProjectContext,
        mock_executor: AsyncMock,
    ) -> None:
        memory = await load_memory(
            None,
            project_context,
            mock_executor,
            {},
        )
        l0_layers = [lyr for lyr in memory.layers if lyr.level == "L0"]
        assert len(l0_layers) == 0

    @pytest.mark.asyncio
    async def test_missing_pages_graceful(
        self,
        project_context: ProjectContext,
        mock_executor: AsyncMock,
    ) -> None:
        """Missing page registry entries should not cause errors."""
        memory = await load_memory(
            "issue-1",
            project_context,
            mock_executor,
            {},
        )
        assert isinstance(memory, CascadedMemory)

    @pytest.mark.asyncio
    async def test_l2_reads_agent_yaml(
        self,
        project_context: ProjectContext,
        mock_executor: AsyncMock,
        tmp_path: Path,
    ) -> None:
        # Create agent.yaml in the repo path
        repo_path = tmp_path / "repos" / "main" / ".neura"
        repo_path.mkdir(parents=True)
        (repo_path / "agent.yaml").write_text(
            "repo: test\nlanguage: python\n",
        )

        memory = await load_memory(
            None,
            project_context,
            mock_executor,
            {},
            layers=["L2"],
        )
        l2_layers = [lyr for lyr in memory.layers if lyr.level == "L2"]
        assert len(l2_layers) == 1
        assert "python" in l2_layers[0].content

    @pytest.mark.asyncio
    async def test_api_failure_graceful(
        self,
        project_context: ProjectContext,
    ) -> None:
        executor = AsyncMock()
        executor.execute = AsyncMock(
            side_effect=Exception("API down"),
        )

        memory = await load_memory(
            "issue-1",
            project_context,
            executor,
            {"issue:issue-1": "page-1"},
        )
        # Should not raise, returns empty memory
        assert isinstance(memory, CascadedMemory)

    @pytest.mark.asyncio
    async def test_selective_layers(
        self,
        project_context: ProjectContext,
        mock_executor: AsyncMock,
    ) -> None:
        """Only requested layers are loaded."""
        page_registry = {
            "scratchpad": "sp-page",
            "issue:issue-1": "issue-page",
        }
        memory = await load_memory(
            "issue-1",
            project_context,
            mock_executor,
            page_registry,
            layers=["L1"],
        )
        # L0 should not be present since we only requested L1
        l0_layers = [lyr for lyr in memory.layers if lyr.level == "L0"]
        assert len(l0_layers) == 0

    @pytest.mark.asyncio
    async def test_l1_loads_scratchpad_and_decisions(
        self,
        project_context: ProjectContext,
        mock_executor: AsyncMock,
    ) -> None:
        page_registry = {
            "scratchpad": "sp-page",
            "decisions": "dec-page",
        }
        memory = await load_memory(
            None,
            project_context,
            mock_executor,
            page_registry,
            layers=["L1"],
        )
        l1_layers = [lyr for lyr in memory.layers if lyr.level == "L1"]
        assert len(l1_layers) == 2
        sources = {lyr.source for lyr in l1_layers}
        assert "project_scratchpad" in sources
        assert "project_decisions" in sources

    @pytest.mark.asyncio
    async def test_tool_result_with_error_skipped(
        self,
        project_context: ProjectContext,
    ) -> None:
        """Tool results with errors are not added as layers."""
        executor = AsyncMock()
        executor.execute = AsyncMock(
            return_value=ToolResult(output="some output", error="fail"),
        )
        memory = await load_memory(
            "issue-1",
            project_context,
            executor,
            {"issue:issue-1": "page-1"},
            layers=["L0"],
        )
        assert len(memory.layers) == 0

    @pytest.mark.asyncio
    async def test_l3_placeholder_no_layers(
        self,
        project_context: ProjectContext,
        mock_executor: AsyncMock,
    ) -> None:
        """L3 is a placeholder and adds nothing."""
        memory = await load_memory(
            None,
            project_context,
            mock_executor,
            {},
            layers=["L3"],
        )
        l3_layers = [lyr for lyr in memory.layers if lyr.level == "L3"]
        assert len(l3_layers) == 0
