"""Claude CLI command builder and streaming JSON message parser."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class PermissionMode(StrEnum):
    """Permission mode for the Claude CLI."""

    DEFAULT = "default"
    PLAN = "plan"
    DANGEROUSLY_SKIP = "dangerously-skip-permissions"


@dataclass
class ClaudeSpawnConfig:
    """Configuration for spawning a Claude CLI process."""

    prompt: str
    cwd: str
    model: str | None = None
    permission_mode: PermissionMode = PermissionMode.DANGEROUSLY_SKIP
    system_prompt_append: str | None = None
    resume_session_id: str | None = None
    mcp_config_path: str | None = None
    max_turns: int | None = None


@dataclass
class ClaudeInitMessage:
    """Parsed init (system) message from Claude CLI stream."""

    session_id: str
    tools: list[dict[str, Any]] = field(default_factory=list)
    model: str = ""


@dataclass
class ClaudeAssistantMessage:
    """Parsed assistant message from Claude CLI stream."""

    content: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ClaudeUserMessage:
    """Parsed user (tool_result) message from Claude CLI stream."""

    content: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ClaudeResultMessage:
    """Parsed result message from Claude CLI stream."""

    result: str = ""
    is_error: bool = False
    duration_ms: int = 0
    cost_usd: float = 0.0
    session_id: str = ""


def build_claude_args(config: ClaudeSpawnConfig) -> list[str]:
    """Build the CLI argument list for ``claude``.

    Args:
        config: Spawn configuration.

    Returns:
        List of command-line arguments.
    """
    args = ["claude", "--verbose", "--output-format", "stream-json"]

    if config.model:
        args.extend(["--model", config.model])

    if config.permission_mode == PermissionMode.DANGEROUSLY_SKIP:
        args.append("--dangerously-skip-permissions")

    if config.max_turns is not None:
        args.extend(["--max-turns", str(config.max_turns)])

    if config.mcp_config_path:
        args.extend(["--mcp-config", config.mcp_config_path])

    if config.resume_session_id:
        args.extend(["--resume", config.resume_session_id])
    else:
        # Only add system prompt on fresh sessions
        if config.system_prompt_append:
            args.extend(["--append-system-prompt", config.system_prompt_append])

    args.extend(["-p", config.prompt])
    return args


def compose_system_prompt(
    repo_full_name: str,
    task_description: str,
    extra_context: str | None = None,
) -> str:
    """Compose a system prompt for appending to the Claude CLI.

    Args:
        repo_full_name: Repository in ``owner/repo`` format.
        task_description: High-level task description.
        extra_context: Optional additional context (e.g. PR info).

    Returns:
        Composed prompt string.
    """
    parts = [
        f"You are working on the repository: {repo_full_name}.",
        f"Task: {task_description}",
    ]
    if extra_context:
        parts.append(f"Context: {extra_context}")
    return "\n".join(parts)


def parse_claude_message(
    data: dict[str, Any],
) -> ClaudeInitMessage | ClaudeAssistantMessage | ClaudeUserMessage | ClaudeResultMessage:
    """Parse a single JSON event from the Claude CLI stream.

    Args:
        data: Parsed JSON object from a single line of stream output.

    Returns:
        A typed message dataclass.
    """
    msg_type = data.get("type", "")

    if msg_type == "system" and data.get("subtype") == "init":
        return ClaudeInitMessage(
            session_id=data.get("session_id", ""),
            tools=data.get("tools", []),
            model=data.get("model", ""),
        )

    if msg_type == "result":
        return ClaudeResultMessage(
            result=data.get("result", ""),
            is_error=data.get("is_error", False),
            duration_ms=data.get("duration_ms", 0),
            cost_usd=data.get("cost_usd", 0.0),
            session_id=data.get("session_id", ""),
        )

    if msg_type == "user":
        message = data.get("message", {})
        return ClaudeUserMessage(
            content=message.get("content", []),
        )

    if msg_type == "assistant":
        message = data.get("message", {})
        return ClaudeAssistantMessage(
            content=message.get("content", []),
        )

    # Unknown type — wrap as assistant message
    return ClaudeAssistantMessage(content=[])
