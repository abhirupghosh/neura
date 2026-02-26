"""Abstract base class for flow definitions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class NormalizedEvent:
    """Minimal normalized event that all source adapters produce.

    This is a placeholder that the webhook-server adapter can later extend
    or replace.  It captures the essentials needed for flow matching.
    """

    source: str  # e.g. "github", "linear", "slack"
    event_type: str  # e.g. "pull_request", "issue_comment"
    action: str  # e.g. "opened", "created", "closed"
    repo_owner: str = ""
    repo_name: str = ""
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class FlowResult:
    """Result returned after a flow execution."""

    success: bool
    output: str
    duration_seconds: float
    error: str | None = None


class FlowDefinition(ABC):
    """Abstract base class for all flow handlers."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable name of this flow."""

    @property
    @abstractmethod
    def description(self) -> str:
        """Short description of what this flow does."""

    @abstractmethod
    def matches(self, event: NormalizedEvent) -> bool:
        """Return True if this flow should handle the given event."""

    @abstractmethod
    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        """Execute the flow for the given event.

        Args:
            event: The normalized event that triggered this flow.
            context: Additional context (settings, services, etc.).

        Returns:
            FlowResult with outcome details.
        """
