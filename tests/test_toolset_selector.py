"""Tests for project-scoped MCP tool selection."""

from __future__ import annotations

import json
from typing import Any

import pytest

from neura.mcp.toolset_selector import MCPToolsetSelector


class FakeIntegrationRepo:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    async def get_by_project(self, project_id: str) -> list[dict[str, Any]]:
        return [row for row in self.rows if row["project_id"] == project_id]


class FakeMCPManager:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.servers: list[str] = []

    def list_servers(self) -> list[str]:
        return list(self.servers)

    async def health_check(self, server_name: str) -> bool:
        return server_name != "unhealthy"

    async def discover_tools(self, server_name: str) -> list[dict[str, Any]]:
        if server_name == "linear":
            return [
                {"name": "linear_search", "description": "Search", "inputSchema": {}},
                {"name": "list_issues", "description": "List issues", "inputSchema": {}},
                {"name": "foreign_tool", "description": "Skip", "inputSchema": {}},
            ]
        if server_name == "notion":
            return [
                {
                    "name": "search",
                    "description": "Search pages",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "workspace_id": {"type": "string"},
                        },
                        "required": ["query", "workspace_id"],
                    },
                },
                {
                    "name": "get_page",
                    "description": "Read page",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "page_id": {"type": "string"},
                            "workspace_id": {"type": "string"},
                        },
                        "required": ["page_id", "workspace_id"],
                    },
                },
                {"name": "create_page", "description": "Skip write", "inputSchema": {}},
            ]
        if server_name == "design-system":
            return [
                {
                    "name": "search_components",
                    "description": "Search components",
                    "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}},
                },
                {"name": "create_component", "description": "Skip write", "inputSchema": {}},
            ]
        return [{"name": "github_get_file", "description": "Read", "inputSchema": {}}]

    async def call_tool(self, server_name: str, tool_name: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((server_name, tool_name, arguments))
        return {"ok": True}


@pytest.mark.asyncio
async def test_personal_chat_returns_empty_tool_list() -> None:
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo([]),
        mcp_manager=FakeMCPManager(),
    )

    assert await selector.select_for_project(None, "u1") == []


@pytest.mark.asyncio
async def test_linear_args_are_forced_to_project_team() -> None:
    manager = FakeMCPManager()
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo(
            [
                {
                    "project_id": "p1",
                    "integration_type": "linear",
                    "config": json.dumps({"team_key": "SAI"}),
                }
            ]
        ),
        mcp_manager=manager,
    )

    tools = await selector.select_for_project("p1", "u1")
    await tools[0].invoke({"query": "bug", "team_key": "OTHER"})

    assert tools[0].name == "linear_search"
    assert manager.calls == [("linear", "linear_search", {"query": "bug", "team_key": "SAI"})]


@pytest.mark.asyncio
async def test_github_args_are_forced_to_project_repo() -> None:
    manager = FakeMCPManager()
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo(
            [
                {
                    "project_id": "p1",
                    "integration_type": "github",
                    "config": {"repo_full_name": "abhirupghosh/neura"},
                }
            ]
        ),
        mcp_manager=manager,
    )

    tools = await selector.select_for_project("p1", "u1")
    await tools[0].invoke({"path": "README.md", "owner": "bad", "repo": "other"})

    assert manager.calls == [
        (
            "github",
            "github_get_file",
            {"path": "README.md", "owner": "abhirupghosh", "repo": "neura"},
        )
    ]


@pytest.mark.asyncio
async def test_notion_tools_are_aliased_and_forced_to_workspace() -> None:
    manager = FakeMCPManager()
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo(
            [
                {
                    "project_id": "p1",
                    "integration_type": "notion",
                    "config": {
                        "workspace_id": "ws-123",
                        "workspace_name": "Neura",
                        "notion_token": "secret",
                    },
                }
            ]
        ),
        mcp_manager=manager,
    )

    tools = await selector.select_for_project("p1", "u1")
    names = [tool.name for tool in tools]
    await tools[0].invoke({"query": "roadmap", "workspace_id": "bad"})

    assert names == ["notion_query", "notion_get_page"]
    assert "workspace_id" not in tools[0].parameters["properties"]
    assert "notion_token" not in tools[0].parameters["properties"]
    assert tools[0].parameters["required"] == ["query"]
    assert manager.calls == [
        (
            "notion",
            "search",
            {"query": "roadmap", "workspace_id": "ws-123", "notion_token": "secret"},
        )
    ]


@pytest.mark.asyncio
async def test_notion_tools_require_token() -> None:
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo(
            [
                {
                    "project_id": "p1",
                    "integration_type": "notion",
                    "config": {"workspace_id": "ws-123", "workspace_name": "Neura"},
                }
            ]
        ),
        mcp_manager=FakeMCPManager(),
    )

    assert await selector.select_for_project("p1", "u1") == []


@pytest.mark.asyncio
async def test_personal_chat_gets_connected_read_only_source_tools() -> None:
    manager = FakeMCPManager()
    manager.servers = ["design-system"]
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo([]),
        mcp_manager=manager,
    )

    tools = await selector.select_for_project(None, "u1")
    await tools[0].invoke({"query": "button"})

    assert [tool.name for tool in tools] == ["design_system_search_components"]
    assert manager.calls == [("design-system", "search_components", {"query": "button"})]


@pytest.mark.asyncio
async def test_personal_chat_gets_org_wide_linear_and_notion_tools() -> None:
    manager = FakeMCPManager()
    manager.servers = ["linear", "notion"]
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo([]),
        mcp_manager=manager,
    )

    tools = await selector.select_for_project(None, "u1")
    names = [tool.name for tool in tools]
    await tools[names.index("linear_list_issues")].invoke({"query": "bug"})
    await tools[names.index("notion_query")].invoke({"query": "meeting"})

    assert names == [
        "linear_search",
        "linear_list_issues",
        "notion_query",
        "notion_get_page",
    ]
    assert manager.calls == [
        ("linear", "list_issues", {"query": "bug"}),
        ("notion", "search", {"query": "meeting"}),
    ]
