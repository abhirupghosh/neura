from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from neura.notion.scaffold import (
    SCAFFOLD_PAGES,
    _extract_page_id,
    _parse_children,
    scaffold_notion_project,
)
from neura.projects.context import ProjectContext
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


def _make_executor(side_effect):  # noqa: ANN001, ANN202
    """Build an AsyncMock executor with the given side_effect."""
    executor = AsyncMock()
    executor.execute = AsyncMock(side_effect=side_effect)
    return executor


class TestScaffoldNotionProject:
    @pytest.mark.asyncio
    async def test_creates_all_pages(
        self, project_context: ProjectContext
    ) -> None:
        call_idx = 0

        async def side_effect(
            tool_name: str,
            arguments: dict | None = None,
            session_id: str | None = None,
        ) -> ToolResult:
            nonlocal call_idx
            call_idx += 1
            if tool_name == "get_block_children":
                return ToolResult(
                    output=json.dumps({"results": []})
                )
            if tool_name == "create_page":
                return ToolResult(
                    output=json.dumps({"id": f"page-{call_idx}"})
                )
            return ToolResult(output="ok")

        executor = _make_executor(side_effect)

        result = await scaffold_notion_project(
            "root-page", project_context, executor
        )
        assert len(result) == len(SCAFFOLD_PAGES)
        for page_name in SCAFFOLD_PAGES:
            assert page_name in result

    @pytest.mark.asyncio
    async def test_idempotent_skips_existing(
        self, project_context: ProjectContext
    ) -> None:
        """Re-run should not create duplicates."""
        existing_children = {
            "results": [
                {
                    "type": "child_page",
                    "child_page": {"title": "Scratchpad"},
                    "id": "sp-1",
                },
                {
                    "type": "child_page",
                    "child_page": {"title": "Decisions (ADR)"},
                    "id": "dec-1",
                },
                {
                    "type": "child_page",
                    "child_page": {"title": "Run Journal"},
                    "id": "rj-1",
                },
                {
                    "type": "child_page",
                    "child_page": {"title": "Issue Scratchpads"},
                    "id": "is-1",
                },
                {
                    "type": "child_page",
                    "child_page": {"title": "Repo Notes"},
                    "id": "rn-1",
                },
            ]
        }

        call_count = 0

        async def side_effect(
            tool_name: str,
            arguments: dict | None = None,
            session_id: str | None = None,
        ) -> ToolResult:
            nonlocal call_count
            call_count += 1
            if tool_name == "get_block_children":
                return ToolResult(
                    output=json.dumps(existing_children)
                )
            return ToolResult(
                output=json.dumps({"id": f"new-{call_count}"})
            )

        executor = _make_executor(side_effect)

        result = await scaffold_notion_project(
            "root-page", project_context, executor
        )
        assert result["Scratchpad"] == "sp-1"
        assert result["Decisions (ADR)"] == "dec-1"
        assert result["Run Journal"] == "rj-1"
        assert result["Issue Scratchpads"] == "is-1"
        assert result["Repo Notes"] == "rn-1"
        # Only 1 call (get_block_children), no create_page calls
        assert call_count == 1

    @pytest.mark.asyncio
    async def test_handles_create_failure(
        self, project_context: ProjectContext
    ) -> None:
        async def side_effect(
            tool_name: str,
            arguments: dict | None = None,
            session_id: str | None = None,
        ) -> ToolResult:
            if tool_name == "get_block_children":
                return ToolResult(
                    output=json.dumps({"results": []})
                )
            if tool_name == "create_page":
                return ToolResult(error="API error")
            return ToolResult(output="ok")

        executor = _make_executor(side_effect)

        result = await scaffold_notion_project(
            "root-page", project_context, executor
        )
        # All pages failed to create
        assert len(result) == 0

    @pytest.mark.asyncio
    async def test_partial_existing_pages(
        self, project_context: ProjectContext
    ) -> None:
        """Only missing pages should be created."""
        existing_children = {
            "results": [
                {
                    "type": "child_page",
                    "child_page": {"title": "Scratchpad"},
                    "id": "sp-1",
                },
                {
                    "type": "child_page",
                    "child_page": {"title": "Run Journal"},
                    "id": "rj-1",
                },
            ]
        }

        create_calls: list[str] = []

        async def side_effect(
            tool_name: str,
            arguments: dict | None = None,
            session_id: str | None = None,
        ) -> ToolResult:
            if tool_name == "get_block_children":
                return ToolResult(
                    output=json.dumps(existing_children)
                )
            if tool_name == "create_page":
                title = (
                    arguments.get("properties", {})
                    .get("title", [{}])[0]
                    .get("text", {})
                    .get("content", "")
                )
                create_calls.append(title)
                return ToolResult(
                    output=json.dumps({"id": f"new-{title}"})
                )
            return ToolResult(output="ok")

        executor = _make_executor(side_effect)

        result = await scaffold_notion_project(
            "root-page", project_context, executor
        )
        # Existing pages preserved
        assert result["Scratchpad"] == "sp-1"
        assert result["Run Journal"] == "rj-1"
        # Missing pages created
        assert "Decisions (ADR)" in create_calls
        assert "Issue Scratchpads" in create_calls
        assert "Repo Notes" in create_calls
        assert len(create_calls) == 3
        assert len(result) == 5

    @pytest.mark.asyncio
    async def test_uses_tool_executor(
        self, project_context: ProjectContext
    ) -> None:
        """Verify scaffold uses tool_executor (not raw API)."""
        call_idx = 0

        async def side_effect(
            tool_name: str,
            arguments: dict | None = None,
            session_id: str | None = None,
        ) -> ToolResult:
            nonlocal call_idx
            call_idx += 1
            if tool_name == "get_block_children":
                return ToolResult(
                    output=json.dumps({"results": []})
                )
            return ToolResult(
                output=json.dumps({"id": f"p-{call_idx}"})
            )

        executor = _make_executor(side_effect)

        await scaffold_notion_project(
            "root-page", project_context, executor
        )
        # First call should be get_block_children to check existing
        first_call = executor.execute.call_args_list[0]
        assert first_call[0][0] == "get_block_children"

    @pytest.mark.asyncio
    async def test_handles_get_children_error(
        self, project_context: ProjectContext
    ) -> None:
        """If listing children fails, all pages are created."""
        call_idx = 0

        async def side_effect(
            tool_name: str,
            arguments: dict | None = None,
            session_id: str | None = None,
        ) -> ToolResult:
            nonlocal call_idx
            call_idx += 1
            if tool_name == "get_block_children":
                return ToolResult(error="Network error")
            if tool_name == "create_page":
                return ToolResult(
                    output=json.dumps({"id": f"p-{call_idx}"})
                )
            return ToolResult(output="ok")

        executor = _make_executor(side_effect)

        result = await scaffold_notion_project(
            "root-page", project_context, executor
        )
        # All pages should be created since we couldn't check existing
        assert len(result) == len(SCAFFOLD_PAGES)


