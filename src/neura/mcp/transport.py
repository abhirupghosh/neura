"""MCP transport implementations for stdio and HTTP."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from abc import ABC, abstractmethod
from typing import Any

import httpx
import structlog

from neura.errors import MCPError

logger = structlog.get_logger(__name__)
_MCP_PROTOCOL_VERSION = "2024-11-05"
_STDIO_STREAM_LIMIT_BYTES = 8 * 1024 * 1024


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

    def __init__(self, url: str, headers: dict[str, str] | None = None) -> None:
        self._url = url.rstrip("/")
        self._headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": _MCP_PROTOCOL_VERSION,
            **(headers or {}),
        }
        self._client: httpx.AsyncClient | None = None
        self._request_id = 0

    async def start(self) -> None:
        self._client = httpx.AsyncClient(
            headers=self._headers,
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
            response = await self._client.post(self._url, json=request)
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
            response = await self._client.get(f"{self._url}/health")
            return response.status_code < 500
        except Exception:
            return False
