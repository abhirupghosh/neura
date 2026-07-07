"""MCP transport implementations for stdio and HTTP."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
from abc import ABC, abstractmethod
from typing import Any

import httpx
import structlog

from neura.errors import MCPError

logger = structlog.get_logger(__name__)
_MCP_PROTOCOL_VERSION = "2024-11-05"
_STDIO_STREAM_LIMIT_BYTES = 8 * 1024 * 1024
_OAUTH_TOKEN_EXPIRY_SKEW_SECONDS = 30.0


class MCPTransport(ABC):
    """Abstract base for MCP server transports."""

    @abstractmethod
    async def start(self) -> None:
        """Start the transport connection."""

    @abstractmethod
    async def stop(self) -> None:
        """Stop the transport connection."""

    @abstractmethod
    async def send_request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Send a JSON-RPC request and return the result."""

    @abstractmethod
    async def is_alive(self) -> bool:
        """Check if the transport is alive."""


class StdioTransport(MCPTransport):
    """MCP transport via subprocess stdin/stdout using JSON-RPC."""

    def __init__(self, command: str, args: list[str], env: dict[str, str] | None = None) -> None:
        self._command = command
        self._args = args
        self._env = env
        self._process: asyncio.subprocess.Process | None = None
        self._request_id = 0

    async def start(self) -> None:
        merged_env = {**os.environ, **(self._env or {})}
        self._process = await asyncio.create_subprocess_exec(
            self._command,
            *self._args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=merged_env,
            limit=_STDIO_STREAM_LIMIT_BYTES,
        )
        logger.info("mcp.stdio.started", command=self._command)

    async def stop(self) -> None:
        process = self._process
        self._process = None
        if not process:
            return

        if process.stdin and not process.stdin.is_closing():
            process.stdin.close()
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                await process.stdin.wait_closed()

        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=5.0)
            except TimeoutError:
                process.kill()
                await process.wait()
        logger.info("mcp.stdio.stopped", command=self._command)

    async def send_request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if not self._process or not self._process.stdin or not self._process.stdout:
            raise MCPError("Stdio transport not started")

        self._request_id += 1
        request = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": method,
            "params": params or {},
        }
        line = json.dumps(request) + "\n"
        self._process.stdin.write(line.encode())
        await self._process.stdin.drain()

        raw = await asyncio.wait_for(self._process.stdout.readline(), timeout=30.0)
        if not raw:
            raise MCPError("No response from MCP server")

        response = json.loads(raw.decode())
        if "error" in response:
            raise MCPError(
                f"MCP error: {response['error']}",
                code=str(response["error"].get("code", "")),
            )
        return response.get("result")

    async def is_alive(self) -> bool:
        return self._process is not None and self._process.returncode is None


class HttpTransport(MCPTransport):
    """MCP transport via HTTP SSE."""

    def __init__(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        oauth_client_credentials: dict[str, str] | None = None,
    ) -> None:
        self._url = url.rstrip("/")
        self._headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": _MCP_PROTOCOL_VERSION,
            **(headers or {}),
        }
        self._oauth_client_credentials = oauth_client_credentials
        self._oauth_access_token: str | None = None
        self._oauth_token_expires_at = 0.0
        self._client: httpx.AsyncClient | None = None
        self._request_id = 0

    async def start(self) -> None:
        self._client = httpx.AsyncClient(
            timeout=30.0,
        )
        logger.info("mcp.http.started", url=self._url)

    async def stop(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None
            logger.info("mcp.http.stopped", url=self._url)

    async def send_request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if not self._client:
            raise MCPError("HTTP transport not started")

        self._request_id += 1
        request = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": method,
            "params": params or {},
        }
        try:
            headers = await self._request_headers()
            response = await self._client.post(self._url, json=request, headers=headers)
            if response.status_code == 401 and self._oauth_client_credentials is not None:
                self._clear_oauth_token()
                headers = await self._request_headers()
                response = await self._client.post(self._url, json=request, headers=headers)
            response.raise_for_status()
            data = self._decode_response(response)
            if "error" in data:
                raise MCPError(
                    f"MCP error: {data['error']}",
                    code=str(data["error"].get("code", "")),
                )
            return data.get("result")
        except httpx.HTTPError as e:
            raise MCPError(f"HTTP transport error: {e}") from e

    def _clear_oauth_token(self) -> None:
        """Clear a cached OAuth token so the next request refetches it."""
        self._oauth_access_token = None
        self._oauth_token_expires_at = 0.0

    async def _request_headers(self) -> dict[str, str]:
        """Build per-request headers, including a cached OAuth bearer token."""
        headers = dict(self._headers)
        if self._oauth_client_credentials is None:
            return headers
        headers["Authorization"] = f"Bearer {await self._oauth_token()}"
        return headers

    async def _oauth_token(self) -> str:
        """Fetch and cache an OAuth client-credentials token."""
        if self._oauth_access_token and time.monotonic() < self._oauth_token_expires_at:
            return self._oauth_access_token
        if not self._client:
            raise MCPError("HTTP transport not started")

        config = self._oauth_client_credentials or {}
        token_url = config.get("token_url", "").strip()
        client_id = config.get("client_id", "").strip()
        client_secret = config.get("client_secret", "").strip()
        if not token_url or not client_id or not client_secret:
            raise MCPError("OAuth client credentials are incomplete")

        form = {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
        }
        scope = config.get("scope", "").strip()
        if scope:
            form["scope"] = scope

        try:
            response = await self._client.post(
                token_url,
                data=form,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as e:
            raise MCPError(
                f"OAuth client credentials token request failed: HTTP {e.response.status_code}"
            ) from e
        except httpx.HTTPError as e:
            raise MCPError(f"OAuth client credentials token request failed: {e}") from e
        except ValueError as e:
            raise MCPError("OAuth client credentials token response was not valid JSON") from e

        if not isinstance(payload, dict):
            raise MCPError("OAuth client credentials token response was not an object")
        access_token = payload.get("access_token")
        if not isinstance(access_token, str) or not access_token.strip():
            raise MCPError("OAuth client credentials token response was missing access_token")
        token_type = payload.get("token_type", "Bearer")
        if not isinstance(token_type, str) or token_type.lower() != "bearer":
            raise MCPError("OAuth client credentials token response used an unsupported token_type")

        expires_in = payload.get("expires_in", 300)
        try:
            expires_in_seconds = float(expires_in)
        except (TypeError, ValueError):
            expires_in_seconds = 300.0
        self._oauth_access_token = access_token.strip()
        self._oauth_token_expires_at = time.monotonic() + max(
            expires_in_seconds - _OAUTH_TOKEN_EXPIRY_SKEW_SECONDS,
            0.0,
        )
        return self._oauth_access_token

    @staticmethod
    def _decode_response(response: httpx.Response) -> dict[str, Any]:
        content_type = response.headers.get("content-type", "")
        if "text/event-stream" not in content_type:
            data = response.json()
            return data if isinstance(data, dict) else {"result": data}

        for line in response.text.splitlines():
            if not line.startswith("data:"):
                continue
            payload = line.removeprefix("data:").strip()
            if not payload:
                continue
            data = json.loads(payload)
            return data if isinstance(data, dict) else {"result": data}
        raise MCPError("No JSON data event in MCP event-stream response")

    async def is_alive(self) -> bool:
        if not self._client:
            return False
        try:
            response = await self._client.get(
                f"{self._url}/health",
                headers=await self._request_headers(),
            )
            return response.status_code < 500
        except Exception:
            return False
