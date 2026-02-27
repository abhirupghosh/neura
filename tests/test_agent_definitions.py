"""Tests for agent YAML definitions."""

from __future__ import annotations

from pathlib import Path

import pytest

from neura.agents.schema import AgentDefinition, load_agent_definition

AGENTS_DIR = Path(__file__).resolve().parent.parent / "agents"

AGENT_FILES = [
    "orchestrator.yaml",
    "researcher.yaml",
    "reviewer.yaml",
    "editor.yaml",
    "responder.yaml",
    "neura.yaml",
]

VALID_BACKENDS = {"claude-cli", "claude-agent-sdk"}

EXPECTED_TOOLS: dict[str, list[str]] = {
    "orchestrator": ["task_board", "agent_mailbox", "flow_control"],
    "researcher": ["file_reader", "grep_search", "git_log"],
    "reviewer": ["diff_viewer", "file_reader", "comment_poster"],
    "editor": ["file_editor", "git_commit", "test_runner"],
    "responder": ["github_comment", "format_response"],
    "neura": [],
}


@pytest.fixture(params=AGENT_FILES, ids=[f.removesuffix(".yaml") for f in AGENT_FILES])
def agent_def(request: pytest.FixtureRequest) -> AgentDefinition:
    """Load each agent definition as a parametrized fixture."""
    return load_agent_definition(AGENTS_DIR / request.param)


class TestAgentYAMLFiles:
    """All 5 YAML files load and conform to the schema."""

    def test_all_yaml_files_exist(self) -> None:
        for name in AGENT_FILES:
            assert (AGENTS_DIR / name).is_file(), f"Missing {name}"

    def test_loads_successfully(self, agent_def: AgentDefinition) -> None:
        assert isinstance(agent_def, AgentDefinition)

    def test_required_fields_present(self, agent_def: AgentDefinition) -> None:
        assert agent_def.name
        assert agent_def.description
        assert agent_def.backend
        assert agent_def.system_prompt
        assert isinstance(agent_def.tools, list)

    def test_backend_is_valid(self, agent_def: AgentDefinition) -> None:
        assert agent_def.backend in VALID_BACKENDS

    def test_tools_match_expected(self, agent_def: AgentDefinition) -> None:
        expected = EXPECTED_TOOLS[agent_def.name]
        assert agent_def.tools == expected
