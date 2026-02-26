"""Tests for the ToolExecutor (NEURA-294)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.agents.schema import ToolCategory, ToolDefinition, ToolTier
from neura.errors import ToolNotFoundError
from neura.tools.executor import ToolExecutor, ToolResult
from neura.tools.registry import ToolRegistry


def _tool(
    name: str,
    function_ref: str | None = None,
    command_template: str | None = None,
    mcp_server: str | None = None,
) -> ToolDefinition:
    return ToolDefinition(
        name=name,
        description=f"Tool {name}",
        function_ref=function_ref,
        command_template=command_template,
        mcp_server=mcp_server,
        tier=ToolTier.DEFERRED,
        category=ToolCategory.CUSTOM,
    )


@pytest.fixture
def registry() -> ToolRegistry:
    r = ToolRegistry()
    r.register(_tool("cmd_tool", command_template="echo {message}"))
    r.register(
        _tool("builtin_tool", function_ref="neura.tools.meta_tools.list_categories")
    )
    r.register(_tool("mcp_tool", mcp_server="test-server"))
    r.register(_tool("no_backend"))
    return r


class TestToolResult:
    def test_success(self) -> None:
        r = ToolResult(output="ok")
        assert r.success is True

    def test_failure(self) -> None:
        r = ToolResult(error="boom")
        assert r.success is False


class TestToolExecutor:
    @pytest.fixture
    def executor(self, registry: ToolRegistry) -> ToolExecutor:
        return ToolExecutor(registry=registry)

    @pytest.mark.asyncio
    async def test_unknown_tool_raises(self, executor: ToolExecutor) -> None:
        with pytest.raises(ToolNotFoundError):
            await executor.execute("nonexistent")

    @pytest.mark.asyncio
    async def test_command_template(self, executor: ToolExecutor) -> None:
        result = await executor.execute("cmd_tool", {"message": "hello"})
        assert result.success
        assert result.output == "echo hello"
        assert result.duration_ms > 0

    @pytest.mark.asyncio
    async def test_command_template_missing_arg(self, executor: ToolExecutor) -> None:
        result = await executor.execute("cmd_tool", {})
        assert result.success is False
        assert "Missing template argument" in (result.error or "")

    @pytest.mark.asyncio
    async def test_no_backend_returns_error(self, executor: ToolExecutor) -> None:
        result = await executor.execute("no_backend")
        assert result.success is False
        assert "no execution backend" in (result.error or "")

    @pytest.mark.asyncio
    async def test_builtin_function(self, executor: ToolExecutor) -> None:
        # list_categories does not need meta_tools configured.
        result = await executor.execute("builtin_tool")
        assert result.success
        assert "FILESYSTEM" in result.output


class TestToolExecutorMCP:
    @pytest.mark.asyncio
    async def test_mcp_execution(self) -> None:
        registry = ToolRegistry()
        registry.register(_tool("mcp_tool", mcp_server="server-a"))
        mock_mcp = AsyncMock()
        mock_mcp.call_tool.return_value = {"result": "data"}
        executor = ToolExecutor(registry=registry, mcp_client=mock_mcp)

        result = await executor.execute("mcp_tool", {"arg": "value"})
        assert result.success
        mock_mcp.call_tool.assert_called_once_with(
            server="server-a",
            tool_name="mcp_tool",
            arguments={"arg": "value"},
        )

    @pytest.mark.asyncio
    async def test_mcp_no_client(self) -> None:
        registry = ToolRegistry()
        registry.register(_tool("mcp_tool", mcp_server="server-a"))
        executor = ToolExecutor(registry=registry, mcp_client=None)
        result = await executor.execute("mcp_tool")
        assert result.success is False
        assert "not configured" in (result.error or "")

    @pytest.mark.asyncio
    async def test_mcp_error(self) -> None:
        registry = ToolRegistry()
        registry.register(_tool("mcp_tool", mcp_server="server-a"))
        mock_mcp = AsyncMock()
        mock_mcp.call_tool.side_effect = RuntimeError("connection lost")
        executor = ToolExecutor(registry=registry, mcp_client=mock_mcp)
        result = await executor.execute("mcp_tool")
        assert result.success is False
        assert "connection lost" in (result.error or "")
