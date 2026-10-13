"""Full existing hosted workbench, using the official Python MCP 2.x transport.

``neura workbench tools`` discovers context, memory, claims, evidence and any
other advertised tools. ``neura workbench call NAME --args '{...}'`` invokes
one existing tool; it does not interpret tool results as local instructions.
``neura mcp`` forwards list/call over stdio without local native restore/launch.
Only NEURA_API_TOKEN is used; provider credentials are never read or sent.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from neura.sessions.client import (
    DEFAULT_API_URL,
    SessionClientError,
    personal_token,
    quiet_transport_logs,
    validate_api_url,
)
from neura.sessions.wire import CHILD_SESSIONS_FEATURE, CURRENT_WIRE, FEATURES_HEADER, WIRE_HEADER

MAX_ARGUMENT_BYTES = 64 * 1024
MAX_NATIVE_ARGUMENT_BYTES = 6 * 1024 * 1024
MAX_TOOL_PAGES = 100


def register_workbench_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("workbench", help="Use the full hosted employee workbench")
    commands = parser.add_subparsers(dest="workbench_command", required=True)
    tools = commands.add_parser("tools", help="Discover all existing tools and JSON schemas")
    call = commands.add_parser("call", help="Call any existing tool with JSON object arguments")
    call.add_argument("tool")
    call.add_argument("--args", default="{}", help="Tool arguments as a JSON object")
    for command in (tools, call):
        _connection_arguments(command)


def register_mcp_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("mcp", help="Stdio bridge to the full hosted workbench")
    _connection_arguments(parser)


def _connection_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--api-url", default=os.environ.get("NEURA_API_URL", DEFAULT_API_URL))
    parser.add_argument(
        "--allow-loopback-http",
        action="store_true",
        help="Allow unencrypted HTTP only on loopback for explicit local tests",
    )


async def _ignore_remote_log(*_: Any) -> None:
    pass


@asynccontextmanager
async def workbench_session(
    api_url: str = DEFAULT_API_URL, *, allow_loopback_http: bool = False
) -> AsyncIterator[Any]:
    origin = validate_api_url(api_url, allow_loopback_http=allow_loopback_http)
    token = personal_token()
    try:
        import httpx2
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
    except ImportError:
        raise SessionClientError("capability_unavailable") from None
    try:
        with quiet_transport_logs():
            async with (
                httpx2.AsyncClient(
                    # The wire header lets the server send this client the fields
                    # a pre-version-two client could not parse (no-repository
                    # workspace, recorded Claude permission mode, tool grants).
                    headers={
                        "Authorization": f"Bearer {token}",
                        WIRE_HEADER: str(CURRENT_WIRE),
                        FEATURES_HEADER: CHILD_SESSIONS_FEATURE,
                    },
                    verify=True,
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx2.Timeout(30.0, read=60.0),
                ) as http_client,
                streamable_http_client(
                    origin + "/mcp/agent-workbench/", http_client=http_client
                ) as (read, write),
                ClientSession(
                    read,
                    write,
                    read_timeout_seconds=60.0,
                    logging_callback=_ignore_remote_log,
                    message_handler=_ignore_remote_log,
                ) as session,
            ):
                await session.initialize()
                yield session
    except SessionClientError:
        raise
    except Exception:
        raise SessionClientError("workbench_failed") from None


async def discover_tools(session: Any) -> list[Any]:
    from mcp import types

    tools: list[Any] = []
    cursor: str | None = None
    seen: set[str] = set()
    for _ in range(MAX_TOOL_PAGES):
        params = types.PaginatedRequestParams(cursor=cursor) if cursor else None
        result = await session.list_tools(params=params)
        tools.extend(result.tools)
        cursor = result.next_cursor
        if not cursor:
            return tools
        if cursor in seen:
            break
        seen.add(cursor)
    raise SessionClientError("invalid_response")


def parse_tool_arguments(value: str, *, tool_name: str | None = None) -> dict[str, Any]:
    try:
        # The native wire envelope accommodates base64 for the 4 MiB decoded snapshot.
        limit = (
            MAX_NATIVE_ARGUMENT_BYTES
            if tool_name == "publish_native_snapshot"
            else MAX_ARGUMENT_BYTES
        )
        if len(value.encode("utf-8")) > limit:
            raise ValueError
        result = json.loads(value)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (ValueError, UnicodeError, RecursionError):
        raise SessionClientError("invalid_arguments") from None


async def _run_workbench(args: argparse.Namespace) -> int:
    arguments = (
        parse_tool_arguments(args.args, tool_name=args.tool)
        if args.workbench_command == "call"
        else None
    )
    async with workbench_session(
        args.api_url, allow_loopback_http=args.allow_loopback_http
    ) as session:
        tools = await discover_tools(session)
        if args.workbench_command == "tools":
            print(json.dumps([tool.model_dump(mode="json", by_alias=True) for tool in tools]))
            return 0
        if args.tool not in {tool.name for tool in tools}:
            raise SessionClientError("unknown_tool")
        result = await session.call_tool(args.tool, arguments)
        if result.is_error:
            raise SessionClientError("workbench_failed")
        print(result.model_dump_json(by_alias=True))
        return 0


def run_workbench_command(args: argparse.Namespace) -> int:
    try:
        return asyncio.run(_run_workbench(args))
    except SessionClientError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception:
        print("error: workbench request failed.", file=sys.stderr)
        return 1


async def _run_mcp(args: argparse.Namespace) -> int:
    from mcp import types
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    # Include stdio/server loggers created by the lazy imports in suppression.
    async with workbench_session(
        args.api_url, allow_loopback_http=args.allow_loopback_http
    ) as remote:

        async def list_tools(_: Any, params: Any) -> Any:
            try:
                return await remote.list_tools(params=params)
            except Exception:
                raise SessionClientError("workbench_failed") from None

        async def call_tool(_: Any, params: Any) -> Any:
            try:
                arguments = params.arguments or {}
                parse_tool_arguments(json.dumps(arguments, allow_nan=False), tool_name=params.name)
                tools = await discover_tools(remote)
                if params.name not in {tool.name for tool in tools}:
                    raise SessionClientError("unknown_tool")
                result = await remote.call_tool(params.name, arguments)
                if not result.is_error:
                    return result
            except Exception:
                pass
            return types.CallToolResult(
                is_error=True,
                content=[types.TextContent(type="text", text="Workbench tool call failed.")],
            )

        initialized = remote.initialize_result
        server = Server(
            "neura-workbench-bridge",
            instructions=initialized.instructions if initialized is not None else None,
            on_list_tools=list_tools,
            on_call_tool=call_tool,
        )
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
    return 0


def run_mcp_command(args: argparse.Namespace) -> int:
    try:
        return asyncio.run(_run_mcp(args))
    except SessionClientError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception:
        print("error: workbench bridge failed.", file=sys.stderr)
        return 1
