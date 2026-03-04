"""Agent session manager — creates, resumes, and tracks sessions."""

from __future__ import annotations

from typing import Any

import structlog

from neura.agents.providers.base import (
    CodingAgentProvider,
    CodingTask,
    SessionHandle,
    SessionStatus,
)
from neura.redis_keys import session_key

logger = structlog.get_logger(__name__)


class SessionManager:
    """Manages coding agent sessions with persistence."""

    def __init__(self, session_repo: Any | None = None, redis: Any | None = None) -> None:
        self._session_repo = session_repo
        self._redis = redis
        self._active: dict[str, SessionHandle] = {}

    async def create_session(
        self,
        provider: CodingAgentProvider,
        task: CodingTask,
        working_dir: str,
        system_prompt: str = "",
    ) -> SessionHandle:
        """Create and start a new coding session."""
        handle = await provider.start_session(task, working_dir, system_prompt)
        self._active[handle.session_id] = handle

        # Persist to DB
        if self._session_repo:
            await self._session_repo.create(
                handle.session_id,
                agent_name=task.title,
                provider=provider.name,
                status=handle.status.value,
                repo_owner=task.repo_owner,
                repo_name=task.repo_name,
                branch_name=handle.branch_name,
                worktree_path=handle.worktree_path,
                task_id=task.task_id,
            )

        # Cache in Redis
        if self._redis:
            await self._redis.set(
                session_key(handle.session_id),
                handle.status.value,
                ex=3600,
            )

        logger.info(
            "session.created",
            session_id=handle.session_id,
            provider=provider.name,
            task=task.title,
        )
        return handle

    async def resume_session(
        self,
        provider: CodingAgentProvider,
        session: SessionHandle,
        message: str,
    ) -> SessionHandle:
        """Send a follow-up to an existing session."""
        handle = await provider.send_followup(session, message)
        self._active[handle.session_id] = handle

        if self._session_repo:
            await self._session_repo.update_status(handle.session_id, handle.status.value)

        logger.info("session.resumed", session_id=handle.session_id)
        return handle

    async def find_session_for_pr(
        self,
        repo_owner: str,
        repo_name: str,
        pr_number: int,
    ) -> SessionHandle | None:
        """Find an active session for a PR."""
        # Check in-memory
        for handle in self._active.values():
            if handle.metadata.get("pr_number") == pr_number:
                return handle

        # Check DB
        if self._session_repo:
            rows = await self._session_repo.list_by_pr(repo_owner, repo_name, pr_number)
            if rows:
                row = rows[0]
                return SessionHandle(
                    session_id=row["id"],
                    provider=row.get("provider", ""),
                    status=SessionStatus(row.get("status", "completed")),
                    worktree_path=row.get("worktree_path", ""),
                    branch_name=row.get("branch_name", ""),
                )
        return None

    def get_active_sessions(self) -> list[SessionHandle]:
        """Return all active sessions."""
        return list(self._active.values())
