"""Tests for MCP client manager (NEURA-276)."""

from __future__ import annotations

import sys
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs

import httpx
import pytest
import respx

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

    def test_create_http_transport_passes_oauth_client_credentials(self) -> None:
        """HTTP server configs can carry OAuth client-credentials settings."""
        config = MCPServerConfig(
            name="oauth-http",
            transport="http",
            url="https://mcp.test/mcp",
            oauth_client_credentials={
                "token_url": "https://auth.test/token",
                "client_id": "client-1",
                "client_secret": "secret-1",
                "scope": "read",
            },
        )

        transport = MCPClientManager._create_transport(config)

        assert isinstance(transport, HttpTransport)
        assert transport._oauth_client_credentials == {
            "token_url": "https://auth.test/token",
            "client_id": "client-1",
            "client_secret": "secret-1",
            "scope": "read",
        }

    @pytest.mark.asyncio
    async def test_start_all_handles_failures(self) -> None:
        """start_all continues past individual server failures."""
        mgr = MCPClientManager()
        good_config = MCPServerConfig(name="good", transport="http", url="https://mcp.test")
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
        mock_transport.send_request = AsyncMock(return_value=[{"name": "tool1"}])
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


class TestHttpTransport:
    @pytest.mark.asyncio
    @respx.mock
    async def test_send_request_preserves_pathful_base_url(self) -> None:
        route = respx.post("https://mcp.test/mcp").mock(
            return_value=httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": []})
        )
        root_route = respx.post("https://mcp.test/").mock(
            return_value=httpx.Response(404, text="Not Found")
        )
        transport = HttpTransport("https://mcp.test/mcp")
        await transport.start()
        try:
            result = await transport.send_request("tools/list")
        finally:
            await transport.stop()

        assert result == []
        assert route.called
        assert not root_route.called
        assert "application/json, text/event-stream" in route.calls[0].request.headers["accept"]
        assert route.calls[0].request.headers["mcp-protocol-version"] == "2024-11-05"

    @pytest.mark.asyncio
    @respx.mock
    async def test_send_request_preserves_static_authorization_header(self) -> None:
        route = respx.post("https://mcp.test/mcp").mock(
            return_value=httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": []})
        )
        transport = HttpTransport(
            "https://mcp.test/mcp",
            headers={"Authorization": "Bearer static-token", "X-Client": "neura"},
        )
        await transport.start()
        try:
            result = await transport.send_request("tools/list")
        finally:
            await transport.stop()

        assert result == []
        request_headers = route.calls[0].request.headers
        assert request_headers["authorization"] == "Bearer static-token"
        assert request_headers["x-client"] == "neura"
        assert request_headers["mcp-protocol-version"] == "2024-11-05"

    @pytest.mark.asyncio
    @respx.mock
    async def test_send_request_keeps_oauth_token_request_separate_from_mcp_headers(self) -> None:
        token_route = respx.post("https://auth.test/token").mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "oauth-token",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )
        )
        mcp_route = respx.post("https://mcp.test/mcp").mock(
            return_value=httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": []})
        )
        transport = HttpTransport(
            "https://mcp.test/mcp",
            headers={"Authorization": "Bearer stale-static", "X-Client": "neura"},
            oauth_client_credentials={
                "token_url": "https://auth.test/token",
                "client_id": "client-1",
                "client_secret": "secret-1",
                "scope": "read",
            },
        )
        await transport.start()
        try:
            result = await transport.send_request("tools/list")
        finally:
            await transport.stop()

        assert result == []
        token_headers = token_route.calls[0].request.headers
        token_form = parse_qs(token_route.calls[0].request.content.decode())
        assert "authorization" not in token_headers
        assert "mcp-protocol-version" not in token_headers
        assert token_headers["content-type"] == "application/x-www-form-urlencoded"
        assert token_form == {
            "grant_type": ["client_credentials"],
            "client_id": ["client-1"],
            "client_secret": ["secret-1"],
            "scope": ["read"],
        }

        mcp_headers = mcp_route.calls[0].request.headers
        assert mcp_headers["authorization"] == "Bearer oauth-token"
        assert mcp_headers["x-client"] == "neura"
        assert mcp_headers["mcp-protocol-version"] == "2024-11-05"

    @pytest.mark.asyncio
    @respx.mock
    async def test_health_check_preserves_pathful_base_url(self) -> None:
        route = respx.get("https://mcp.test/mcp/health").mock(return_value=httpx.Response(404))
        root_route = respx.get("https://mcp.test/health").mock(return_value=httpx.Response(500))
        transport = HttpTransport("https://mcp.test/mcp")
        await transport.start()
        try:
            alive = await transport.is_alive()
        finally:
            await transport.stop()

        assert alive is True
        assert route.called
        assert not root_route.called

    @pytest.mark.asyncio
    @respx.mock
    async def test_send_request_decodes_event_stream_response(self) -> None:
        respx.post("https://mcp.test/mcp").mock(
            return_value=httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text='event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"tools":[]}}\n\n',
            )
        )
        transport = HttpTransport("https://mcp.test/mcp")
        await transport.start()
        try:
            result = await transport.send_request("tools/list")
        finally:
            await transport.stop()

        assert result == {"tools": []}


class TestStdioTransport:
    @pytest.mark.asyncio
    async def test_send_request_allows_large_json_lines(self, tmp_path) -> None:
        server = tmp_path / "large_mcp_server.py"
        server.write_text(
            """
import json
import sys

sys.stdin.readline()
payload = "x" * 70000
response = {"jsonrpc": "2.0", "id": 1, "result": {"payload": payload}}
sys.stdout.write(json.dumps(response) + "\\n")
sys.stdout.flush()
""".lstrip()
        )

        transport = StdioTransport(sys.executable, [str(server)])
        await transport.start()
        try:
            result = await transport.send_request("tools/list")
        finally:
            await transport.stop()

        assert result == {"payload": "x" * 70000}
