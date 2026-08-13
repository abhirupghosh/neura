"""Tests for project-scoped MCP tool selection."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import respx

from neura.config import Settings, get_settings
from neura.errors import CredentialDecryptionError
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
        if server_name == "agent-workbench":
            return [
                {
                    "name": "search_learnings",
                    "description": "Search learnings",
                    "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}},
                },
                {
                    "name": "get_context",
                    "description": "PR/ticket context",
                    "inputSchema": {},
                },
                {"name": "list_evidence", "description": "List evidence", "inputSchema": {}},
                {"name": "get_evidence", "description": "Get evidence", "inputSchema": {}},
                {"name": "record_learning", "description": "Skip write", "inputSchema": {}},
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
async def test_linear_bindings_yield_no_linear_tools() -> None:
    """Phase D: Linear MCP is not surfaced even if a legacy binding remains."""
    manager = FakeMCPManager()
    manager.servers = ["linear"]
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
    names = [tool.name for tool in tools]
    assert not any(n.startswith("linear_") for n in names)
    assert manager.calls == []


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
async def test_project_notion_integration_uses_native_tools_and_project_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Project-scoped Notion tokens override the org-wide one. Verifies the
    # native NotionClient picks up the per-integration token.
    monkeypatch.setattr(
        "neura.mcp.toolset_selector.get_settings",
        lambda: Settings(_env_file=None, NOTION_TOKEN="org-wide-token"),
    )
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo(
            [
                {
                    "project_id": "p1",
                    "integration_type": "notion",
                    "notion_token_encrypted": "ciphertext",
                    "config": {
                        "workspace_id": "ws-123",
                        "workspace_name": "Neura",
                    },
                }
            ]
        ),
        mcp_manager=FakeMCPManager(),
    )

    monkeypatch.setattr(
        "neura.mcp.toolset_selector.decrypt_notion_token",
        lambda ciphertext: "project-secret",
    )

    tools = await selector.select_for_project("p1", "u1")
    names = [tool.name for tool in tools]

    assert names == [
        "notion_query",
        "notion_read_page",
        "notion_get_page",
        "notion_get_block_children",
        "notion_get_database",
        "notion_query_database",
    ]
    # All Notion descriptors are tagged with the native server name, not MCP.
    assert all(t.server_name == "notion" for t in tools)
    # Schemas no longer carry workspace_id/notion_token plumbing.
    properties = tools[0].parameters["properties"]
    assert "workspace_id" not in properties
    assert "notion_token" not in properties
    assert tools[0].parameters["required"] == ["query"]

    # Invoking the search tool hits the real Notion REST endpoint via httpx.
    with respx.mock(base_url="https://api.notion.com/v1") as router:
        route = router.post("/search").mock(
            return_value=httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "object": "page",
                            "id": "page-1",
                            "url": "https://www.notion.so/page-1",
                            "last_edited_time": "2026-05-01T00:00:00Z",
                            "properties": {
                                "Name": {
                                    "type": "title",
                                    "title": [{"plain_text": "Q2 OKRs"}],
                                }
                            },
                        }
                    ]
                },
            )
        )
        result = await tools[0].invoke({"query": "roadmap"})

    assert route.called
    # Per-project token overrode the org-wide one in the Authorization header.
    assert route.calls.last.request.headers["authorization"] == "Bearer project-secret"
    assert result["results"] == [
        {
            "id": "page-1",
            "object": "page",
            "url": "https://www.notion.so/page-1",
            "title": "Q2 OKRs",
            "last_edited_time": "2026-05-01T00:00:00Z",
            "created_time": None,
            "parent": None,
        }
    ]


@pytest.mark.asyncio
async def test_notion_tools_require_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "neura.mcp.toolset_selector.get_settings",
        lambda: Settings(_env_file=None, NOTION_TOKEN=""),
    )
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
async def test_project_notion_decrypt_failure_does_not_use_org_wide_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "neura.mcp.toolset_selector.get_settings",
        lambda: Settings(_env_file=None, NOTION_TOKEN="org-wide-token"),
    )

    def _raise_decrypt_failure(ciphertext: str) -> str:
        raise CredentialDecryptionError("failed")

    monkeypatch.setattr(
        "neura.mcp.toolset_selector.decrypt_notion_token",
        _raise_decrypt_failure,
    )
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo(
            [
                {
                    "project_id": "p1",
                    "integration_type": "notion",
                    "notion_token_encrypted": "bad-ciphertext",
                    "config": {"workspace_id": "ws-123", "workspace_name": "Neura"},
                }
            ]
        ),
        mcp_manager=FakeMCPManager(),
    )

    tools = await selector.select_for_project("p1", "u1")

    assert [tool.name for tool in tools] == []


@pytest.mark.asyncio
async def test_project_notion_binding_without_token_does_not_use_org_wide_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "neura.mcp.toolset_selector.get_settings",
        lambda: Settings(_env_file=None, NOTION_TOKEN="org-wide-token"),
    )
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

    tools = await selector.select_for_project("p1", "u1")

    assert [tool.name for tool in tools] == []


@pytest.mark.asyncio
async def test_project_without_notion_binding_gets_org_wide_notion_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "neura.mcp.toolset_selector.get_settings",
        lambda: Settings(_env_file=None, NOTION_TOKEN="org-wide-token"),
    )
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo(
            [
                {
                    "project_id": "p1",
                    "integration_type": "github",
                    "config": {"repo_full_name": "owner/repo", "repo_id": 42},
                }
            ]
        ),
        mcp_manager=FakeMCPManager(),
    )

    tools = await selector.select_for_project("p1", "u1")
    names = [tool.name for tool in tools]

    assert "notion_query" in names
    assert "notion_get_page" in names


@pytest.mark.asyncio
async def test_personal_chat_gets_connected_read_only_source_tools() -> None:
    manager = FakeMCPManager()
    manager.servers = ["agent-workbench"]
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo([]),
        mcp_manager=manager,
    )

    tools = await selector.select_for_project(None, "u1")
    names = [tool.name for tool in tools]
    assert "agent_workbench_search_learnings" in names
    assert "agent_workbench_get_context" in names
    assert "agent_workbench_list_evidence" in names
    assert "agent_workbench_get_evidence" in names
    assert "agent_workbench_record_learning" not in names
    search = next(tool for tool in tools if tool.name == "agent_workbench_search_learnings")
    await search.invoke({"query": "button"})
    assert manager.calls == [("agent-workbench", "search_learnings", {"query": "button"})]


@pytest.mark.asyncio
async def test_personal_chat_gets_native_notion_tools_without_linear(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Phase D: Linear MCP is gone; personal chat still gets native Notion.
    monkeypatch.setattr(
        "neura.mcp.toolset_selector.get_settings",
        lambda: Settings(_env_file=None, NOTION_TOKEN="org-wide-token"),
    )
    manager = FakeMCPManager()
    manager.servers = ["linear"]
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo([]),
        mcp_manager=manager,
    )

    tools = await selector.select_for_project(None, "u1")
    names = [tool.name for tool in tools]

    with respx.mock(base_url="https://api.notion.com/v1") as router:
        router.post("/search").mock(return_value=httpx.Response(200, json={"results": []}))
        await tools[names.index("notion_query")].invoke({"query": "meeting"})

    assert not any(n.startswith("linear_") for n in names)
    assert "notion_query" in names
    assert "notion_get_page" in names
    assert "notion_query_database" in names
    assert not any(call[0] == "linear" for call in manager.calls)
    assert not any(call[0] == "notion" for call in manager.calls)


@pytest.mark.asyncio
async def test_parallel_web_search_surfaced_when_api_key_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "neura.mcp.toolset_selector.get_settings",
        lambda: Settings(_env_file=None, PARALLEL_API_KEY="pk-test"),
    )
    manager = FakeMCPManager()
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo([]),
        mcp_manager=manager,
    )

    tools = await selector.select_for_project(None, "u1")
    names = [tool.name for tool in tools]
    assert "web_search" in names

    web = tools[names.index("web_search")]
    assert web.server_name == "parallel"
    with respx.mock(base_url="https://api.parallel.ai/v1beta") as router:
        router.post("/search").mock(return_value=httpx.Response(200, json={"results": []}))
        result = await web.invoke({"query": "news", "depth": "deep"})
    # Native client bypasses the MCP manager entirely.
    assert not any(call[0] == "parallel" for call in manager.calls)
    assert result["depth"] == "deep"


@pytest.mark.asyncio
async def test_parallel_web_search_absent_without_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "neura.mcp.toolset_selector.get_settings",
        lambda: Settings(_env_file=None, PARALLEL_API_KEY=""),
    )
    selector = MCPToolsetSelector(
        project_integration_repo=FakeIntegrationRepo([]),
        mcp_manager=FakeMCPManager(),
    )

    tools = await selector.select_for_project(None, "u1")
    assert "web_search" not in [tool.name for tool in tools]


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Any:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
