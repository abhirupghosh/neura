"""Tests for AgentRegistry."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from runners.agents.registry import AgentRegistry
from runners.agents.schema import AgentDefinition


@pytest.fixture(autouse=True)
def _reset_registry():
    """Reset the singleton registry before and after each test."""
    AgentRegistry.reset()
    yield
    AgentRegistry.reset()


@pytest.fixture
def registry() -> AgentRegistry:
    return AgentRegistry()


@pytest.fixture
def sample_agent() -> AgentDefinition:
    return AgentDefinition(
        name="test-agent",
        description="A test agent",
        backend="claude-cli",
        model="claude-sonnet-4-6",
        tools=["read_file"],
    )


class TestAgentRegistry:
    def test_singleton(self) -> None:
        """AgentRegistry is a singleton."""
        r1 = AgentRegistry()
        r2 = AgentRegistry()
        assert r1 is r2

    def test_register_and_get(self, registry: AgentRegistry, sample_agent: AgentDefinition) -> None:
        """Can register and retrieve an agent."""
        registry.register(sample_agent)
        result = registry.get("test-agent")
        assert result == sample_agent

    def test_get_nonexistent_raises(self, registry: AgentRegistry) -> None:
        """Getting an unregistered agent raises KeyError."""
        with pytest.raises(KeyError, match="not found"):
            registry.get("nonexistent")

    def test_register_duplicate_raises(
        self, registry: AgentRegistry, sample_agent: AgentDefinition
    ) -> None:
        """Registering a duplicate agent name raises ValueError."""
        registry.register(sample_agent)
        with pytest.raises(ValueError, match="already registered"):
            registry.register(sample_agent)

    def test_list_agents_empty(self, registry: AgentRegistry) -> None:
        """list_agents returns empty list when no agents registered."""
        assert registry.list_agents() == []

    def test_list_agents(self, registry: AgentRegistry) -> None:
        """list_agents returns all registered agents."""
        a1 = AgentDefinition(name="agent-1", backend="cli")
        a2 = AgentDefinition(name="agent-2", backend="openai")
        registry.register(a1)
        registry.register(a2)
        agents = registry.list_agents()
        assert len(agents) == 2
        names = {a.name for a in agents}
        assert names == {"agent-1", "agent-2"}

    def test_clear(self, registry: AgentRegistry, sample_agent: AgentDefinition) -> None:
        """clear removes all registered agents."""
        registry.register(sample_agent)
        assert len(registry.list_agents()) == 1
        registry.clear()
        assert len(registry.list_agents()) == 0

    def test_load_from_directory(self, registry: AgentRegistry, tmp_path: Path) -> None:
        """load_from_directory loads all YAML files from a directory."""
        (tmp_path / "agent1.yaml").write_text(
            yaml.dump({"name": "agent-1", "backend": "cli"})
        )
        (tmp_path / "agent2.yml").write_text(
            yaml.dump({"name": "agent-2", "backend": "openai"})
        )
        # Non-YAML files should be ignored
        (tmp_path / "readme.txt").write_text("not an agent")

        registry.load_from_directory(tmp_path)
        agents = registry.list_agents()
        assert len(agents) == 2
        names = {a.name for a in agents}
        assert names == {"agent-1", "agent-2"}

    def test_load_from_nonexistent_directory_raises(self, registry: AgentRegistry) -> None:
        """load_from_directory raises FileNotFoundError for missing directory."""
        with pytest.raises(FileNotFoundError):
            registry.load_from_directory("/nonexistent/path")

    def test_load_from_empty_directory(self, registry: AgentRegistry, tmp_path: Path) -> None:
        """load_from_directory handles empty directories."""
        registry.load_from_directory(tmp_path)
        assert registry.list_agents() == []

    def test_singleton_persists_across_instances(self, sample_agent: AgentDefinition) -> None:
        """Data persists across different references to the singleton."""
        r1 = AgentRegistry()
        r1.register(sample_agent)
        r2 = AgentRegistry()
        assert r2.get("test-agent") == sample_agent
