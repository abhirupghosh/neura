"""Tests for NotionScopeGuard (NEURA-336)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.notion.guard import NotionScopeGuard
from neura.projects.context import ProjectContext


@pytest.fixture
def project_context() -> ProjectContext:
    return ProjectContext(
        project_id="proj-1",
        notion_root_page_id="root-page",
        linear_project_id="lin-1",
        allowed_notion_page_ids=frozenset({"allowed-page-1", "allowed-page-2"}),
        repo_bindings=(),
    )


class TestNotionScopeGuard:
    @pytest.mark.asyncio
    async def test_root_page_in_scope(
        self, project_context: ProjectContext
    ) -> None:
        guard = NotionScopeGuard(project_context)
        assert await guard.is_in_scope("root-page") is True

    @pytest.mark.asyncio
    async def test_allowlisted_page_in_scope(
        self, project_context: ProjectContext
    ) -> None:
        guard = NotionScopeGuard(project_context)
        assert await guard.is_in_scope("allowed-page-1") is True

    @pytest.mark.asyncio
    async def test_random_page_out_of_scope_no_client(
        self, project_context: ProjectContext
    ) -> None:
        guard = NotionScopeGuard(project_context)
        assert await guard.is_in_scope("random-page-xyz") is False

    @pytest.mark.asyncio
    async def test_direct_child_of_root_in_scope(
        self, project_context: ProjectContext
    ) -> None:
        client = AsyncMock()
        client.call_tool = AsyncMock(
            return_value={"parent": {"page_id": "root-page"}}
        )
        guard = NotionScopeGuard(project_context, notion_client=client)
        assert await guard.is_in_scope("child-page") is True

    @pytest.mark.asyncio
    async def test_deep_descendant_in_scope(
        self, project_context: ProjectContext
    ) -> None:
        """Grandchild -> child -> root should be in scope."""

        async def mock_call_tool(
            server_name: str,
            tool_name: str,
            arguments: dict[str, str],
        ) -> dict[str, dict[str, str]]:
            page_id = arguments["page_id"]
            if page_id == "grandchild":
                return {"parent": {"page_id": "child"}}
            if page_id == "child":
                return {"parent": {"page_id": "root-page"}}
            return {"parent": {}}

        client = AsyncMock()
        client.call_tool = mock_call_tool
        guard = NotionScopeGuard(project_context, notion_client=client)
        assert await guard.is_in_scope("grandchild") is True

    @pytest.mark.asyncio
    async def test_cache_prevents_duplicate_calls(
        self, project_context: ProjectContext
    ) -> None:
        client = AsyncMock()
        client.call_tool = AsyncMock(
            return_value={"parent": {"page_id": "root-page"}}
        )
        guard = NotionScopeGuard(project_context, notion_client=client)

        # Call twice for same page
        await guard.is_in_scope("child-page")
        await guard.is_in_scope("child-page")

        # Should only call API once (second call uses cache)
        assert client.call_tool.call_count == 1

    @pytest.mark.asyncio
    async def test_api_error_returns_false(
        self, project_context: ProjectContext
    ) -> None:
        client = AsyncMock()
        client.call_tool = AsyncMock(side_effect=Exception("API error"))
        guard = NotionScopeGuard(project_context, notion_client=client)
        assert await guard.is_in_scope("some-page") is False

    @pytest.mark.asyncio
    async def test_unrelated_page_out_of_scope(
        self, project_context: ProjectContext
    ) -> None:
        """Page whose ancestry doesn't lead to root."""
        client = AsyncMock()
        client.call_tool = AsyncMock(
            return_value={"parent": {}}  # No parent page_id -> top of tree
        )
        guard = NotionScopeGuard(project_context, notion_client=client)
        assert await guard.is_in_scope("unrelated-page") is False

    @pytest.mark.asyncio
    async def test_extract_parent_id_from_string_response(
        self, project_context: ProjectContext
    ) -> None:
        """Guard should handle JSON string responses from API."""
        import json

        client = AsyncMock()
        client.call_tool = AsyncMock(
            return_value=json.dumps(
                {"parent": {"page_id": "root-page"}}
            )
        )
        guard = NotionScopeGuard(project_context, notion_client=client)
        assert await guard.is_in_scope("string-response-page") is True

    @pytest.mark.asyncio
    async def test_extract_parent_id_returns_none_for_invalid(
        self,
    ) -> None:
        """_extract_parent_id should return None for unrecognized input."""
        assert NotionScopeGuard._extract_parent_id(12345) is None
        assert NotionScopeGuard._extract_parent_id("not-json") is None
        assert NotionScopeGuard._extract_parent_id(None) is None
