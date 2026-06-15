"""MCP client manager -- manages connections to all MCP servers."""

from __future__ import annotations

from typing import Any

import structlog

from neura.errors import MCPError
from neura.mcp.server_config import MCPServerConfig
from neura.mcp.transport import HttpTransport, MCPTransport, StdioTransport

logger = structlog.get_logger(__name__)


class MCPClientManager:
    """Manages MCP server connections and tool discovery."""

    def __init__(self) -> None:
        self._transports: dict[str, MCPTransport] = {}
        self._configs: dict[str, MCPServerConfig] = {}

    async def start_server(self, config: MCPServerConfig) -> None:
        """Start a single MCP server connection."""
        transport = self._create_transport(config)
        await transport.start()
        self._transports[config.name] = transport
        self._configs[config.name] = config
        logger.info("mcp.server_started", name=config.name, transport=config.transport)

    async def start_all(self, configs: list[MCPServerConfig]) -> None:
        """Start all configured MCP server connections."""
        for config in configs:
            try:
                await self.start_server(config)
            except Exception as e:
                logger.error("mcp.server_start_failed", name=config.name, error=str(e))

    async def stop_all(self) -> None:
        """Stop all MCP server connections."""
        for name, transport in self._transports.items():
            try:
                await transport.stop()
                logger.info("mcp.server_stopped", name=name)
            except Exception as e:
                logger.error("mcp.server_stop_failed", name=name, error=str(e))
        self._transports.clear()
        self._configs.clear()

    async def call_tool(
        self, server_name: str, tool_name: str, arguments: dict[str, Any] | None = None
    ) -> Any:
        """Call a tool on a specific MCP server."""
        transport = self._transports.get(server_name)
        if not transport:
            raise MCPError(f"MCP server '{server_name}' not connected")
        return await transport.send_request(
            "tools/call",
            {"name": tool_name, "arguments": arguments or {}},
        )

    async def discover_tools(self, server_name: str) -> list[dict[str, Any]]:
        """Discover available tools from an MCP server."""
        transport = self._transports.get(server_name)
        if not transport:
            raise MCPError(f"MCP server '{server_name}' not connected")
        result = await transport.send_request("tools/list")
        if isinstance(result, dict):
            return result.get("tools", [])
        return result if isinstance(result, list) else []

    async def health_check(self, server_name: str) -> bool:
        """Check if an MCP server is healthy."""
        transport = self._transports.get(server_name)
        if not transport:
            return False
        return await transport.is_alive()

    def list_servers(self) -> list[str]:
        """List all connected server names."""
        return list(self._transports.keys())

    def get_config(self, server_name: str) -> MCPServerConfig | None:
        """Get the config for a connected server."""
        return self._configs.get(server_name)

    @staticmethod
    def _create_transport(config: MCPServerConfig) -> MCPTransport:
        """Create the appropriate transport for a server config."""
        if config.transport == "stdio":
            if not config.command:
                raise MCPError(f"Stdio transport requires 'command' for server '{config.name}'")
            return StdioTransport(
                command=config.command,
                args=config.args,
                env=config.resolve_env(),
            )
        elif config.transport == "http":
            url = config.resolve_url()
            if not url:
                raise MCPError(f"HTTP transport requires 'url' for server '{config.name}'")
            return HttpTransport(
                url=url,
                headers=config.resolve_headers(),
                oauth_client_credentials=config.resolve_oauth_client_credentials(),
            )
        else:
            raise MCPError(f"Unknown transport '{config.transport}' for server '{config.name}'")
