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

    async def health_check(self, server_name: str) -> bool:
        return server_name != "unhealthy"

    async def discover_tools(self, server_name: str) -> list[dict[str, Any]]:
        if server_name == "linear":
            return [
                {"name": "linear_search", "description": "Search", "inputSchema": {}},
                {"name": "foreign_tool", "description": "Skip", "inputSchema": {}},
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