class TestParseHelpers:
    def test_parse_children_basic(self) -> None:
        output = json.dumps(
            {
                "results": [
                    {
                        "type": "child_page",
                        "child_page": {"title": "Page 1"},
                        "id": "id-1",
                    },
                    {
                        "type": "child_page",
                        "child_page": {"title": "Page 2"},
                        "id": "id-2",
                    },
                ]
            }
        )
        result = _parse_children(output)
        assert result == {"Page 1": "id-1", "Page 2": "id-2"}

    def test_parse_children_empty(self) -> None:
        output = json.dumps({"results": []})
        assert _parse_children(output) == {}

    def test_parse_children_non_child_page(self) -> None:
        output = json.dumps(
            {
                "results": [
                    {"type": "paragraph", "id": "id-1"},
                    {
                        "type": "child_page",
                        "child_page": {"title": "Real Page"},
                        "id": "id-2",
                    },
                ]
            }
        )
        result = _parse_children(output)
        assert result == {"Real Page": "id-2"}

    def test_parse_children_invalid_json(self) -> None:
        assert _parse_children("not json") == {}

    def test_extract_page_id_json(self) -> None:
        output = json.dumps({"id": "abc-123"})
        assert _extract_page_id(output) == "abc-123"

    def test_extract_page_id_page_id_key(self) -> None:
        output = json.dumps({"page_id": "xyz-789"})
        assert _extract_page_id(output) == "xyz-789"

    def test_extract_page_id_string(self) -> None:
        assert _extract_page_id("abc-def-123") == "abc-def-123"

    def test_extract_page_id_no_dash(self) -> None:
        """A string without dashes should not be treated as an ID."""
        assert _extract_page_id("noid") is None

    def test_extract_page_id_invalid_json(self) -> None:
        assert _extract_page_id("not json at all!!!") is None

    def test_extract_page_id_none_in_dict(self) -> None:
        output = json.dumps({"other_key": "value"})
        assert _extract_page_id(output) is None
