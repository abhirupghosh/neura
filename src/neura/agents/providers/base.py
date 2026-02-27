"""Abstract base for coding agent providers."""

from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class SessionStatus(enum.StrEnum):
    """Status of a coding agent session."""

    PENDING = "pending"
    RUNNING = "running"
    WAITING = "waiting"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass
class CodingTask:
    """Description of a coding task to be performed by an agent."""

    task_id: str
    title: str
    description: str = ""
    repo_owner: str = ""
    repo_name: str = ""
    branch_name: str = ""
    issue_id: str | None = None
    labels: list[str] = field(default_factory=list)
    provider_hint: str | None = None  # Override provider selection


@dataclass
class SessionHandle:
    """Handle to an active coding agent session."""

    session_id: str
    provider: str
    status: SessionStatus = SessionStatus.PENDING
    worktree_path: str = ""
    branch_name: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


class CodingAgentProvider(ABC):
    """Abstract base class for coding agent providers."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Provider name identifier."""

    @abstractmethod
    async def start_session(
        self,
        task: CodingTask,
        working_dir: str,
        system_prompt: str = "",
        tools: list[dict[str, Any]] | None = None,
    ) -> SessionHandle:
        """Start a new coding session for the given task."""

    @abstractmethod
    async def send_followup(
        self,
        session: SessionHandle,
        message: str,
    ) -> SessionHandle:
        """Send a follow-up message to an existing session."""

    @abstractmethod
    async def get_status(self, session: SessionHandle) -> SessionStatus:
        """Get the current status of a session."""

    @abstractmethod
    async def stop(self, session: SessionHandle) -> None:
        """Stop a running session."""
