"""Tests for the PromptAssembler (NEURA-295)."""

from __future__ import annotations

import pytest

from neura.agents.prompt_assembler import PromptAssembler
from neura.agents.schema import ToolCategory, ToolDefinition, ToolTier


def _tool(
    name: str,
    tier: ToolTier = ToolTier.ALWAYS_LOADED,
) -> ToolDefinition:
    return ToolDefinition(
        name=name,
        description=f"Tool {name}",
        tier=tier,
        category=ToolCategory.CUSTOM,
        token_estimate=100,
        parameters_schema={"type": "object", "properties": {"arg": {"type": "string"}}},
    )


@pytest.fixture
def assembler() -> PromptAssembler:
    return PromptAssembler(system_prompt="You are a helpful assistant.")


class TestPromptAssembler:
    def test_minimal_assembly(self, assembler: PromptAssembler) -> None:
        prompt = assembler.assemble(task="Do something")
        assert "You are a helpful assistant." in prompt
        assert "Do something" in prompt

    def test_all_layers(self, assembler: PromptAssembler) -> None:
        loaded = [_tool("read_file")]
        deferred = [_tool("git_diff", ToolTier.DEFERRED)]
        prompt = assembler.assemble(
            task="Fix the bug",
            session_tools=loaded,
            deferred_tools=deferred,
            skill="Python debugging skill content here",
            memories=["Use black formatter", "Prefer async patterns"],
            repo_context="This is a FastAPI project.",
            user_context="User prefers concise output.",
        )
        assert "You are a helpful assistant." in prompt
        assert "FastAPI project" in prompt
        assert "black formatter" in prompt
        assert "async patterns" in prompt
        assert "concise output" in prompt
        assert "Python debugging" in prompt
        assert "Fix the bug" in prompt
        assert "git_diff" in prompt
        assert "Available Tools (not yet loaded)" in prompt
        assert "read_file" in prompt
        assert "Loaded Tools" in prompt

    def test_empty_system_prompt(self) -> None:
        assembler = PromptAssembler(system_prompt="")
        prompt = assembler.assemble(task="Hello")
        assert "Hello" in prompt

    def test_no_tools(self, assembler: PromptAssembler) -> None:
        prompt = assembler.assemble(task="Simple task")
        assert "Loaded Tools" not in prompt
        assert "Available Tools" not in prompt

    def test_repo_section_with_only_context(self, assembler: PromptAssembler) -> None:
        prompt = assembler.assemble(task="Task", repo_context="Repo info")
        assert "Repository Context" in prompt

    def test_repo_section_with_only_memories(self, assembler: PromptAssembler) -> None:
        prompt = assembler.assemble(task="Task", memories=["Memory 1"])
        assert "Memories" in prompt
        assert "Memory 1" in prompt

    def test_skill_section(self, assembler: PromptAssembler) -> None:
        prompt = assembler.assemble(task="Task", skill="Skill content")
        assert "Active Skill" in prompt
        assert "Skill content" in prompt

    def test_deferred_tools_show_load_instruction(self, assembler: PromptAssembler) -> None:
        deferred = [_tool("search_code", ToolTier.DEFERRED)]
        prompt = assembler.assemble(task="Task", deferred_tools=deferred)
        assert "load_tool" in prompt
        assert "search_code" in prompt

    def test_loaded_tools_include_schema(self, assembler: PromptAssembler) -> None:
        loaded = [_tool("read_file")]
        prompt = assembler.assemble(task="Task", session_tools=loaded)
        assert "parameters" in prompt.lower() or "Parameters" in prompt
        assert '"arg"' in prompt

    def test_build_methods_overridable(self) -> None:
        """Subclass can override individual build methods."""

        class CustomAssembler(PromptAssembler):
            def build_system_section(self) -> str:
                return "CUSTOM SYSTEM PROMPT"

        asm = CustomAssembler()
        prompt = asm.assemble(task="Go")
        assert "CUSTOM SYSTEM PROMPT" in prompt
