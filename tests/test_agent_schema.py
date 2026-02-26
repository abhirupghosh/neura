"""Tests for AgentDefinition, ToolDefinition, and YAML loading."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from runners.agents.schema import AgentDefinition, ToolDefinition, load_agent_definition


class TestAgentDefinition:
    def test_minimal_agent(self) -> None:
        """Agent can be created with only required fields."""
        agent = AgentDefinition(name="test-agent", backend="claude-cli")
        assert agent.name == "test-agent"
        assert agent.backend == "claude-cli"
        assert agent.model is None
        assert agent.description == ""
        assert agent.system_prompt == ""
        assert agent.tools == []
        assert agent.allowed_commands == []
        assert agent.timeout_seconds == 300
        assert agent.max_retries == 3

    def test_full_agent(self) -> None:
        """Agent can be created with all fields populated."""
        agent = AgentDefinition(
            name="reviewer",
            description="Code review agent",
            backend="claude-cli",
            model="claude-sonnet-4-6",
            system_prompt="You are a code reviewer.",
            tools=["read_file", "git_diff"],
            allowed_commands=["git", "cat"],
            timeout_seconds=600,
            max_retries=5,
        )
        assert agent.name == "reviewer"
        assert agent.description == "Code review agent"
        assert agent.backend == "claude-cli"
        assert agent.model == "claude-sonnet-4-6"
        assert agent.system_prompt == "You are a code reviewer."
        assert agent.tools == ["read_file", "git_diff"]
        assert agent.allowed_commands == ["git", "cat"]
        assert agent.timeout_seconds == 600
        assert agent.max_retries == 5

    def test_missing_required_fields_raises(self) -> None:
        """Agent requires name and backend."""
        with pytest.raises(ValidationError):
            AgentDefinition(name="test")  # type: ignore[call-arg]

    def test_serialization_round_trip(self) -> None:
        """Agent can be serialized and deserialized."""
        agent = AgentDefinition(
            name="test",
            backend="openai",
            model="gpt-4",
            tools=["search"],
        )
        data = agent.model_dump()
        restored = AgentDefinition.model_validate(data)
        assert restored == agent


class TestToolDefinition:
    def test_minimal_tool(self) -> None:
        """Tool can be created with only name."""
        tool = ToolDefinition(name="read_file")
        assert tool.name == "read_file"
        assert tool.description == ""
        assert tool.command_template is None
        assert tool.function_ref is None

    def test_command_tool(self) -> None:
        """Tool with a command template."""
        tool = ToolDefinition(
            name="git_diff",
            description="Run git diff",
            command_template="git diff {path}",
        )
        assert tool.command_template == "git diff {path}"
        assert tool.function_ref is None

    def test_function_tool(self) -> None:
        """Tool with a function reference."""
        tool = ToolDefinition(
            name="analyze",
            description="Analyze code",
            function_ref="runners.tools.analyze:run",
        )
        assert tool.function_ref == "runners.tools.analyze:run"
        assert tool.command_template is None


class TestLoadAgentDefinition:
    def test_load_from_yaml(self, tmp_path: Path) -> None:
        """Load agent definition from a YAML file."""
        yaml_content = {
            "name": "pr-reviewer",
            "description": "Reviews pull requests",
            "backend": "claude-cli",
            "model": "claude-sonnet-4-6",
            "system_prompt": "You review PRs.",
            "tools": ["read_file", "git_diff"],
            "allowed_commands": ["git"],
            "timeout_seconds": 600,
            "max_retries": 2,
        }
        yaml_file = tmp_path / "pr-reviewer.yaml"
        yaml_file.write_text(yaml.dump(yaml_content))

        agent = load_agent_definition(yaml_file)
        assert agent.name == "pr-reviewer"
        assert agent.description == "Reviews pull requests"
        assert agent.backend == "claude-cli"
        assert agent.model == "claude-sonnet-4-6"
        assert agent.tools == ["read_file", "git_diff"]
        assert agent.timeout_seconds == 600

    def test_load_minimal_yaml(self, tmp_path: Path) -> None:
        """Load a minimal agent definition from YAML."""
        yaml_file = tmp_path / "basic.yaml"
        yaml_file.write_text(yaml.dump({"name": "basic", "backend": "openai"}))

        agent = load_agent_definition(yaml_file)
        assert agent.name == "basic"
        assert agent.backend == "openai"
        assert agent.tools == []

    def test_load_nonexistent_file_raises(self, tmp_path: Path) -> None:
        """Loading from a nonexistent file raises FileNotFoundError."""
        with pytest.raises(FileNotFoundError):
            load_agent_definition(tmp_path / "nonexistent.yaml")

    def test_load_invalid_yaml_raises(self, tmp_path: Path) -> None:
        """Loading invalid YAML raises an error."""
        yaml_file = tmp_path / "bad.yaml"
        yaml_file.write_text(": : : not valid yaml [[[")
        with pytest.raises((yaml.YAMLError, ValidationError)):
            load_agent_definition(yaml_file)

    def test_load_yaml_missing_required_raises(self, tmp_path: Path) -> None:
        """Loading YAML without required fields raises ValidationError."""
        yaml_file = tmp_path / "incomplete.yaml"
        yaml_file.write_text(yaml.dump({"name": "only-name"}))
        with pytest.raises(ValidationError):
            load_agent_definition(yaml_file)

    def test_load_accepts_string_path(self, tmp_path: Path) -> None:
        """load_agent_definition accepts a string path."""
        yaml_file = tmp_path / "agent.yaml"
        yaml_file.write_text(yaml.dump({"name": "test", "backend": "cli"}))
        agent = load_agent_definition(str(yaml_file))
        assert agent.name == "test"
