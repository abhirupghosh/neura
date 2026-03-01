"""Claude Code CLI command builder and stream-JSON message parser."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


class PermissionMode(enum.StrEnum):
    """Permission handling mode for Claude Code CLI."""

    DEFAULT = "default"
    PLAN = "plan"
    DANGEROUSLY_SKIP = "dangerously-skip-permissions"


@dataclass
class ClaudeSpawnConfig:
    """Configuration for spawning a Claude Code CLI session."""

    prompt: str
    cwd: str
    model: str | None = None
    permission_mode: PermissionMode = PermissionMode.DANGEROUSLY_SKIP
    resume_session_id: str | None = None
    system_prompt_append: str | None = None
    mcp_config_path: str | None = None
    allowed_tools: list[str] | None = None


def build_claude_args(config: ClaudeSpawnConfig) -> list[str]:
    """Build CLI argument list for Claude Code."""
    args = ["claude", "--verbose", "--output-format", "stream-json"]

    if config.model:
        args += ["--model", config.model]

    if config.permission_mode == PermissionMode.DANGEROUSLY_SKIP:
        args.append("--dangerously-skip-permissions")

    if config.resume_session_id:
        args += ["--resume", config.resume_session_id]

    args += ["-p", config.prompt]

    if config.mcp_config_path:
        args += ["--mcp-config", config.mcp_config_path]

    if config.system_prompt_append and not config.resume_session_id:
        args += ["--append-system-prompt", config.system_prompt_append]

    return args


def compose_system_prompt(
    repo_full: str,
    task_description: str,
    extra_context: str = "",
) -> str:
    """Build system prompt for Claude Code CLI sessions."""
    parts = [
        f"You are working on repository: {repo_full}",
        f"Task: {task_description}",
    ]
    if extra_context:
        parts.append(f"Additional context: {extra_context}")
    parts.append(
        "Follow the project's coding conventions. "
        "Commit your changes with descriptive messages. "
        "Create a PR when the task is complete."
    )
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Stream-JSON message types
# ---------------------------------------------------------------------------


@dataclass
class ClaudeInitMessage:
    """System init message with session ID, tools, and model."""

    session_id: str
    tools: list[dict[str, Any]] = field(default_factory=list)
    model: str = ""


@dataclass
class ClaudeAssistantMessage:
    """Assistant turn content (text, tool_use, etc.)."""

    content: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ClaudeUserMessage:
    """User turn content (tool_result, text, etc.)."""

    content: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ClaudeResultMessage:
    """Final result message with cost and duration."""

    result: str = ""
    is_error: bool = False
    duration_ms: int = 0
    cost_usd: float = 0.0
    session_id: str = ""


# Union type for all Claude message variants
ClaudeMessage = ClaudeInitMessage | ClaudeAssistantMessage | ClaudeUserMessage | ClaudeResultMessage


def parse_claude_message(data: dict) -> ClaudeMessage:
    """Route raw JSON to typed dataclass based on 'type' field."""
    msg_type = data.get("type", "")

    if msg_type == "system" and data.get("subtype") == "init":
        return ClaudeInitMessage(
            session_id=data.get("session_id", ""),
            tools=data.get("tools", []),
            model=data.get("model", ""),
        )
    elif msg_type == "assistant":
        return ClaudeAssistantMessage(
            content=data.get("message", {}).get("content", []),
        )
    elif msg_type == "user":
        return ClaudeUserMessage(
            content=data.get("message", {}).get("content", []),
        )
    elif msg_type == "result":
        return ClaudeResultMessage(
            result=data.get("result", ""),
            is_error=data.get("is_error", False),
            duration_ms=data.get("duration_ms", 0),
            cost_usd=data.get("cost_usd", 0.0),
            session_id=data.get("session_id", ""),
        )

    # Unknown message type -- return as assistant with raw data
    logger.warning("claude_cli.unknown_message_type", type=msg_type)
    return ClaudeAssistantMessage(
        content=[{"type": "text", "text": str(data)}],
    )
