"""Tool executor: routes tool calls to appropriate backends (NEURA-294).

Supports three execution modes:
- **MCP tools**: forwarded to an MCP client manager.
- **Builtin tools**: direct Python function invocations.
- **Skill-sourced tools**: load skill content for prompt injection.
"""

from __future__ import annotations

import importlib
import time
from dataclasses import dataclass, field
from typing import Any

import structlog

from neura.agents.schema import ToolDefinition
from neura.errors import ToolExecutionError, ToolNotFoundError
from neura.tools.registry import ToolRegistry

log = structlog.get_logger()


@dataclass
class ToolResult:
    """Result of a single tool execution."""

    output: str = ""
    error: str | None = None
    duration_ms: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def success(self) -> bool:
        """True when the tool completed without error."""
        return self.error is None


class ToolExecutor:
    """Execute tools by routing to the correct backend.

    Parameters:
        registry: The tool registry to look up definitions.
        mcp_client: Optional MCP client manager for MCP tool calls.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        mcp_client: Any | None = None,
    ) -> None:
        self._registry = registry
        self._mcp_client = mcp_client
        # Cache of resolved callable references.
        self._builtin_cache: dict[str, Any] = {}

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> ToolResult:
        """Execute a tool and return the result.

        Args:
            tool_name: Name of the tool to execute.
            arguments: Keyword arguments to pass to the tool.
            session_id: Optional session for context / logging.

        Returns:
            ToolResult with output or error.

        Raises:
            ToolNotFoundError: If the tool is not registered.
            ToolExecutionError: If execution fails unexpectedly.
        """
        arguments = arguments or {}
        try:
            tool = self._registry.get(tool_name)
        except KeyError as exc:
            raise ToolNotFoundError(str(exc)) from exc

        start = time.monotonic()
        try:
            if tool.mcp_server:
                result = await self._execute_mcp(tool, arguments)
            elif tool.function_ref:
                result = await self._execute_builtin(tool, arguments)
            elif tool.command_template:
                result = self._execute_command_template(tool, arguments)
            else:
                result = ToolResult(
                    error=f"Tool '{tool_name}' has no execution backend configured"
                )
        except ToolExecutionError:
            raise
        except Exception as exc:
            log.error("tool_execution_error", tool=tool_name, exc_info=True)
            raise ToolExecutionError(
                f"Tool '{tool_name}' execution failed: {exc}"
            ) from exc
        finally:
            elapsed_ms = (time.monotonic() - start) * 1000

        result.duration_ms = elapsed_ms

        log.info(
            "tool_executed",
            tool=tool_name,
            session_id=session_id,
            success=result.success,
            duration_ms=round(elapsed_ms, 2),
        )
        return result

    # ------------------------------------------------------------------
    # Backend implementations
    # ------------------------------------------------------------------

    async def _execute_mcp(
        self,
        tool: ToolDefinition,
        arguments: dict[str, Any],
    ) -> ToolResult:
        """Forward the call to the MCP client manager."""
        if self._mcp_client is None:
            return ToolResult(error="MCP client manager is not configured")

        try:
            if hasattr(self._mcp_client, "call_tool"):
                response = await self._mcp_client.call_tool(
                    server_name=tool.mcp_server,
                    tool_name=tool.name,
                    arguments=arguments,
                )
                output = str(response) if response is not None else ""
                return ToolResult(output=output)
            return ToolResult(error="MCP client does not support call_tool")
        except Exception as exc:
            return ToolResult(error=f"MCP execution error: {exc}")

    async def _execute_builtin(
        self,
        tool: ToolDefinition,
        arguments: dict[str, Any],
    ) -> ToolResult:
        """Resolve and call a Python function reference.

        function_ref is expected to be a dotted path like
        ``neura.tools.meta_tools.tool_search``.
        """
        func = self._resolve_function(tool.function_ref)  # type: ignore[arg-type]
        if func is None:
            return ToolResult(error=f"Cannot resolve function_ref: {tool.function_ref}")

        import inspect

        if inspect.iscoroutinefunction(func):
            output = await func(**arguments)
        else:
            output = func(**arguments)

        return ToolResult(output=str(output) if output is not None else "")

    @staticmethod
    def _execute_command_template(
        tool: ToolDefinition,
        arguments: dict[str, Any],
    ) -> ToolResult:
        """Render a command template (no actual execution -- returns the rendered string)."""
        try:
            rendered = tool.command_template.format(**arguments)  # type: ignore[union-attr]
            return ToolResult(output=rendered)
        except KeyError as exc:
            return ToolResult(error=f"Missing template argument: {exc}")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _resolve_function(self, dotted_path: str) -> Any | None:
        """Import and return the callable at *dotted_path*.

        Results are cached for the lifetime of this executor.
        """
        if dotted_path in self._builtin_cache:
            return self._builtin_cache[dotted_path]

        try:
            module_path, _, attr_name = dotted_path.rpartition(".")
            module = importlib.import_module(module_path)
            func = getattr(module, attr_name)
            self._builtin_cache[dotted_path] = func
            return func
        except Exception:
            log.warning("function_resolve_failed", path=dotted_path, exc_info=True)
            return None
