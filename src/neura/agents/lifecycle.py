"""Agent lifecycle manager — spawns, monitors, and stops agent instances."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import structlog

from neura.agents.base import AgentBackend, AgentResult, AgentStatus
from neura.agents.claude_agent_sdk_backend import ClaudeAgentSDKBackend
from neura.agents.claude_cli import ClaudeCLIAgent
from neura.agents.registry import AgentRegistry
from neura.agents.schema import AgentDefinition

if TYPE_CHECKING:
    from neura.slack.renderer import SlackMessageRenderer

logger = structlog.get_logger(__name__)

# Maps backend name strings to their implementing classes.
BACKEND_CLASSES: dict[str, type[AgentBackend]] = {
    "claude-cli": ClaudeCLIAgent,
    "claude-agent-sdk": ClaudeAgentSDKBackend,
}


class SessionHandle(NamedTuple):
    """Handle returned when spawning a sub-agent."""

    session_id: str
    parent_session_id: str
    agent_name: str
    working_dir: Path


class RunningAgent(NamedTuple):
    """Snapshot of a running agent for list_running()."""

    agent_id: str
    agent_name: str
    status: AgentStatus


class _AgentEntry:
    """Internal bookkeeping for a managed agent instance."""

    __slots__ = ("agent_id", "agent_name", "backend", "definition", "parent_session_id")

    def __init__(
        self,
        agent_id: str,
        agent_name: str,
        backend: AgentBackend,
        definition: AgentDefinition,
        parent_session_id: str | None = None,
    ) -> None:
        self.agent_id = agent_id
        self.agent_name = agent_name
        self.backend = backend
        self.definition = definition
        self.parent_session_id = parent_session_id


def _create_backend(definition: AgentDefinition) -> AgentBackend:
    """Instantiate the correct AgentBackend subclass for *definition*."""
    cls = BACKEND_CLASSES.get(definition.backend)
    if cls is None:
        raise ValueError(f"Unknown backend '{definition.backend}' for agent '{definition.name}'")
    kwargs: dict[str, object] = {"timeout": definition.timeout_seconds}
    return cls(**kwargs)


class AgentLifecycleManager:
    """Manages the full lifecycle of agent instances.

    Spawn agents from definitions in the :class:`AgentRegistry`, track them,
    query their status, and stop them individually or all at once.
    """

    def __init__(self, registry: AgentRegistry | None = None) -> None:
        self._registry = registry or AgentRegistry()
        self._agents: dict[str, _AgentEntry] = {}

    async def spawn(
        self, agent_name: str, prompt: str, working_dir: Path, **extra: object
    ) -> tuple[str, AgentResult]:
        """Spawn an agent by name and run it to completion.

        Args:
            agent_name: Name of a registered agent definition.
            prompt: The prompt to send to the agent.
            working_dir: Working directory for the agent process.
            **extra: Additional kwargs forwarded to the backend (e.g. ``linear_token``).

        Returns:
            A tuple of (agent_id, AgentResult).

        Raises:
            KeyError: If *agent_name* is not found in the registry.
            ValueError: If the backend specified in the definition is unknown.
        """
        definition = self._registry.get(agent_name)
        backend = _create_backend(definition)
        agent_id = uuid.uuid4().hex[:12]

        entry = _AgentEntry(
            agent_id=agent_id,
            agent_name=agent_name,
            backend=backend,
            definition=definition,
        )
        self._agents[agent_id] = entry

        logger.info(
            "agent.spawn",
            agent_id=agent_id,
            agent_name=agent_name,
            backend=definition.backend,
        )

        kwargs: dict[str, object] = {**extra}
        if definition.model:
            kwargs["model"] = definition.model
        if definition.system_prompt:
            kwargs["system_prompt"] = definition.system_prompt

        result = await backend.run(prompt, working_dir, **kwargs)

        logger.info(
            "agent.finished",
            agent_id=agent_id,
            exit_code=result.exit_code,
            duration=result.duration_seconds,
        )
        return agent_id, result

    async def spawn_streaming(
        self,
        agent_name: str,
        prompt: str,
        working_dir: Path,
        renderer: SlackMessageRenderer,
        **extra: object,
    ) -> tuple[str, AgentResult]:
        """Spawn an agent with streaming output to a SlackMessageRenderer.

        Args:
            agent_name: Name of a registered agent definition.
            prompt: The prompt to send to the agent.
            working_dir: Working directory for the agent process.
            renderer: Slack renderer that receives streaming callbacks.
            **extra: Additional kwargs forwarded to the backend (e.g. ``linear_token``).

        Returns:
            A tuple of (agent_id, AgentResult).

        Raises:
            KeyError: If *agent_name* is not found in the registry.
            ValueError: If the backend doesn't support streaming.
        """
        definition = self._registry.get(agent_name)
        backend = _create_backend(definition)
        agent_id = uuid.uuid4().hex[:12]

        if not hasattr(backend, "run_streaming"):
            raise ValueError(f"Backend '{definition.backend}' does not support streaming")

        entry = _AgentEntry(
            agent_id=agent_id,
            agent_name=agent_name,
            backend=backend,
            definition=definition,
        )
        self._agents[agent_id] = entry

        logger.info(
            "agent.spawn_streaming",
            agent_id=agent_id,
            agent_name=agent_name,
            backend=definition.backend,
        )

        kwargs: dict[str, object] = {**extra}
        if definition.model:
            kwargs["model"] = definition.model
        if definition.system_prompt:
            kwargs["system_prompt"] = definition.system_prompt

        result = await backend.run_streaming(prompt, working_dir, renderer, **kwargs)

        logger.info(
            "agent.finished",
            agent_id=agent_id,
            exit_code=result.exit_code,
            duration=result.duration_seconds,
        )
        return agent_id, result

    async def stop(self, agent_id: str) -> None:
        """Stop a running agent by ID.

        Raises:
            KeyError: If no agent with *agent_id* is tracked.
        """
        entry = self._agents.get(agent_id)
        if entry is None:
            raise KeyError(f"Agent '{agent_id}' not found")

        logger.info("agent.stop", agent_id=agent_id, agent_name=entry.agent_name)
        await entry.backend.stop()

    async def stop_all(self) -> None:
        """Stop all tracked agents."""
        logger.info("agent.stop_all", count=len(self._agents))
        for entry in self._agents.values():
            await entry.backend.stop()

    def get_status(self, agent_id: str) -> AgentStatus:
        """Return the current status of an agent.

        Raises:
            KeyError: If no agent with *agent_id* is tracked.
        """
        entry = self._agents.get(agent_id)
        if entry is None:
            raise KeyError(f"Agent '{agent_id}' not found")
        return entry.backend.status

    def list_running(self) -> list[RunningAgent]:
        """Return a list of all tracked agents and their statuses."""
        return [
            RunningAgent(
                agent_id=entry.agent_id,
                agent_name=entry.agent_name,
                status=entry.backend.status,
            )
            for entry in self._agents.values()
        ]

    async def spawn_sub_agent(
        self,
        parent_session_id: str,
        task: str,
        provider_name: str | None = None,
    ) -> SessionHandle:
        """Spawn a sub-agent linked to a parent session.

        The sub-agent gets its own session ID but shares the parent's working
        directory (worktree).  The parent-child relationship is tracked via the
        ``parent_session_id`` field on the internal ``_AgentEntry``.

        Args:
            parent_session_id: Session ID of the parent agent.
            task: The prompt/task to delegate to the sub-agent.
            provider_name: Optional agent name override. When *None* the first
                           registered agent is used.

        Returns:
            A :class:`SessionHandle` with the new session metadata.

        Raises:
            KeyError: If *parent_session_id* is not tracked or *provider_name*
                      is not in the registry.
        """
        # Resolve the parent entry to share its working directory
        parent_entry = self._agents.get(parent_session_id)
        if parent_entry is None:
            raise KeyError(f"Parent session '{parent_session_id}' not found")

        # Determine which agent definition to use
        agent_name = provider_name or parent_entry.agent_name
        definition = self._registry.get(agent_name)

        backend = _create_backend(definition)
        child_session_id = uuid.uuid4().hex[:12]

        entry = _AgentEntry(
            agent_id=child_session_id,
            agent_name=agent_name,
            backend=backend,
            definition=definition,
            parent_session_id=parent_session_id,
        )
        self._agents[child_session_id] = entry

        logger.info(
            "agent.spawn_sub_agent",
            child_session_id=child_session_id,
            parent_session_id=parent_session_id,
            agent_name=agent_name,
        )

        # Sub-agent shares the parent's working directory
        # We retrieve it from the definition or fall back to a temp directory
        working_dir = Path("/tmp/neura-work/worktrees") / parent_session_id

        handle = SessionHandle(
            session_id=child_session_id,
            parent_session_id=parent_session_id,
            agent_name=agent_name,
            working_dir=working_dir,
        )
        return handle
