"""Agent orchestrator — high-level session management for CLI agents."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

import structlog

from neura.agents.cli.claude_cli import ClaudeSpawnConfig, build_claude_args
from neura.agents.cli.codex_cli import CodexSpawnConfig, build_codex_args, build_codex_env
from neura.agents.cli.mcp_config import create_mcp_config
from neura.agents.cli.process_manager import ManagedProcess, ProcessManager, SessionStatus

logger = structlog.get_logger(__name__)


@dataclass
class SessionMetadata:
    """Metadata for an orchestrator-managed session."""

    session_id: str
    tool: str = "claude"
    name: str = ""
    prompt: str = ""
    worktree_path: str = ""
    branch: str = ""
    base_commit: str = ""
    base_branch: str = ""
    status: SessionStatus = SessionStatus.INITIALIZING
    mcp_config_path: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class AgentOrchestrator:
    """Orchestrate CLI agent sessions with worktree isolation.

    Combines the WorktreeManager (for git isolation) with the
    ProcessManager (for subprocess lifecycle) to provide a simple
    API for creating, monitoring, and destroying agent sessions.

    Args:
        worktree_manager: Manages git worktrees for isolation.
        process_manager: Manages CLI subprocesses.
    """

    def __init__(
        self,
        worktree_manager: Any,
        process_manager: ProcessManager | None = None,
    ) -> None:
        self._wt = worktree_manager
        self._pm = process_manager or ProcessManager()
        self.sessions: dict[str, SessionMetadata] = {}

    async def create_session(
        self,
        prompt: str,
        tool: str = "claude",
        name: str | None = None,
        model: str | None = None,
        repo_full_name: str | None = None,
        system_prompt_append: str | None = None,
        **kwargs: Any,
    ) -> str:
        """Create a new agent session with worktree isolation.

        Args:
            prompt: The task prompt.
            tool: Agent backend ("claude" or "codex").
            name: Human-friendly session name.
            model: LLM model override.
            repo_full_name: Repository in ``owner/repo`` format.
            system_prompt_append: Extra system prompt text.
            **kwargs: Additional options forwarded to the spawn config.

        Returns:
            Session ID string.
        """
        session_id = uuid.uuid4().hex[:16]

        # Create worktree
        wt_info = await self._wt.create_worktree(name or session_id)
        worktree_path = (
            wt_info.get("worktree_path", str(wt_info))
            if isinstance(wt_info, dict)
            else str(wt_info)
        )
        branch = wt_info.get("branch", "") if isinstance(wt_info, dict) else ""
        base_commit = wt_info.get("base_commit", "") if isinstance(wt_info, dict) else ""
        base_branch = wt_info.get("base_branch", "") if isinstance(wt_info, dict) else ""

        # Create MCP config
        mcp_config_path = create_mcp_config(session_id)

        # Build args and spawn process
        if tool == "codex":
            config = CodexSpawnConfig(prompt=prompt, cwd=worktree_path, model=model)
            args = build_codex_args(config)
            env = build_codex_env(config)
        else:
            config = ClaudeSpawnConfig(
                prompt=prompt,
                cwd=worktree_path,
                model=model,
                system_prompt_append=system_prompt_append,
                mcp_config_path=mcp_config_path,
            )
            args = build_claude_args(config)
            env = None

        self._pm.spawn(
            session_id=session_id,
            args=args,
            cwd=worktree_path,
            env=env,
            tool=tool,
        )

        meta = SessionMetadata(
            session_id=session_id,
            tool=tool,
            name=name or session_id,
            prompt=prompt,
            worktree_path=worktree_path,
            branch=branch,
            base_commit=base_commit,
            base_branch=base_branch,
            status=SessionStatus.INITIALIZING,
            mcp_config_path=mcp_config_path,
        )
        self.sessions[session_id] = meta

        logger.info(
            "orchestrator.session_created",
            session_id=session_id,
            tool=tool,
            name=name,
            worktree_path=worktree_path,
        )
        return session_id

    async def stop_session(self, session_id: str) -> None:
        """Stop the process for *session_id* without removing the worktree."""
        self._pm.kill(session_id)
        meta = self.sessions.get(session_id)
        if meta:
            meta.status = SessionStatus.STOPPED

    async def destroy_session(self, session_id: str) -> None:
        """Stop the process and remove the worktree for *session_id*."""
        self._pm.kill(session_id)
        meta = self.sessions.pop(session_id, None)
        if meta and meta.worktree_path:
            try:
                await self._wt.remove_worktree(meta.worktree_path)
            except Exception:
                logger.warning(
                    "orchestrator.worktree_removal_failed",
                    session_id=session_id,
                    worktree_path=meta.worktree_path,
                )

    def get_session(self, session_id: str) -> SessionMetadata | None:
        """Return session metadata, or None."""
        return self.sessions.get(session_id)

    def get_process(self, session_id: str) -> ManagedProcess | None:
        """Return the managed process for *session_id*, or None."""
        return self._pm.get(session_id)

    def list_sessions(self) -> list[SessionMetadata]:
        """Return all tracked sessions."""
        return list(self.sessions.values())
