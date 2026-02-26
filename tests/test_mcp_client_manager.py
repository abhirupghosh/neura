"""Tests for MCP client manager (NEURA-276)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.errors import MCPError
from neura.mcp.client_manager import MCPClientManager
from neura.mcp.server_config import MCPServerConfig
from neura.mcp.transport import HttpTransport, StdioTransport


class TestMCPClientManager:
    def test_init_empty(self) -> None:
        """Manager starts with no transports or configs."""
        mgr = MCPClientManager()
        assert mgr.list_servers() == []

    @pytest.mark.asyncio
    async def test_start_server_stdio(self) -> None:
        """start_server creates and starts a stdio transport."""
        mgr = MCPClientManager()
        config = MCPServerConfig(
            name="test-stdio",
            transport="stdio",
            command="echo",
            args=["hello"],
        )
        with patch.object(StdioTransport, "start", new_callable=AsyncMock) as mock_start:
            await mgr.start_server(config)
            mock_start.assert_called_once()
        assert "test-stdio" in mgr.list_servers()
        assert mgr.get_config("test-stdio") is config

    @pytest.mark.asyncio
    async def test_start_server_http(self) -> None:
        """start_server creates and starts an http transport."""
        mgr = MCPClientManager()
        config = MCPServerConfig(
            name="test-http",
            transport="http",
            url="https://mcp.test",
        )
        with patch.object(HttpTransport, "start", new_callable=AsyncMock) as mock_start:
            await mgr.start_server(config)
            mock_start.assert_called_once()
        assert "test-http" in mgr.list_servers()

    @pytest.mark.asyncio
    async def test_start_server_unknown_transport_raises(self) -> None:
        """Unknown transport type raises MCPError."""
        mgr = MCPClientManager()
        config = MCPServerConfig(name="bad", transport="websocket")
        with pytest.raises(MCPError, match="Unknown transport"):
            await mgr.start_server(config)

    @pytest.mark.asyncio
    async def test_start_stdio_no_command_raises(self) -> None:
        """Stdio transport without command raises MCPError."""
        mgr = MCPClientManager()
        config = MCPServerConfig(name="no-cmd", transport="stdio")
        with pytest.raises(MCPError, match="requires 'command'"):
            await mgr.start_server(config)

    @pytest.mark.asyncio
    async def test_start_http_no_url_raises(self) -> None:
        """HTTP transport without url raises MCPError."""
        mgr = MCPClientManager()
        config = MCPServerConfig(name="no-url", transport="http")
        with pytest.raises(MCPError, match="requires 'url'"):
            await mgr.start_server(config)

    @pytest.mark.asyncio
    async def test_start_all_handles_failures(self) -> None:
        """start_all continues past individual server failures."""
        mgr = MCPClientManager()
        good_config = MCPServerConfig(
            name="good", transport="http", url="https://mcp.test"
        )
        bad_config = MCPServerConfig(name="bad", transport="websocket")

        with patch.object(HttpTransport, "start", new_callable=AsyncMock):
            await mgr.start_all([bad_config, good_config])

        assert "good" in mgr.list_servers()
        assert "bad" not in mgr.list_servers()

    @pytest.mark.asyncio
    async def test_stop_all(self) -> None:
        """stop_all stops all transports and clears state."""
        mgr = MCPClientManager()
        mock_transport = AsyncMock()
        mgr._transports["server1"] = mock_transport
        mgr._configs["server1"] = MagicMock()

        await mgr.stop_all()
        mock_transport.stop.assert_called_once()
        assert mgr.list_servers() == []

    @pytest.mark.asyncio
    async def test_call_tool_success(self) -> None:
        """call_tool delegates to transport send_request."""
        mgr = MCPClientManager()
        mock_transport = AsyncMock()
        mock_transport.send_request = AsyncMock(return_value={"content": "ok"})
        mgr._transports["server1"] = mock_transport

        result = await mgr.call_tool("server1", "my_tool", {"arg": "val"})
        mock_transport.send_request.assert_called_once_with(
            "tools/call", {"name": "my_tool", "arguments": {"arg": "val"}}
        )
        assert result == {"content": "ok"}

    @pytest.mark.asyncio
    async def test_call_tool_unknown_server_raises(self) -> None:
        """call_tool raises MCPError for unknown server."""
        mgr = MCPClientManager()
        with pytest.raises(MCPError, match="not connected"):
            await mgr.call_tool("nonexistent", "tool", {})

    @pytest.mark.asyncio
    async def test_discover_tools_dict_result(self) -> None:
        """discover_tools extracts tools from dict result."""
        mgr = MCPClientManager()
        mock_transport = AsyncMock()
        mock_transport.send_request = AsyncMock(
            return_value={"tools": [{"name": "tool1"}, {"name": "tool2"}]}
        )
        mgr._transports["server1"] = mock_transport

        tools = await mgr.discover_tools("server1")
        assert len(tools) == 2
        assert tools[0]["name"] == "tool1"

    @pytest.mark.asyncio
    async def test_discover_tools_list_result(self) -> None:
        """discover_tools handles list result directly."""
        mgr = MCPClientManager()
        mock_transport = AsyncMock()
        mock_transport.send_request = AsyncMock(
            return_value=[{"name": "tool1"}]
        )
        mgr._transports["server1"] = mock_transport

        tools = await mgr.discover_tools("server1")
        assert len(tools) == 1

    @pytest.mark.asyncio
    async def test_discover_tools_unexpected_type(self) -> None:
        """discover_tools returns empty list for unexpected result types."""
        mgr = MCPClientManager()
        mock_transport = AsyncMock()
        mock_transport.send_request = AsyncMock(return_value="unexpected")
        mgr._transports["server1"] = mock_transport

        tools = await mgr.discover_tools("server1")
        assert tools == []

    @pytest.mark.asyncio
    async def test_discover_tools_unknown_server_raises(self) -> None:
        """discover_tools raises MCPError for unknown server."""
        mgr = MCPClientManager()
        with pytest.raises(MCPError, match="not connected"):
            await mgr.discover_tools("nonexistent")

    @pytest.mark.asyncio
    async def test_health_check_healthy(self) -> None:
        """health_check returns True for alive transport."""
        mgr = MCPClientManager()
        mock_transport = AsyncMock()
        mock_transport.is_alive = AsyncMock(return_value=True)
        mgr._transports["server1"] = mock_transport

        assert await mgr.health_check("server1") is True

    @pytest.mark.asyncio
    async def test_health_check_unknown_server(self) -> None:
        """health_check returns False for unknown server."""
        mgr = MCPClientManager()
        assert await mgr.health_check("nonexistent") is False

    def test_get_config_missing(self) -> None:
        """get_config returns None for unknown server."""
        mgr = MCPClientManager()
        assert mgr.get_config("nonexistent") is None
