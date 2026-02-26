"""Claude Agent SDK backend — routes through OpenRouter."""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog

from neura.agents.base import AgentBackend, AgentResult, AgentStatus
from neura.config import get_settings

if TYPE_CHECKING:
    from neura.agents.registry import AgentRegistry
    from neura.slack.renderer import SlackMessageRenderer

logger = structlog.get_logger(__name__)

DEFAULT_TIMEOUT_SECONDS = 300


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

    def __init__(self, *, timeout: float = DEFAULT_TIMEOUT_SECONDS, api_key: str | None = None) -> None:
        self._timeout = timeout
        self._api_key = api_key or get_settings().OPENROUTER_API_KEY
        self._status = AgentStatus.IDLE

    @property
    def name(self) -> str:
        return "claude-agent-sdk"

    @property
    def status(self) -> AgentStatus:
        return self._status

    def _build_options(self, working_dir: Path, **kwargs: Any) -> Any:
        """Build ClaudeAgentOptions for the SDK query call."""
        from claude_agent_sdk import ClaudeAgentOptions

        model = str(kwargs.get("model") or get_settings().DEFAULT_AGENT_MODEL)
        system_prompt = str(kwargs.get("system_prompt") or "")
        max_turns = int(kwargs.get("max_turns", 10))

        return ClaudeAgentOptions(
            model=model,
            system_prompt=system_prompt or None,
            cwd=str(working_dir),
            permission_mode="bypassPermissions",
            max_turns=max_turns,
            allowed_tools=kwargs.get("allowed_tools") or [],
            env={
                "ANTHROPIC_BASE_URL": "https://openrouter.ai/api",
                "ANTHROPIC_AUTH_TOKEN": self._api_key,
                "ANTHROPIC_API_KEY": "",
                "CLAUDECODE": "",  # Allow launching inside a Claude Code session
            },
        )

    async def run(self, prompt: str, working_dir: Path, **kwargs: object) -> AgentResult:
        """Standard non-streaming run. Collects final output."""
        from claude_agent_sdk import query
        from claude_agent_sdk.types import AssistantMessage, ResultMessage

        self._status = AgentStatus.RUNNING
        start = time.monotonic()
        last_text = ""
        final = ""

        try:
            options = self._build_options(working_dir, **kwargs)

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
            logger.error("claude_agent_sdk.run_failed", error=str(exc))
            return AgentResult(
                output="",
                exit_code=1,
                duration_seconds=elapsed,
                backend=self.name,
                error=str(exc),
            )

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
            options = self._build_options(working_dir, **kwargs)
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
            logger.error("claude_agent_sdk.streaming_failed", error=str(exc))
            try:
                await renderer.on_error(str(exc))
            except Exception:
                logger.warning("claude_agent_sdk.renderer_on_error_failed", original_error=str(exc))
            return AgentResult(
                output="",
                exit_code=1,
                duration_seconds=elapsed,
                backend=self.name,
                error=str(exc),
            )

    async def stop(self) -> None:
        """Stop any running agent process."""
        self._status = AgentStatus.STOPPED
