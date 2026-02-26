"""Agent registry — singleton registry of available agents."""

from __future__ import annotations

from pathlib import Path

from runners.agents.schema import AgentDefinition, load_agent_definition


class AgentRegistry:
    """Singleton registry of available agent definitions."""

    _instance: AgentRegistry | None = None

    def __new__(cls) -> AgentRegistry:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._agents: dict[str, AgentDefinition] = {}
        return cls._instance

    def register(self, agent_def: AgentDefinition) -> None:
        """Register an agent definition.

        Args:
            agent_def: The agent definition to register.

        Raises:
            ValueError: If an agent with the same name is already registered.
        """
        if agent_def.name in self._agents:
            raise ValueError(f"Agent '{agent_def.name}' is already registered")
        self._agents[agent_def.name] = agent_def

    def get(self, name: str) -> AgentDefinition:
        """Get an agent definition by name.

        Args:
            name: The agent name.

        Returns:
            The agent definition.

        Raises:
            KeyError: If no agent with that name is registered.
        """
        if name not in self._agents:
            raise KeyError(f"Agent '{name}' not found in registry")
        return self._agents[name]

    def list_agents(self) -> list[AgentDefinition]:
        """Return all registered agent definitions."""
        return list(self._agents.values())

    def load_from_directory(self, path: str | Path) -> None:
        """Load all .yaml/.yml agent definitions from a directory.

        Args:
            path: Directory containing YAML agent definition files.

        Raises:
            FileNotFoundError: If the directory does not exist.
        """
        path = Path(path)
        if not path.is_dir():
            raise FileNotFoundError(f"Directory not found: {path}")
        for yaml_file in sorted(path.glob("*.yaml")):
            agent_def = load_agent_definition(yaml_file)
            self.register(agent_def)
        for yml_file in sorted(path.glob("*.yml")):
            agent_def = load_agent_definition(yml_file)
            self.register(agent_def)

    def clear(self) -> None:
        """Remove all registered agents. Useful for testing."""
        self._agents.clear()

    @classmethod
    def reset(cls) -> None:
        """Reset the singleton instance. Useful for testing."""
        cls._instance = None
