"""Select project-scoped MCP tools for chat turns."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import structlog

log = structlog.get_logger(__name__)

LINEAR_TOOLS = {"linear_search", "linear_get_issue", "linear_list_team"}
GITHUB_TOOLS = {"github_search", "github_get_file", "github_list_repo_files"}
NOTION_TOOL_ALIASES = {
    "search": "notion_query",
    "get_page": "notion_get_page",
}


@dataclass
class ToolDescriptor:
    """A selected tool plus its scoped invocation handler."""

    name: str
    description: str
    parameters: dict[str, Any]
    invoke: Callable[[dict[str, Any]], Any]
    server_name: str

    def to_openai_tool(self) -> dict[str, Any]:
        """Return an OpenAI-compatible tool definition."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters or {"type": "object", "properties": {}},
            },
        }


def _config_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


class MCPToolsetSelector:
    """Select and scope MCP tools for a project chat request."""

    def __init__(
        self,
        *,
        project_integration_repo: Any,
        mcp_manager: Any | None = None,
        health_monitor: Any | None = None,
    ) -> None:
        self._integration_repo = project_integration_repo
        self._mcp_manager = mcp_manager
        self._health_monitor = health_monitor

    async def select_for_project(
        self,
        project_id: str | None,
        user_id: str,
    ) -> list[ToolDescriptor]:
        """Return OpenRouter-ready tool descriptors for a project."""
        _ = user_id
        if project_id is None or self._mcp_manager is None:
            return []

        rows = await self._integration_repo.get_by_project(project_id)
        selected: list[ToolDescriptor] = []
        for row in rows:
            integration_type = row.get("integration_type", "")
            config = _config_dict(row.get("config"))
            if integration_type == "linear":
                selected.extend(await self._select_linear_tools(config))
            elif integration_type == "github":
                selected.extend(await self._select_github_tools(config))
            elif integration_type == "notion":
                selected.extend(await self._select_notion_tools(config))
            else:
                log.warning("chat.toolset_unknown_integration", integration_type=integration_type)
        return selected

    async def _is_healthy(self, server_name: str) -> bool:
        if self._health_monitor and hasattr(self._health_monitor, "is_healthy"):
            return bool(await self._health_monitor.is_healthy(server_name))
        if self._mcp_manager and hasattr(self._mcp_manager, "health_check"):
            return bool(await self._mcp_manager.health_check(server_name))
        return True

    async def _tools_for_server(self, server_name: str, allowed: set[str]) -> list[dict[str, Any]]:
        if not await self._is_healthy(server_name):
            return []
        try:
            raw_tools = await self._mcp_manager.discover_tools(server_name)
        except Exception:
            log.warning("chat.toolset_discovery_failed", server=server_name, exc_info=True)
            return []
        return [tool for tool in raw_tools if tool.get("name") in allowed]

    async def _select_linear_tools(self, config: dict[str, Any]) -> list[ToolDescriptor]:
        team_key = (
            config.get("team_key") or config.get("linear_team_id") or config.get("team_id") or ""
        )
        tools = await self._tools_for_server("linear", LINEAR_TOOLS)

        def _invoke(tool_name: str) -> Callable[[dict[str, Any]], Any]:
            async def _inner(args: dict[str, Any]) -> Any:
                scoped = {**args, "team_key": team_key}
                return await self._mcp_manager.call_tool("linear", tool_name, scoped)

            return _inner

        return [
            ToolDescriptor(
                name=tool.get("name", ""),
                description=tool.get("description", ""),
                parameters=tool.get("inputSchema", {}),
                invoke=_invoke(tool.get("name", "")),
                server_name="linear",
            )
            for tool in tools
        ]

    async def _select_notion_tools(self, config: dict[str, Any]) -> list[ToolDescriptor]:
        workspace_id = config.get("workspace_id") or ""
        notion_token = config.get("notion_token") or ""
        if not workspace_id or not notion_token:
            return []

        tools = await self._tools_for_server("notion", set(NOTION_TOOL_ALIASES))

        def _parameters(tool: dict[str, Any]) -> dict[str, Any]:
            parameters = dict(tool.get("inputSchema", {}) or {})
            properties = dict(parameters.get("properties", {}) or {})
            properties.pop("workspace_id", None)
            properties.pop("notion_token", None)
            parameters["properties"] = properties
            required = parameters.get("required")
            if isinstance(required, list):
                parameters["required"] = [
                    item for item in required if item not in {"workspace_id", "notion_token"}
                ]
            return parameters

        def _invoke(tool_name: str) -> Callable[[dict[str, Any]], Any]:
            async def _inner(args: dict[str, Any]) -> Any:
                scoped = {**args, "workspace_id": workspace_id, "notion_token": notion_token}
                return await self._mcp_manager.call_tool("notion", tool_name, scoped)

            return _inner

        return [
            ToolDescriptor(
                name=NOTION_TOOL_ALIASES[tool.get("name", "")],
                description=tool.get("description", ""),
                parameters=_parameters(tool),
                invoke=_invoke(tool.get("name", "")),
                server_name="notion",
            )
            for tool in tools
        ]

    async def _select_github_tools(self, config: dict[str, Any]) -> list[ToolDescriptor]:
        repo_full_name = config.get("repo_full_name") or config.get("repo") or ""
        owner, _, repo = repo_full_name.partition("/")
        owner = config.get("owner") or owner
        repo = config.get("repo_name") or repo
        tools = await self._tools_for_server("github", GITHUB_TOOLS)

        def _invoke(tool_name: str) -> Callable[[dict[str, Any]], Any]:
            async def _inner(args: dict[str, Any]) -> Any:
                scoped = {**args, "owner": owner, "repo": repo}
                return await self._mcp_manager.call_tool("github", tool_name, scoped)

            return _inner

        return [
            ToolDescriptor(
                name=tool.get("name", ""),
                description=tool.get("description", ""),
                parameters=tool.get("inputSchema", {}),
                invoke=_invoke(tool.get("name", "")),
                server_name="github",
            )
            for tool in tools
        ]
