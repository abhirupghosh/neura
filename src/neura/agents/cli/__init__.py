"""CLI agent orchestrator — subprocess-based Claude Code and Codex backends."""

from __future__ import annotations

from neura.agents.cli.claude_cli import (
    ClaudeAssistantMessage,
    ClaudeInitMessage,
    ClaudeMessage,
    ClaudeResultMessage,
    ClaudeSpawnConfig,
    ClaudeUserMessage,
    PermissionMode,
    build_claude_args,
    compose_system_prompt,
    parse_claude_message,
)
from neura.agents.cli.codex_cli import (
    CodexAssistantMessage,
    CodexError,
    CodexExecCommand,
    CodexMessage,
    CodexPatchApply,
    CodexSpawnConfig,
    CodexTaskComplete,
    CodexTaskStarted,
    build_codex_args,
    build_codex_env,
    find_codex_session_id,
    parse_codex_message,
)
from neura.agents.cli.orchestrator import AgentOrchestrator, SessionMetadata
from neura.agents.cli.process_manager import (
    ManagedProcess,
    OutputEvent,
    ProcessManager,
    SessionStatus,
)

__all__ = [
    "AgentOrchestrator",
    "ClaudeAssistantMessage",
    "ClaudeInitMessage",
    "ClaudeMessage",
    "ClaudeResultMessage",
    "ClaudeSpawnConfig",
    "ClaudeUserMessage",
    "CodexAssistantMessage",
    "CodexError",
    "CodexExecCommand",
    "CodexMessage",
    "CodexPatchApply",
    "CodexSpawnConfig",
    "CodexTaskComplete",
    "CodexTaskStarted",
    "ManagedProcess",
    "OutputEvent",
    "PermissionMode",
    "ProcessManager",
    "SessionMetadata",
    "SessionStatus",
    "build_claude_args",
    "build_codex_args",
    "build_codex_env",
    "compose_system_prompt",
    "find_codex_session_id",
    "parse_claude_message",
    "parse_codex_message",
]
