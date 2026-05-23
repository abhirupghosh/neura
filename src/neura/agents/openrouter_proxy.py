"""Lightweight local proxy that translates Anthropic Messages API tool results
for OpenRouter compatibility.

OpenRouter expects tool-result ``content`` as a plain string, but the Claude
CLI sends it as an array of content blocks (the native Anthropic format).
This proxy sits between the Claude CLI subprocess and OpenRouter, rewriting
only the tool-result messages before forwarding.

Usage:
    proxy = OpenRouterProxy(upstream="https://openrouter.ai/api", port=0)
    await proxy.start()          # picks a free port
    base_url = proxy.base_url    # e.g. "http://127.0.0.1:54321/api"
    ...
    await proxy.stop()
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp
from aiohttp import web

from neura.observability.langfuse import (
    end_langfuse_observation,
    get_langfuse_client,
    start_langfuse_observation,
    update_langfuse_observation,
)

logger = logging.getLogger(__name__)


def _flatten_content_block(block: dict[str, Any]) -> dict[str, Any] | None:
    """Flatten a single tool_result content block for OpenRouter.

    Anthropic sends tool_result.content as an array of content blocks.
    OpenRouter expects it as a plain string.
    """
    if block.get("type") != "tool_result":
        return block

    content = block.get("content")
    if not isinstance(content, list):
        return block  # Already a string or missing

    parts: list[str] = []
    for sub in content:
        if isinstance(sub, dict) and sub.get("type") == "text":
            parts.append(sub.get("text", ""))
        elif isinstance(sub, str):
            parts.append(sub)
        else:
            parts.append(json.dumps(sub))

    block["content"] = "\n".join(parts)
    return block


def _sanitize_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rewrite Anthropic-format messages for OpenRouter compatibility.

    Handles:
    1. tool_result blocks inside user messages (content array → string)
    2. redacted_thinking blocks that OpenRouter may not understand
    """
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            continue

        new_content: list[dict[str, Any]] = []
        for block in content:
            if not isinstance(block, dict):
                new_content.append(block)
                continue

            # Flatten tool_result content arrays to strings
            if block.get("type") == "tool_result":
                _flatten_content_block(block)
                new_content.append(block)
            # Strip redacted_thinking blocks (OpenRouter doesn't support them)
            elif block.get("type") == "redacted_thinking":
                continue
            else:
                new_content.append(block)

        msg["content"] = new_content

    return messages


