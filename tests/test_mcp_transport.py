"""Tests for MCP transport layer (NEURA-275)."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from neura.errors import MCPError
from neura.mcp.transport import HttpTransport, StdioTransport


class TestStdioTransport:
    def test_init(self) -> None:
        """Transport stores command, args, and env."""
        t = StdioTransport(command="node", args=["server.js"], env={"KEY": "val"})
        assert t._command == "node"
        assert t._args == ["server.js"]
        assert t._env == {"KEY": "val"}

    @pytest.mark.asyncio
    async def test_start_creates_process(self) -> None:
        """start() creates a subprocess."""
        t = StdioTransport(command="echo", args=["hello"])
        with patch("asyncio.create_subprocess_exec", new_callable=AsyncMock) as mock_exec:
            mock_process = MagicMock()
            mock_exec.return_value = mock_process
            await t.start()
            mock_exec.assert_called_once()
            assert t._process is mock_process

    @pytest.mark.asyncio
    async def test_stop_terminates_process(self) -> None:
        """stop() terminates a running process."""
        t = StdioTransport(command="echo", args=[])
        mock_process = MagicMock()
        mock_process.returncode = None
        mock_process.terminate = MagicMock()
        mock_process.kill = MagicMock()

        wait_future: asyncio.Future[None] = asyncio.get_event_loop().create_future()
        wait_future.set_result(None)
        mock_process.wait = MagicMock(return_value=wait_future)

        t._process = mock_process
        await t.stop()
        mock_process.terminate.assert_called_once()

    @pytest.mark.asyncio
    async def test_stop_kills_on_timeout(self) -> None:
        """stop() kills the process when terminate times out."""
        t = StdioTransport(command="echo", args=[])
        mock_process = MagicMock()
        mock_process.returncode = None
        mock_process.terminate = MagicMock()
        mock_process.kill = MagicMock()
        # New transport.stop() drains stdin before killing; mock that path so
        # the test doesn't hang on the wait_closed coroutine.
        mock_process.stdin.is_closing = MagicMock(return_value=False)
        mock_process.stdin.close = MagicMock()
        mock_process.stdin.wait_closed = AsyncMock()
        # After kill, stop() awaits process.wait() once more. Use AsyncMock so
        # both the wait_for and post-kill awaits resolve promptly.
        mock_process.wait = AsyncMock(return_value=0)
        t._process = mock_process

        with patch("asyncio.wait_for", side_effect=TimeoutError):
            await t.stop()
        mock_process.kill.assert_called_once()

    @pytest.mark.asyncio
    async def test_send_request_not_started_raises(self) -> None:
        """send_request raises MCPError when transport is not started."""
        t = StdioTransport(command="echo", args=[])
        with pytest.raises(MCPError, match="not started"):
            await t.send_request("tools/list")

    @pytest.mark.asyncio
    async def test_send_request_success(self) -> None:
        """send_request sends JSON-RPC and returns result."""
        t = StdioTransport(command="echo", args=[])
        response_data = {"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}

        mock_process = MagicMock()
        mock_stdin = MagicMock()
        mock_stdin.write = MagicMock()
        mock_stdin.drain = AsyncMock()
        mock_process.stdin = mock_stdin

        read_future: asyncio.Future[bytes] = asyncio.get_event_loop().create_future()
        read_future.set_result(json.dumps(response_data).encode() + b"\n")
        mock_process.stdout = MagicMock()
        mock_process.stdout.readline = MagicMock(return_value=read_future)

        t._process = mock_process

        result = await t.send_request("tools/list")
        assert result == {"tools": []}

    @pytest.mark.asyncio
    async def test_send_request_error_response(self) -> None:
        """send_request raises MCPError on error response."""
        t = StdioTransport(command="echo", args=[])
        response_data = {
            "jsonrpc": "2.0",
            "id": 1,
            "error": {"code": -32600, "message": "Invalid request"},
        }

        mock_process = MagicMock()
        mock_stdin = MagicMock()
        mock_stdin.write = MagicMock()
        mock_stdin.drain = AsyncMock()
        mock_process.stdin = mock_stdin

        read_future: asyncio.Future[bytes] = asyncio.get_event_loop().create_future()
        read_future.set_result(json.dumps(response_data).encode() + b"\n")
        mock_process.stdout = MagicMock()
        mock_process.stdout.readline = MagicMock(return_value=read_future)

        t._process = mock_process

        with pytest.raises(MCPError, match="MCP error"):
            await t.send_request("tools/list")

    @pytest.mark.asyncio
    async def test_send_request_empty_response(self) -> None:
        """send_request raises MCPError when server returns empty response."""
        t = StdioTransport(command="echo", args=[])

        mock_process = MagicMock()
        mock_stdin = MagicMock()
        mock_stdin.write = MagicMock()
        mock_stdin.drain = AsyncMock()
        mock_process.stdin = mock_stdin

        read_future: asyncio.Future[bytes] = asyncio.get_event_loop().create_future()
        read_future.set_result(b"")
        mock_process.stdout = MagicMock()
        mock_process.stdout.readline = MagicMock(return_value=read_future)

        t._process = mock_process

        with pytest.raises(MCPError, match="No response"):
            await t.send_request("tools/list")

    def test_is_alive_no_process(self) -> None:
        """is_alive returns False when no process exists."""
        t = StdioTransport(command="echo", args=[])
        loop = asyncio.new_event_loop()
        try:
            result = loop.run_until_complete(t.is_alive())
            assert result is False
        finally:
            loop.close()

    def test_is_alive_running_process(self) -> None:
        """is_alive returns True when process is running."""
        t = StdioTransport(command="echo", args=[])
        mock_process = MagicMock()
        mock_process.returncode = None
        t._process = mock_process
        loop = asyncio.new_event_loop()
        try:
            result = loop.run_until_complete(t.is_alive())
            assert result is True
        finally:
            loop.close()

    def test_is_alive_exited_process(self) -> None:
        """is_alive returns False when process has exited."""
        t = StdioTransport(command="echo", args=[])
        mock_process = MagicMock()
        mock_process.returncode = 1
        t._process = mock_process
        loop = asyncio.new_event_loop()
        try:
            result = loop.run_until_complete(t.is_alive())
            assert result is False
        finally:
            loop.close()


class TestHttpTransport:
    def test_init(self) -> None:
        """Transport stores URL and merges user headers with MCP defaults."""
        t = HttpTransport(url="https://mcp.test/", headers={"X-Key": "abc"})
        assert t._url == "https://mcp.test"
        # The transport now injects MCP protocol defaults; user-supplied headers
        # are merged on top and win on conflicts.
        assert t._headers["Accept"] == "application/json, text/event-stream"
        assert t._headers["Content-Type"] == "application/json"
        assert "MCP-Protocol-Version" in t._headers
        assert t._headers["X-Key"] == "abc"

    def test_init_user_headers_override_defaults(self) -> None:
        """User-supplied headers win over the injected MCP defaults."""
        t = HttpTransport(
            url="https://mcp.test",
            headers={"Accept": "text/plain", "Authorization": "Bearer xyz"},
        )
        assert t._headers["Accept"] == "text/plain"
        assert t._headers["Authorization"] == "Bearer xyz"

    @pytest.mark.asyncio
    async def test_start_creates_client(self) -> None:
        """start() creates an httpx AsyncClient."""
        t = HttpTransport(url="https://mcp.test")
        await t.start()
        assert t._client is not None
        await t.stop()

    @pytest.mark.asyncio
    async def test_stop_closes_client(self) -> None:
        """stop() closes the httpx client."""
        t = HttpTransport(url="https://mcp.test")
        await t.start()
        assert t._client is not None
        await t.stop()
        assert t._client is None

    @pytest.mark.asyncio
    async def test_send_request_not_started_raises(self) -> None:
        """send_request raises MCPError when transport is not started."""
        t = HttpTransport(url="https://mcp.test")
        with pytest.raises(MCPError, match="not started"):
            await t.send_request("tools/list")

    @pytest.mark.asyncio
    async def test_send_request_success(self) -> None:
        """send_request posts JSON-RPC and returns result."""
        t = HttpTransport(url="https://mcp.test")
        mock_client = AsyncMock()
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {"tools": [{"name": "test_tool"}]},
        }
        mock_client.post = AsyncMock(return_value=mock_response)
        t._client = mock_client

        result = await t.send_request("tools/list")
        assert result == {"tools": [{"name": "test_tool"}]}

    @pytest.mark.asyncio
    async def test_send_request_error_response(self) -> None:
        """send_request raises MCPError on error response."""
        t = HttpTransport(url="https://mcp.test")
        mock_client = AsyncMock()
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = {
            "jsonrpc": "2.0",
            "id": 1,
            "error": {"code": -32600, "message": "Invalid"},
        }
        mock_client.post = AsyncMock(return_value=mock_response)
        t._client = mock_client

        with pytest.raises(MCPError, match="MCP error"):
            await t.send_request("tools/list")

    @pytest.mark.asyncio
    async def test_send_request_http_error(self) -> None:
        """send_request raises MCPError on HTTP transport error."""
        t = HttpTransport(url="https://mcp.test")
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=httpx.ConnectError("Connection refused"))
        t._client = mock_client

        with pytest.raises(MCPError, match="HTTP transport error"):
            await t.send_request("tools/list")

    @pytest.mark.asyncio
    async def test_send_request_uses_oauth_client_credentials_and_caches_token(self) -> None:
        """OAuth client-credentials tokens are fetched once and used as MCP bearer auth."""
        t = HttpTransport(
            url="https://mcp.test/mcp",
            oauth_client_credentials={
                "token_url": "https://auth.test/token",
                "client_id": "client-1",
                "client_secret": "secret-1",
                "scope": "read",
            },
        )
        token_response = MagicMock()
        token_response.raise_for_status = MagicMock()
        token_response.json.return_value = {
            "access_token": "access-1",
            "token_type": "Bearer",
            "expires_in": 3600,
        }
        mcp_response = MagicMock()
        mcp_response.raise_for_status = MagicMock()
        mcp_response.json.return_value = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {"tools": []},
        }
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=[token_response, mcp_response, mcp_response])
        t._client = mock_client

        assert await t.send_request("tools/list") == {"tools": []}
        assert await t.send_request("tools/list") == {"tools": []}

        assert mock_client.post.await_count == 3
        token_call = mock_client.post.await_args_list[0]
        assert token_call.args == ("https://auth.test/token",)
        assert token_call.kwargs["data"] == {
            "grant_type": "client_credentials",
            "client_id": "client-1",
            "client_secret": "secret-1",
            "scope": "read",
        }
        assert token_call.kwargs["headers"]["Content-Type"] == "application/x-www-form-urlencoded"

        first_mcp_call = mock_client.post.await_args_list[1]
        second_mcp_call = mock_client.post.await_args_list[2]
        assert first_mcp_call.args == ("https://mcp.test/mcp",)
        assert first_mcp_call.kwargs["headers"]["Authorization"] == "Bearer access-1"
        assert second_mcp_call.kwargs["headers"]["Authorization"] == "Bearer access-1"

    @pytest.mark.asyncio
    async def test_send_request_refetches_oauth_token_once_after_unauthorized(self) -> None:
        """A cached OAuth token is cleared and refetched once after a 401 MCP response."""
        t = HttpTransport(
            url="https://mcp.test/mcp",
            oauth_client_credentials={
                "token_url": "https://auth.test/token",
                "client_id": "client-1",
                "client_secret": "secret-1",
                "scope": "read",
            },
        )
        first_token_response = MagicMock()
        first_token_response.raise_for_status = MagicMock()
        first_token_response.json.return_value = {
            "access_token": "expired-token",
            "token_type": "Bearer",
            "expires_in": 3600,
        }
        unauthorized_response = MagicMock()
        unauthorized_response.status_code = 401
        second_token_response = MagicMock()
        second_token_response.raise_for_status = MagicMock()
        second_token_response.json.return_value = {
            "access_token": "fresh-token",
            "token_type": "Bearer",
            "expires_in": 3600,
        }
        mcp_response = MagicMock()
        mcp_response.status_code = 200
        mcp_response.raise_for_status = MagicMock()
        mcp_response.json.return_value = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {"tools": []},
        }
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(
            side_effect=[
                first_token_response,
                unauthorized_response,
                second_token_response,
                mcp_response,
            ]
        )
        t._client = mock_client

        assert await t.send_request("tools/list") == {"tools": []}

        assert mock_client.post.await_count == 4
        first_mcp_call = mock_client.post.await_args_list[1]
        second_mcp_call = mock_client.post.await_args_list[3]
        assert first_mcp_call.kwargs["headers"]["Authorization"] == "Bearer expired-token"
        assert second_mcp_call.kwargs["headers"]["Authorization"] == "Bearer fresh-token"

    @pytest.mark.asyncio
    async def test_send_request_rejects_invalid_oauth_token_response(self) -> None:
        """OAuth token responses must include a bearer access token."""
        t = HttpTransport(
            url="https://mcp.test/mcp",
            oauth_client_credentials={
                "token_url": "https://auth.test/token",
                "client_id": "client-1",
                "client_secret": "secret-1",
                "scope": "read",
            },
        )
        token_response = MagicMock()
        token_response.raise_for_status = MagicMock()
        token_response.json.return_value = {"token_type": "Bearer", "expires_in": 3600}
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=token_response)
        t._client = mock_client

        with pytest.raises(MCPError, match="missing access_token"):
            await t.send_request("tools/list")

    @pytest.mark.asyncio
    async def test_send_request_rejects_unsupported_oauth_token_type(self) -> None:
        """OAuth token responses must use bearer tokens."""
        t = HttpTransport(
            url="https://mcp.test/mcp",
            oauth_client_credentials={
                "token_url": "https://auth.test/token",
                "client_id": "client-1",
                "client_secret": "secret-1",
                "scope": "read",
            },
        )
        token_response = MagicMock()
        token_response.raise_for_status = MagicMock()
        token_response.json.return_value = {
            "access_token": "access-1",
            "token_type": "mac",
            "expires_in": 3600,
        }
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=token_response)
        t._client = mock_client

        with pytest.raises(MCPError, match="unsupported token_type"):
            await t.send_request("tools/list")

    @pytest.mark.asyncio
    async def test_is_alive_no_client(self) -> None:
        """is_alive returns False when no client exists."""
        t = HttpTransport(url="https://mcp.test")
        assert await t.is_alive() is False

    @pytest.mark.asyncio
    async def test_is_alive_healthy(self) -> None:
        """is_alive returns True when health endpoint responds OK."""
        t = HttpTransport(url="https://mcp.test")
        mock_client = AsyncMock()
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_client.get = AsyncMock(return_value=mock_response)
        t._client = mock_client

        assert await t.is_alive() is True

    @pytest.mark.asyncio
    async def test_is_alive_server_error(self) -> None:
        """is_alive returns False on 500 status."""
        t = HttpTransport(url="https://mcp.test")
        mock_client = AsyncMock()
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_client.get = AsyncMock(return_value=mock_response)
        t._client = mock_client

        assert await t.is_alive() is False

    @pytest.mark.asyncio
    async def test_is_alive_connection_error(self) -> None:
        """is_alive returns False on connection error."""
        t = HttpTransport(url="https://mcp.test")
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(side_effect=httpx.ConnectError("refused"))
        t._client = mock_client

        assert await t.is_alive() is False
