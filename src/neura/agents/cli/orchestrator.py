"""Agent Orchestrator — session lifecycle for CLI agent backends."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog

from neura.agents.cli.claude_cli import (
    ClaudeSpawnConfig,
    build_claude_args,
    compose_system_prompt,
)
from neura.agents.cli.codex_cli import (
    CodexSpawnConfig,
    build_codex_args,
    build_codex_env,
)
from neura.agents.cli.process_manager import (
    OutputEvent,
    ProcessManager,
    SessionStatus,
)
from neura.git.worktree import WorktreeManager

logger = structlog.get_logger(__name__)


@dataclass
class SessionMetadata:
    """Metadata tracked for each CLI agent session."""

    session_id: str
    tool: str
    name: str
    status: SessionStatus
    worktree_path: str
    branch: str
    base_commit: str
    base_branch: str
    agent_session_id: str | None = None
    mcp_config_path: str | None = None
    created_at: float = field(default_factory=time.time)
    exit_code: int | None = None
    total_cost_usd: float | None = None
    duration_ms: int | None = None


class AgentOrchestrator:
    """Coordinates WorktreeManager + ProcessManager for CLI agent sessions.

    Responsibilities:
    - Creates an isolated git worktree per session.
    - Builds the correct CLI args for Claude Code or Codex.
    - Spawns the subprocess via ProcessManager.
    - Tracks session metadata and propagates status/output callbacks.
    - Provides stop (preserve worktree) and destroy (remove worktree) operations.
    """

    def __init__(
        self,
        worktree_manager: WorktreeManager,
        process_manager: ProcessManager,
        session_repo: Any | None = None,
    ) -> None:
        self._wt = worktree_manager
        self._pm = process_manager
        self._repo = session_repo
        self.sessions: dict[str, SessionMetadata] = {}

    async def create_session(
        self,
        prompt: str,
        tool: str = "claude",
        name: str = "",
        base_branch: str = "main",
        repo_full: str = "",
        output_callback: Callable[[OutputEvent], None] | None = None,
        status_callback: Callable[[str, SessionStatus], None] | None = None,
    ) -> str:
        """Create a new CLI agent session.

        Steps:
            1. Generate session_id.
            2. Sanitize name into a branch name.
            3. Create an isolated worktree.
            4. Build CLI args (Claude or Codex).
            5. Spawn the process.
            6. Track in ``self.sessions``.
            7. Return session_id.
        """
        session_id = uuid.uuid4().hex[:12]
        branch_name = f"cli/{name or session_id}"

        # 1. Create worktree — returns dict with worktree_path, branch,
        #    base_commit, base_branch.
        wt_info = await self._wt.create_worktree(branch_name)
        worktree_path = str(wt_info["worktree_path"])

        # 2. Build CLI args for the chosen tool.
        env: dict[str, str] | None = None
        if tool == "codex":
            config = CodexSpawnConfig(prompt=prompt, cwd=worktree_path)
            args = build_codex_args(config)
            env = build_codex_env(config)
        else:
            system_prompt = compose_system_prompt(
                repo_full=repo_full or base_branch,
                task_description=prompt,
            )
            config = ClaudeSpawnConfig(
                prompt=prompt,
                cwd=worktree_path,
                system_prompt_append=system_prompt,
            )
            args = build_claude_args(config)

        # 3. Create metadata.
        meta = SessionMetadata(
            session_id=session_id,
            tool=tool,
            name=name or session_id,
            status=SessionStatus.INITIALIZING,
            worktree_path=worktree_path,
            branch=wt_info["branch"],
            base_commit=wt_info["base_commit"],
            base_branch=wt_info["base_branch"],
        )
        self.sessions[session_id] = meta

        # 4. Create wrapped callbacks that update metadata.
        _output_cb, _status_cb = self._make_callbacks(
            meta,
            output_callback,
            status_callback,
        )

        # 5. Spawn process.
        self._pm.spawn(
            session_id=session_id,
            args=args,
            cwd=worktree_path,
            env=env,
            tool=tool,
            output_callback=_output_cb,
            status_callback=_status_cb,
        )

        logger.info(
            "orchestrator.session_created",
            session_id=session_id,
            tool=tool,
            branch=wt_info["branch"],
        )

        return session_id

    def _make_callbacks(
        self,
        meta: SessionMetadata,
        output_callback: Callable[[OutputEvent], None] | None = None,
        status_callback: Callable[[str, SessionStatus], None] | None = None,
    ) -> tuple[
        Callable[[OutputEvent], None],
        Callable[[str, SessionStatus], None],
    ]:
        """Build wrapped output/status callbacks that update *meta* in-place."""

        def _output_cb(event: OutputEvent) -> None:
            if event.type == "json" and isinstance(event.data, dict):
                msg_type = event.data.get("type", "")
                # Claude init message carries session_id.
                if msg_type == "system" and event.data.get("subtype") == "init":
                    meta.agent_session_id = event.data.get("session_id")
                # Codex task_started carries session_id.
                elif msg_type == "task_started":
                    inner = event.data.get("msg", event.data)
                    meta.agent_session_id = inner.get("session_id")
                # Result message carries cost/duration.
                elif msg_type == "result":
                    meta.total_cost_usd = event.data.get("cost_usd")
                    meta.duration_ms = event.data.get("duration_ms")
            if output_callback:
                output_callback(event)

        def _status_cb(sid: str, status: SessionStatus) -> None:
            meta.status = status
            terminal = (
                SessionStatus.COMPLETED,
                SessionStatus.ERROR,
                SessionStatus.STOPPED,
            )
            if status in terminal:
                managed = self._pm.get(sid)
                if managed and managed.process.returncode is not None:
                    meta.exit_code = managed.process.returncode
            if status_callback:
                status_callback(sid, status)

        return _output_cb, _status_cb

    async def resume_session(
        self,
        session_id: str,
        prompt: str,
        output_callback: Callable[[OutputEvent], None] | None = None,
        status_callback: Callable[[str, SessionStatus], None] | None = None,
    ) -> str:
        """Resume a stopped/completed session with a new prompt.

        Claude: requires agent_session_id, passes via --resume UUID
        Codex: tries stored agent_session_id, fallback to filesystem scan,
               starts fresh if neither found
        """
        meta = self.sessions.get(session_id)
        if not meta:
            raise ValueError(f"Session {session_id} not found")

        if meta.tool == "claude":
            if not meta.agent_session_id:
                raise ValueError("Cannot resume Claude session without agent_session_id")
            config = ClaudeSpawnConfig(
                prompt=prompt,
                cwd=meta.worktree_path,
                resume_session_id=meta.agent_session_id,
            )
            args = build_claude_args(config)
            env = None

        elif meta.tool == "codex":
            from neura.agents.cli.codex_cli import find_codex_session_id

            resume_id = meta.agent_session_id or find_codex_session_id(meta.worktree_path)
            config = CodexSpawnConfig(
                prompt=prompt,
                cwd=meta.worktree_path,
                resume_session_id=resume_id,
            )
            args = build_codex_args(config)
            env = build_codex_env(config)
        else:
            raise ValueError(f"Unknown tool: {meta.tool}")

        # Build wrapped callbacks that update metadata, same as create_session.
        _output_cb, _status_cb = self._make_callbacks(
            meta,
            output_callback,
            status_callback,
        )

        # Re-spawn process in existing worktree
        self._pm.spawn(
            session_id=session_id,
            args=args,
            cwd=meta.worktree_path,
            env=env,
            tool=meta.tool,
            output_callback=_output_cb,
            status_callback=_status_cb,
        )

        meta.status = SessionStatus.INITIALIZING

        # Increment resume count in DB
        if self._repo:
            await self._repo.increment_resume_count(session_id)

        logger.info("orchestrator.session_resumed", session_id=session_id)
        return session_id

    async def stop_session(self, session_id: str) -> None:
        """Kill the process but preserve the worktree for debugging."""
        meta = self.sessions.get(session_id)
        if not meta:
            logger.warning(
                "orchestrator.stop_not_found",
                session_id=session_id,
            )
            return
        self._pm.kill(session_id)
        meta.status = SessionStatus.STOPPED
        logger.info(
            "orchestrator.session_stopped",
            session_id=session_id,
        )

    async def destroy_session(self, session_id: str) -> None:
        """Kill the process and remove the worktree."""
        meta = self.sessions.get(session_id)
        if not meta:
            logger.warning(
                "orchestrator.destroy_not_found",
                session_id=session_id,
            )
            return
        self._pm.kill(session_id)
        await self._wt.remove_worktree(Path(meta.worktree_path))
        del self.sessions[session_id]
        logger.info(
            "orchestrator.session_destroyed",
            session_id=session_id,
        )
