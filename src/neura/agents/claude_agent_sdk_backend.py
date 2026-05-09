"""Claude Agent SDK backend — routes through OpenRouter via local proxy.

The local proxy rewrites Anthropic-format tool results (array content blocks)
to plain strings that OpenRouter accepts.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog

from neura.agents.base import AgentBackend, AgentResult, AgentStatus
from neura.agents.openrouter_proxy import OpenRouterProxy
from neura.config import get_settings
from neura.mcp.server_config import load_mcp_configs

if TYPE_CHECKING:
    from neura.slack.renderer import SlackMessageRenderer

logger = structlog.get_logger(__name__)

DEFAULT_TIMEOUT_SECONDS = 300

# Path to MCP server YAML definitions
_MCP_SERVERS_DIR = Path(__file__).resolve().parent.parent.parent.parent / "mcp_servers"

# Module-level singleton proxy (started lazily, shared across all backend instances)
_proxy: OpenRouterProxy | None = None
# NOTE: asyncio.Lock() at module level is safe on Python 3.10+ (no longer
# bound to a running event loop at creation time).  This project targets
# Python 3.11 so the pattern is correct.
_proxy_lock = asyncio.Lock()


def _summarize_input(tool_input: dict[str, Any]) -> str:
    """Create a short summary of tool input for display."""
    if "command" in tool_input:
        return str(tool_input["command"])[:200]
    if "file_path" in tool_input:
        return str(tool_input["file_path"])
    if "pattern" in tool_input:
        return str(tool_input["pattern"])
    if "prompt" in tool_input:
        return str(tool_input["prompt"])[:200]
    return str(tool_input)[:200]


def _extract_text(message: Any) -> str:
    """Extract text content from a tool result message."""
    if hasattr(message, "content"):
        parts = []
        for block in message.content:
            if hasattr(block, "text"):
                parts.append(block.text)
            elif hasattr(block, "content"):
                parts.append(str(block.content)[:500])
        return "\n".join(parts) if parts else str(message)
    return str(message)


def _is_tool_result(message: Any) -> bool:
    """Check if a message is a tool result."""
    return hasattr(message, "role") and getattr(message, "role", None) == "tool"


class ClaudeAgentSDKBackend(AgentBackend):
    """Agent backend using Claude Agent SDK routed through OpenRouter.

    Supports:
    - run(): Collects final output (standard AgentBackend interface)
    - run_streaming(): Streams SDK messages to a SlackMessageRenderer
    """

    # Maximum number of stderr lines to retain for error reporting.
    _STDERR_MAX_LINES = 50

    def __init__(
        self,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        api_key: str | None = None,
    ) -> None:
        self._timeout = timeout
        self._api_key = api_key or get_settings().OPENROUTER_API_KEY
        self._status = AgentStatus.IDLE
        self._stderr_lines: list[str] = []
        self._owned_proxy: OpenRouterProxy | None = None

    @staticmethod
    async def _ensure_proxy() -> OpenRouterProxy:
        """Start the shared OpenRouter proxy if not already running."""
        global _proxy  # noqa: PLW0603
        async with _proxy_lock:
            if _proxy is None:
                _proxy = OpenRouterProxy(upstream="https://openrouter.ai")
                await _proxy.start()
        return _proxy

    @staticmethod
    async def shutdown_proxy() -> None:
        """Stop the shared OpenRouter proxy and release its resources.

        Safe to call even if the proxy was never started.  Should be
        invoked during application shutdown (e.g. via FastAPI's
        ``on_event("shutdown")``).
        """
        global _proxy  # noqa: PLW0603
        async with _proxy_lock:
            if _proxy is not None:
                await _proxy.stop()
                _proxy = None
                logger.info("claude_agent_sdk.proxy_stopped")

    @property
    def name(self) -> str:
        return "claude-agent-sdk"

    @property
    def status(self) -> AgentStatus:
        return self._status

    @staticmethod
    def _build_mcp_servers(*, linear_token: str | None = None) -> dict[str, Any]:
        """Load MCP server configs from YAML and convert to SDK format.

        Args:
            linear_token: When provided, the ``Authorization`` header for the
                ``linear`` MCP server is overridden with this user-level token.
                This enables per-session user token injection.
        """
        configs = load_mcp_configs(_MCP_SERVERS_DIR)
        servers: dict[str, Any] = {}
        for cfg in configs:
            if cfg.transport == "stdio" and cfg.command:
                servers[cfg.name] = {
                    "type": "stdio",
                    "command": cfg.command,
                    "args": cfg.args,
                    "env": cfg.resolve_env(),
                }
            elif cfg.transport == "http":
                url = cfg.resolve_url()
                if not url:
                    continue
                headers = cfg.resolve_headers()

                # Inject per-user Linear token when available
                if cfg.name == "linear" and linear_token:
                    headers["Authorization"] = f"Bearer {linear_token}"

                # Skip servers with empty auth tokens (not yet configured)
                if any(
                    v.strip() == "" or v.endswith("Bearer ") or v == "Bearer "
                    for v in headers.values()
                ):
                    logger.debug("claude_agent_sdk.mcp_skipped_empty_auth", name=cfg.name)
                    continue
                server_cfg: dict[str, Any] = {
                    "type": "http",
                    "url": url,
                }
                if headers:
                    server_cfg["headers"] = headers
                servers[cfg.name] = server_cfg
        if servers:
            logger.info("claude_agent_sdk.mcp_servers_loaded", count=len(servers))
        return servers

    def _collect_stderr(self) -> str:
        """Return collected stderr lines as a single string and clear the buffer."""
        text = "\n".join(self._stderr_lines).strip()
        self._stderr_lines.clear()
        return text

    @staticmethod
    def _extract_real_error(exc: Exception) -> str:
        """Extract a human-readable error from a ProcessError or generic exception.

        The Claude Agent SDK wraps CLI failures in ``ProcessError`` with a
        hardcoded ``stderr="Check stderr output for details"`` message that
        is unhelpful.  When actual stderr content was captured via the
        callback we replace the generic message with the real output.
        """
        try:
            from claude_agent_sdk._errors import ProcessError
        except (ImportError, ModuleNotFoundError):
            return str(exc)

        if isinstance(exc, ProcessError):
            return f"CLI process failed (exit code {exc.exit_code})"
        return str(exc)

    async def _build_options(self, working_dir: Path, **kwargs: Any) -> Any:
        """Build ClaudeAgentOptions for the SDK query call."""
        from claude_agent_sdk import ClaudeAgentOptions

        model = str(kwargs.get("model") or get_settings().DEFAULT_AGENT_MODEL)
        system_prompt = str(kwargs.get("system_prompt") or "")
        max_turns = int(kwargs.get("max_turns", 10))

        # Reset stderr buffer for this run.
        self._stderr_lines.clear()

        def _on_stderr(line: str) -> None:
            stripped = line.rstrip()
            logger.warning("claude_cli.stderr", line=stripped)
            if len(self._stderr_lines) < self._STDERR_MAX_LINES:
                self._stderr_lines.append(stripped)

        linear_token = kwargs.get("linear_token")
        mcp_servers = self._build_mcp_servers(
            linear_token=str(linear_token) if linear_token else None,
        )

        # Route through a proxy to rewrite tool results for OpenRouter. A
        # per-run proxy is used only when usage attribution is needed.
        usage_callback = kwargs.get("openrouter_usage_callback")
        if usage_callback is not None:
            proxy = OpenRouterProxy(
                upstream="https://openrouter.ai",
                usage_callback=usage_callback,  # type: ignore[arg-type]
            )
            await proxy.start()
            self._owned_proxy = proxy
        else:
            proxy = await self._ensure_proxy()

        return ClaudeAgentOptions(
            model=model,
            system_prompt=system_prompt or None,
            cwd=str(working_dir),
            permission_mode="bypassPermissions",
            max_turns=max_turns,
            allowed_tools=kwargs.get("allowed_tools") or [],
            mcp_servers=mcp_servers,
            env={
                "ANTHROPIC_BASE_URL": proxy.base_url,
                "ANTHROPIC_AUTH_TOKEN": self._api_key,
                "ANTHROPIC_API_KEY": "",
                "CLAUDECODE": "",  # Allow launching inside a Claude Code session
            },
            stderr=_on_stderr,
        )

    async def _stop_owned_proxy(self) -> None:
        if self._owned_proxy is None:
            return
        await self._owned_proxy.stop()
        self._owned_proxy = None

    async def run(self, prompt: str, working_dir: Path, **kwargs: object) -> AgentResult:
        """Standard non-streaming run. Collects final output."""
        from claude_agent_sdk import query
        from claude_agent_sdk.types import AssistantMessage, ResultMessage

        self._status = AgentStatus.RUNNING
        start = time.monotonic()
        last_text = ""
        final = ""

        try:
            options = await self._build_options(working_dir, **kwargs)

            async for message in query(prompt=prompt, options=options):
                if isinstance(message, ResultMessage):
                    final = message.result or last_text
                elif isinstance(message, AssistantMessage):
                    for block in message.content:
                        if hasattr(block, "text"):
                            last_text = block.text

            elapsed = time.monotonic() - start
            self._status = AgentStatus.COMPLETED

            return AgentResult(
                output=final or last_text,
                exit_code=0,
                duration_seconds=elapsed,
                backend=self.name,
            )

        except Exception as exc:
            elapsed = time.monotonic() - start
            self._status = AgentStatus.FAILED
            captured_stderr = self._collect_stderr()
            error_summary = self._extract_real_error(exc)
            if captured_stderr:
                error_summary = f"{error_summary}\n{captured_stderr}"
            logger.error(
                "claude_agent_sdk.run_failed",
                error=str(exc),
                stderr=captured_stderr or "(none)",
            )
            return AgentResult(
                output="",
                exit_code=1,
                duration_seconds=elapsed,
                backend=self.name,
                error=error_summary,
            )
        finally:
            await self._stop_owned_proxy()

    async def run_streaming(
        self,
        prompt: str,
        working_dir: Path,
        renderer: SlackMessageRenderer,
        **kwargs: object,
    ) -> AgentResult:
        """Streaming run — pushes updates to SlackMessageRenderer."""
        from claude_agent_sdk import query
        from claude_agent_sdk.types import AssistantMessage, ResultMessage

        self._status = AgentStatus.RUNNING
        start = time.monotonic()
        last_text = ""
        final = ""

        try:
            options = await self._build_options(working_dir, **kwargs)
            await renderer.start()

            async for message in query(prompt=prompt, options=options):
                if isinstance(message, AssistantMessage):
                    for block in message.content:
                        if hasattr(block, "text"):
                            last_text = block.text
                        elif hasattr(block, "name"):
                            # Tool use block
                            tool_input = getattr(block, "input", {})
                            if block.name == "Task":
                                subagent = tool_input.get("subagent_type", "unknown")
                                await renderer.on_tool_call(
                                    f"Agent: {subagent}",
                                    str(tool_input.get("prompt", ""))[:200],
                                )
                            else:
                                await renderer.on_tool_call(
                                    block.name, _summarize_input(tool_input)
                                )
                elif _is_tool_result(message):
                    await renderer.on_tool_result(_extract_text(message))
                elif isinstance(message, ResultMessage):
                    final = message.result or last_text

            elapsed = time.monotonic() - start
            self._status = AgentStatus.COMPLETED

            output = final or last_text
            await renderer.on_complete(
                output,
                model=str(kwargs.get("model") or get_settings().DEFAULT_AGENT_MODEL),
                duration=elapsed,
            )

            return AgentResult(
                output=output,
                exit_code=0,
                duration_seconds=elapsed,
                backend=self.name,
            )

        except Exception as exc:
            elapsed = time.monotonic() - start
            self._status = AgentStatus.FAILED
            captured_stderr = self._collect_stderr()
            error_summary = self._extract_real_error(exc)
            if captured_stderr:
                error_summary = f"{error_summary}\n{captured_stderr}"
            logger.error(
                "claude_agent_sdk.streaming_failed",
                error=str(exc),
                stderr=captured_stderr or "(none)",
            )
            try:
                await renderer.on_error(error_summary)
            except Exception:
                logger.warning(
                    "claude_agent_sdk.renderer_on_error_failed",
                    original_error=str(exc),
                )
            return AgentResult(
                output="",
                exit_code=1,
                duration_seconds=elapsed,
                backend=self.name,
                error=error_summary,
            )
        finally:
            await self._stop_owned_proxy()

    async def stop(self) -> None:
        """Stop any running agent process."""
        self._status = AgentStatus.STOPPED