class OpenRouterProxy:
    """Async HTTP proxy that rewrites tool results for OpenRouter."""

    def __init__(
        self,
        upstream: str = "https://openrouter.ai",
        port: int = 0,
        usage_callback: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self._upstream = upstream.rstrip("/")
        self._requested_port = port
        self._usage_callback = usage_callback
        self._app = web.Application()
        self._app.router.add_route("*", "/{path:.*}", self._proxy)
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._session: aiohttp.ClientSession | None = None
        self._port: int = 0

    @property
    def port(self) -> int:
        return self._port

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._port}/api"

    async def start(self) -> None:
        self._session = aiohttp.ClientSession()
        self._runner = web.AppRunner(self._app)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, "127.0.0.1", self._requested_port)
        await self._site.start()
        # Resolve actual port (useful when port=0)
        assert self._site._server is not None  # noqa: SLF001
        sockets = self._site._server.sockets  # noqa: SLF001
        self._port = sockets[0].getsockname()[1]
        logger.info("openrouter_proxy.started port=%d upstream=%s", self._port, self._upstream)

    async def stop(self) -> None:
        if self._session:
            await self._session.close()
            self._session = None
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
        logger.info("openrouter_proxy.stopped")

    @staticmethod
    def _is_streaming_response(resp: aiohttp.ClientResponse) -> bool:
        """Check if the upstream response is an SSE or chunked stream."""
        ct = resp.headers.get("Content-Type", "")
        if "text/event-stream" in ct:
            return True
        te = resp.headers.get("Transfer-Encoding", "")
        return "chunked" in te and "application/json" not in ct

    async def _record_usage_payload(self, payload: dict[str, Any]) -> None:
        if self._usage_callback is None or not payload.get("usage"):
            return
        try:
            await self._usage_callback(payload)
        except Exception:
            logger.warning("openrouter_proxy.usage_callback_failed", exc_info=True)

    async def _record_stream_usage(self, buffer: str) -> str:
        while "\n\n" in buffer:
            event, buffer = buffer.split("\n\n", 1)
            data_lines = [
                line[5:].strip() for line in event.splitlines() if line.startswith("data:")
            ]
            if not data_lines:
                continue
            data = "\n".join(data_lines)
            if data == "[DONE]":
                continue
            try:
                payload = json.loads(data)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                await self._record_usage_payload(payload)
        return buffer

    async def _proxy(self, request: web.Request) -> web.Response | web.StreamResponse:
        path = request.match_info["path"]
        upstream_url = f"{self._upstream}/{path}"

        # Read and optionally transform the request body
        body = await request.read()
        transformed = False
        langfuse_input: Any = body.decode(errors="replace") if body else None
        if request.method == "POST" and body:
            try:
                payload = json.loads(body)
                langfuse_input = payload
                if "messages" in payload:
                    payload["messages"] = _sanitize_messages(payload["messages"])
                    transformed = True
                body = json.dumps(payload).encode()
            except (json.JSONDecodeError, KeyError, TypeError):
                pass  # Forward as-is if not valid JSON

        logger.debug(
            "openrouter_proxy.forward %s %s transformed=%s",
            request.method,
            upstream_url,
            transformed,
        )
        observation = start_langfuse_observation(
            get_langfuse_client(),
            name="neura.openrouter.proxy_request",
            as_type="generation",
            input=langfuse_input,
            metadata={
                "method": request.method,
                "path": path,
                "upstream_url": upstream_url,
                "transformed": transformed,
            },
        )

        # Forward headers (except host)
        headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in ("host", "content-length", "transfer-encoding")
        }

        assert self._session is not None
        async with self._session.request(
            method=request.method,
            url=upstream_url,
            headers=headers,
            data=body,
        ) as resp:
            # Stream SSE responses chunk-by-chunk instead of buffering
            if self._is_streaming_response(resp):
                resp_headers = {
                    k: v
                    for k, v in resp.headers.items()
                    if k.lower() not in ("transfer-encoding", "content-encoding", "content-length")
                }
                stream = web.StreamResponse(status=resp.status, headers=resp_headers)
                await stream.prepare(request)
                usage_buffer = ""
                response_chunks: list[str] = []
                async for chunk in resp.content.iter_any():
                    await stream.write(chunk)
                    response_chunks.append(chunk.decode(errors="replace"))
                    if self._usage_callback is not None:
                        usage_buffer += chunk.decode(errors="ignore")
                        usage_buffer = await self._record_stream_usage(usage_buffer)
                await stream.write_eof()
                update_langfuse_observation(
                    observation,
                    output={"status": resp.status, "stream": "".join(response_chunks)},
                    metadata={
                        "method": request.method,
                        "path": path,
                        "upstream_url": upstream_url,
                        "transformed": transformed,
                        "status": resp.status,
                        "streaming": True,
                    },
                    level="ERROR" if resp.status >= 400 else None,
                    status_message=f"HTTP {resp.status}" if resp.status >= 400 else None,
                )
                end_langfuse_observation(observation)
                return stream

            # Non-streaming: buffer and return
            resp_body = await resp.read()
            response_text = resp_body.decode(errors="replace")
            if self._usage_callback is not None:
                try:
                    payload = json.loads(resp_body)
                except json.JSONDecodeError:
                    payload = None
                if isinstance(payload, dict):
                    await self._record_usage_payload(payload)
            if resp.status >= 400:
                logger.warning(
                    "openrouter_proxy.upstream_error status=%d url=%s body=%s",
                    resp.status,
                    upstream_url,
                    resp_body[:500].decode(errors="replace"),
                )
            update_langfuse_observation(
                observation,
                output={"status": resp.status, "body": response_text},
                metadata={
                    "method": request.method,
                    "path": path,
                    "upstream_url": upstream_url,
                    "transformed": transformed,
                    "status": resp.status,
                    "streaming": False,
                },
                level="ERROR" if resp.status >= 400 else None,
                status_message=f"HTTP {resp.status}" if resp.status >= 400 else None,
            )
            end_langfuse_observation(observation)
            return web.Response(
                status=resp.status,
                headers={
                    k: v
                    for k, v in resp.headers.items()
                    if k.lower() not in ("transfer-encoding", "content-encoding")
                },
                body=resp_body,
            )
