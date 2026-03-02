"""Codex CLI command builder and dual-protocol JSON parser."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


@dataclass
class CodexSpawnConfig:
    """Configuration for spawning a Codex CLI session."""

    prompt: str
    cwd: str
    model: str = "gpt-5"
    sandbox_mode: str = "full-auto"
    reasoning_effort: str | None = None
    web_search: bool = False
    resume_session_id: str | None = None


def build_codex_args(config: CodexSpawnConfig) -> list[str]:
    """Build CLI argument list for Codex."""
    args = ["codex", "exec", "--json"]
    if config.model:
        args += ["-m", config.model]
    if config.sandbox_mode:
        args += ["-c", f"sandbox_mode={config.sandbox_mode}"]
    if config.resume_session_id:
        args.append(config.resume_session_id)  # positional, NOT --resume
    args.append(config.prompt)
    return args


def build_codex_env(config: CodexSpawnConfig) -> dict[str, str]:
    """Forward API keys to Codex subprocess."""
    env = dict(os.environ)
    for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENROUTER_API_KEY"):
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env


# ---------------------------------------------------------------------------
# Dual-protocol message types
# ---------------------------------------------------------------------------


@dataclass
class CodexTaskStarted:
    """Codex session has started."""

    session_id: str = ""


@dataclass
class CodexAssistantMessage:
    """Assistant turn content from Codex."""

    content: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class CodexExecCommand:
    """Shell command execution event (begin or end)."""

    command: str = ""
    output: str = ""
    is_begin: bool = True


@dataclass
class CodexPatchApply:
    """File patch application event."""

    files: list[str] = field(default_factory=list)


@dataclass
class CodexTaskComplete:
    """Codex session has completed."""

    session_id: str = ""


@dataclass
class CodexError:
    """Error event from Codex."""

    message: str = ""


# Union type for all Codex message variants
CodexMessage = (
    CodexTaskStarted
    | CodexAssistantMessage
    | CodexExecCommand
    | CodexPatchApply
    | CodexTaskComplete
    | CodexError
)


def parse_codex_message(data: dict) -> CodexMessage:
    """Handle both msg-wrapper and item-based protocols."""
    inner = data.get("msg", data)  # Unwrap if msg-wrapper
    msg_type = inner.get("type", "")

    if msg_type == "task_started":
        return CodexTaskStarted(
            session_id=inner.get("session_id", ""),
        )
    elif msg_type == "message" and inner.get("role") == "assistant":
        return CodexAssistantMessage(
            content=inner.get("content", []),
        )
    elif msg_type == "exec_command_begin":
        return CodexExecCommand(
            command=inner.get("command", ""),
            output="",
            is_begin=True,
        )
    elif msg_type == "exec_command_end":
        return CodexExecCommand(
            command=inner.get("command", ""),
            output=inner.get("output", ""),
            is_begin=False,
        )
    elif msg_type == "patch_apply":
        return CodexPatchApply(
            files=inner.get("files", []),
        )
    elif msg_type == "task_complete":
        return CodexTaskComplete(
            session_id=inner.get("session_id", ""),
        )
    elif msg_type in ("error", "stream_error"):
        return CodexError(
            message=inner.get("message", inner.get("error", "")),
        )

    logger.warning("codex_cli.unknown_message_type", type=msg_type)
    return CodexAssistantMessage(
        content=[{"type": "text", "text": str(data)}],
    )


def find_codex_session_id(worktree_path: str) -> str | None:
    """Scan ~/.codex/sessions/*.jsonl for matching session by mtime+cwd."""
    sessions_dir = Path.home() / ".codex" / "sessions"
    if not sessions_dir.exists():
        return None
    for jsonl in sorted(
        sessions_dir.glob("*.jsonl"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        try:
            # Read last line and check if cwd matches
            lines = jsonl.read_text().strip().split("\n")
            if not lines:
                continue
            last = json.loads(lines[-1])
            if last.get("cwd", "") == worktree_path:
                return jsonl.stem
        except Exception:
            continue
    return None
