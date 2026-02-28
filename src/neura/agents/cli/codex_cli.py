"""Codex CLI command builder and dual-protocol (JSONL + msg envelope) parser."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


@dataclass
class CodexSpawnConfig:
    """Configuration for spawning a Codex CLI process."""

    prompt: str
    cwd: str
    model: str | None = None
    sandbox_mode: str | None = None
    resume_session_id: str | None = None


# ---- Parsed message types ----


@dataclass
class CodexTaskStarted:
    """Codex has acknowledged the task and assigned a session ID."""

    session_id: str = ""


@dataclass
class CodexAssistantMessage:
    """Text output from the Codex assistant."""

    content: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class CodexExecCommand:
    """A shell command executed by Codex."""

    command: str = ""
    is_begin: bool = True
    output: str = ""
    exit_code: int = 0


@dataclass
class CodexPatchApply:
    """Codex applied a patch to files."""

    files: list[str] = field(default_factory=list)


@dataclass
class CodexTaskComplete:
    """Codex finished the task."""

    session_id: str = ""


@dataclass
class CodexError:
    """An error from the Codex process."""

    message: str = ""


def build_codex_args(config: CodexSpawnConfig) -> list[str]:
    """Build the CLI argument list for ``codex exec --json``.

    Args:
        config: Spawn configuration.

    Returns:
        List of command-line arguments.
    """
    args = ["codex", "exec", "--json"]

    if config.model:
        args.extend(["-m", config.model])

    if config.sandbox_mode:
        args.extend(["-c", f"sandbox_mode={config.sandbox_mode}"])

    if config.resume_session_id:
        args.append(config.resume_session_id)

    args.append(config.prompt)
    return args


def build_codex_env(config: CodexSpawnConfig) -> dict[str, str]:
    """Build environment variables for the Codex subprocess.

    Forwards relevant API keys from the current environment.

    Args:
        config: Spawn configuration (reserved for future use).

    Returns:
        Environment dict for subprocess.Popen.
    """
    env = dict(os.environ)
    # Forward API keys that Codex may need
    for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def parse_codex_message(
    data: dict[str, Any],
) -> (
    CodexTaskStarted
    | CodexAssistantMessage
    | CodexExecCommand
    | CodexPatchApply
    | CodexTaskComplete
    | CodexError
):
    """Parse a single JSON event from the Codex CLI stream.

    Codex uses a dual protocol: some events are top-level
    ``{"type": ...}`` objects, others are wrapped in ``{"msg": {...}}``.

    Args:
        data: Parsed JSON object from a single line of stream output.

    Returns:
        A typed message dataclass.
    """
    # Unwrap msg envelope if present
    inner = data.get("msg", data)
    msg_type = inner.get("type", "")

    if msg_type == "task_started":
        return CodexTaskStarted(session_id=inner.get("session_id", ""))

    if msg_type == "task_complete":
        return CodexTaskComplete(session_id=inner.get("session_id", ""))

    if msg_type == "message":
        return CodexAssistantMessage(content=inner.get("content", []))

    if msg_type == "exec_command_begin":
        return CodexExecCommand(
            command=inner.get("command", ""),
            is_begin=True,
        )

    if msg_type == "exec_command_end":
        return CodexExecCommand(
            command=inner.get("command", ""),
            is_begin=False,
            output=inner.get("output", ""),
            exit_code=inner.get("exit_code", 0),
        )

    if msg_type == "patch_apply":
        return CodexPatchApply(files=inner.get("files", []))

    if msg_type in ("error", "stream_error"):
        return CodexError(
            message=inner.get("message", "") or inner.get("error", ""),
        )

    # Unknown type — wrap as assistant message
    return CodexAssistantMessage(content=[])


def find_codex_session_id(cwd: str) -> str | None:
    """Try to locate the latest Codex session ID for a working directory.

    Codex stores session state in ``~/.codex/sessions/``.  This function
    scans that directory for the most recent session matching *cwd*.

    Args:
        cwd: Working directory used when the Codex session was started.

    Returns:
        Session ID string, or None if not found.
    """
    sessions_dir = Path.home() / ".codex" / "sessions"
    if not sessions_dir.is_dir():
        return None

    # Scan for session directories — each has a metadata.json
    best: tuple[float, str] | None = None
    for entry in sessions_dir.iterdir():
        if not entry.is_dir():
            continue
        meta_file = entry / "metadata.json"
        if not meta_file.exists():
            continue
        try:
            import json

            meta = json.loads(meta_file.read_text())
            if meta.get("cwd") == cwd:
                mtime = meta_file.stat().st_mtime
                if best is None or mtime > best[0]:
                    best = (mtime, entry.name)
        except (json.JSONDecodeError, OSError):
            continue

    return best[1] if best else None
