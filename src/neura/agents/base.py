"""Abstract base class for agent backends."""

from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


class AgentStatus(enum.Enum):
    """Status of an agent backend."""

    IDLE = "idle"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass
class AgentResult:
    """Result returned by an agent backend after execution."""

    output: str
    exit_code: int
    duration_seconds: float
    backend: str
    error: str | None = field(default=None)

    @property
    def success(self) -> bool:
        """Whether the agent completed successfully."""
        return self.exit_code == 0 and self.error is None


class AgentBackend(ABC):
    """Abstract base class for agent backends."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Return the name of this backend."""

    @abstractmethod
    async def run(self, prompt: str, working_dir: Path, **kwargs: object) -> AgentResult:
        """Run the agent with the given prompt.

        Args:
            prompt: The prompt/instruction to send to the agent.
            working_dir: The working directory for the agent process.
            **kwargs: Additional backend-specific options.

        Returns:
            AgentResult with the output and metadata.
        """

    @abstractmethod
    async def stop(self) -> None:
        """Stop any running agent process."""
