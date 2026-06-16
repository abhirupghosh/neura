"""Select project-scoped MCP tools for chat turns."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import structlog

from neura.config import get_settings
from neura.errors import CredentialDecryptionError
from neura.notion import NotionClient, build_notion_tools
from neura.notion.crypto import decrypt_token as decrypt_notion_token
from neura.parallel import ParallelClient, build_parallel_tools

log = structlog.get_logger(__name__)

LINEAR_TOOLS = {
    "linear_search",
    "linear_get_issue",
    "linear_list_team",
    "list_issues",
    "get_issue",
    "list_comments",
    "list_documents",
    "get_document",
}
GITHUB_TOOLS = {
    "github_search",
    "github_get_file",
    "github_list_repo_files",
    "search_code",
    "search_repositories",
    "get_file_contents",
    "list_commits",
    "list_issues",
    "get_issue",
    "list_pull_requests",
    "get_pull_request",
}
GREPTILE_TOOLS = {"search_custom_context", "list_pull_requests"}
SENTRY_TOOLS = {"search_issues", "get_issue_details"}
# Notion tools are served by the native client in neura/notion, not by the
# upstream stdio MCP. The set of LLM-facing names is whatever
# build_notion_tools() emits; kept here for documentation only.
NOTION_LLM_TOOL_NAMES = {
    "notion_query",
    "notion_read_page",
    "notion_get_page",
    "notion_get_block_children",
    "notion_get_database",
    "notion_query_database",
}
# Parallel.ai web search is served by the native client in neura/parallel,
# not by any MCP subprocess. Surfaced whenever the org-wide
# PARALLEL_API_KEY is configured. Kept here for documentation only.
PARALLEL_LLM_TOOL_NAMES = {"web_search"}
DESIGN_SYSTEM_TOOLS = {
    "search_components",
    "get_component",
    "list_components",
    "get_section",
    "list_sections",
    "get_screen",
    "list_screens",
    "get_page",
    "list_pages",
    "get_flow",
    "list_flows",
    "list_tokens",
    "get_token",
    "list_token_families",
    "search_schema_docs",
    "get_schema_field",
    "fetch_docs",
}
AGENT_MEMORY_TOOLS = {"search_learnings", "list_learnings_for_pr", "get_learning"}
PR_EVIDENCE_TOOLS = {"get_pr_context", "list_evidence", "get_evidence"}
READ_SOURCE_TOOLS_BY_SERVER = {
    "linear": LINEAR_TOOLS,
    "github": GITHUB_TOOLS,
    "greptile": GREPTILE_TOOLS,
    "sentry": SENTRY_TOOLS,
    "design-system": DESIGN_SYSTEM_TOOLS,
    "agent-memory": AGENT_MEMORY_TOOLS,
    "pr-evidence": PR_EVIDENCE_TOOLS,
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
        if self._mcp_manager is None:
            return []

        selected: list[ToolDescriptor] = []
        suppress_global_notion = False
        if project_id is not None:
            project_tools, integration_types = await self._select_project_integrations(project_id)
            selected.extend(project_tools)
            suppress_global_notion = "notion" in integration_types
        selected.extend(
            await self._select_connected_source_tools(
                include_global_notion=not suppress_global_notion
            )
        )
        return _dedupe_tools(selected)

    async def _select_project_integrations(
        self, project_id: str
    ) -> tuple[list[ToolDescriptor], set[str]]:
        rows = await self._integration_repo.get_by_project(project_id)
        selected: list[ToolDescriptor] = []
        integration_types: set[str] = set()
        for row in rows:
            integration_type = row.get("integration_type", "")
            if integration_type:
                integration_types.add(str(integration_type))
            config = _config_dict(row.get("config"))
            if integration_type == "linear":
                selected.extend(await self._select_linear_tools(config))
            elif integration_type == "github":
                selected.extend(await self._select_github_tools(config))
            elif integration_type == "notion":
                selected.extend(
                    await self._select_notion_tools(
                        config,
                        encrypted_token=row.get("notion_token_encrypted"),
                    )
                )
            else:
                log.warning("chat.toolset_unknown_integration", integration_type=integration_type)
        return selected, integration_types

    async def _select_connected_source_tools(
        self,
        *,
        include_global_notion: bool = True,
    ) -> list[ToolDescriptor]:
        selected: list[ToolDescriptor] = []
        # Notion is served natively (no MCP subprocess) — surfaced whenever the
        # org-wide NOTION_TOKEN is configured, independent of MCP state.
        if include_global_notion:
            selected.extend(await self._select_global_notion_tools())
        # Parallel web search is likewise native and org-wide — surfaced
        # whenever PARALLEL_API_KEY is configured.
        selected.extend(self._select_global_parallel_tools())
        if self._mcp_manager is None or not hasattr(self._mcp_manager, "list_servers"):
            return selected
        for server_name in self._mcp_manager.list_servers():
            allowed = READ_SOURCE_TOOLS_BY_SERVER.get(server_name)
            if not allowed:
                continue
            if server_name == "linear":
                selected.extend(await self._select_global_linear_tools())
            else:
                selected.extend(await self._select_passthrough_tools(server_name, allowed))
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

    async def _select_global_linear_tools(self) -> list[ToolDescriptor]:
        tools = await self._tools_for_server("linear", LINEAR_TOOLS)

        def _tool_name(raw_name: str) -> str:
            return raw_name if raw_name.startswith("linear_") else f"linear_{raw_name}"

        def _invoke(tool_name: str) -> Callable[[dict[str, Any]], Any]:
            async def _inner(args: dict[str, Any]) -> Any:
                return await self._mcp_manager.call_tool("linear", tool_name, args)

            return _inner

        return [
            ToolDescriptor(
                name=_tool_name(tool.get("name", "")),
                description=tool.get("description", ""),
                parameters=tool.get("inputSchema", {}),
                invoke=_invoke(tool.get("name", "")),
                server_name="linear",
            )
            for tool in tools
        ]

    def _resolve_notion_token(
        self,
        config: dict[str, Any] | None = None,
        encrypted_token: str | None = None,
    ) -> str:
        # Per-project Notion tokens win over the org-wide NOTION_TOKEN env so
        # workspace-scoped integrations stay isolated.
        if encrypted_token:
            try:
                return decrypt_notion_token(encrypted_token)
            except CredentialDecryptionError:
                log.warning("chat.notion_token_decrypt_failed", exc_info=True)
                return ""
        if config is not None:
            project_token = config.get("notion_token")
            if isinstance(project_token, str) and project_token:
                return project_token
            return ""
        return get_settings().NOTION_TOKEN or ""

    def _build_notion_tool_descriptors(self, token: str) -> list[ToolDescriptor]:
        if not token:
            return []
        try:
            client = NotionClient(token)
        except ValueError:
            return []
        return [
            ToolDescriptor(
                name=tool["name"],
                description=tool["description"],
                parameters=tool["parameters"],
                invoke=tool["invoke"],
                server_name="notion",
            )
            for tool in build_notion_tools(client)
        ]

    async def _select_notion_tools(
        self,
        config: dict[str, Any],
        encrypted_token: str | None = None,
    ) -> list[ToolDescriptor]:
        token = self._resolve_notion_token(config, encrypted_token=encrypted_token)
        return self._build_notion_tool_descriptors(token)

    async def _select_global_notion_tools(self) -> list[ToolDescriptor]:
        token = self._resolve_notion_token()
        return self._build_notion_tool_descriptors(token)

    def _select_global_parallel_tools(self) -> list[ToolDescriptor]:
        api_key = get_settings().PARALLEL_API_KEY or ""
        if not api_key:
            return []
        try:
            client = ParallelClient(api_key)
        except ValueError:
            return []
        return [
            ToolDescriptor(
                name=tool["name"],
                description=tool["description"],
                parameters=tool["parameters"],
                invoke=tool["invoke"],
                server_name="parallel",
            )
            for tool in build_parallel_tools(client)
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

    async def _select_passthrough_tools(
        self,
        server_name: str,
        allowed: set[str],
    ) -> list[ToolDescriptor]:
        tools = await self._tools_for_server(server_name, allowed)

        def _invoke(tool_name: str) -> Callable[[dict[str, Any]], Any]:
            async def _inner(args: dict[str, Any]) -> Any:
                return await self._mcp_manager.call_tool(server_name, tool_name, args)

            return _inner

        return [
            ToolDescriptor(
                name=f"{server_name.replace('-', '_')}_{tool.get('name', '')}",
                description=tool.get("description", ""),
                parameters=tool.get("inputSchema", {}),
                invoke=_invoke(tool.get("name", "")),
                server_name=server_name,
            )
            for tool in tools
        ]


def _dedupe_tools(tools: list[ToolDescriptor]) -> list[ToolDescriptor]:
    seen: set[str] = set()
    deduped: list[ToolDescriptor] = []
    for tool in tools:
        if tool.name in seen:
            continue
        seen.add(tool.name)
        deduped.append(tool)
    return deduped
