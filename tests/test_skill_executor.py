"""Tests for SkillExecutor and SkillResult."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from neura.skills.executor import SkillExecutor, SkillResult
from neura.skills.loader import SkillDefinition

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_skill(
    name: str = "test-skill",
    prompt: str = "Do something",
    tools: list[str] | None = None,
    references: dict[str, str] | None = None,
) -> SkillDefinition:
    return SkillDefinition(
        name=name,
        description="Test",
        prompt=prompt,
        tools=tools if tools is not None else ["read_file"],
        references=references if references is not None else {},
    )


@pytest.fixture
def executor() -> SkillExecutor:
    return SkillExecutor()


# ---------------------------------------------------------------------------
# SkillResult
# ---------------------------------------------------------------------------


class TestSkillResult:
    def test_success_result(self) -> None:
        """Can create a successful result."""
        result = SkillResult(skill_name="test", success=True, output="done")
        assert result.success is True
        assert result.error is None

    def test_failure_result(self) -> None:
        """Can create a failed result."""
        result = SkillResult(skill_name="test", success=False, error="boom")
        assert result.success is False
        assert result.error == "boom"

    def test_default_fields(self) -> None:
        """Default fields are sensible."""
        result = SkillResult(skill_name="test", success=True)
        assert result.output == ""
        assert result.tools_used == []
        assert result.error is None


# ---------------------------------------------------------------------------
# inject_skill
# ---------------------------------------------------------------------------


class TestInjectSkill:
    def test_injects_prompt_as_section(self, executor: SkillExecutor) -> None:
        """Injects skill prompt via add_section."""
        assembler = MagicMock()
        skill = _make_skill(prompt="Do the work")
        executor.inject_skill(assembler, skill)
        assembler.add_section.assert_called_once_with("skill:test-skill", "Do the work")

    def test_injects_tools(self, executor: SkillExecutor) -> None:
        """Injects skill tools via add_tools."""
        assembler = MagicMock()
        skill = _make_skill(tools=["read_file", "write_file"])
        executor.inject_skill(assembler, skill)
        assembler.add_tools.assert_called_once_with(["read_file", "write_file"])

    def test_no_tools_no_add_tools(self, executor: SkillExecutor) -> None:
        """Does not call add_tools when skill has no tools."""
        assembler = MagicMock()
        skill = _make_skill(tools=[])
        executor.inject_skill(assembler, skill)
        assembler.add_tools.assert_not_called()

    def test_assembler_without_methods(self, executor: SkillExecutor) -> None:
        """Handles assembler without expected methods gracefully."""

        class BareAssembler:
            pass

        assembler = BareAssembler()
        skill = _make_skill()
        # Should not raise
        executor.inject_skill(assembler, skill)


# ---------------------------------------------------------------------------
# handle_references
# ---------------------------------------------------------------------------


class TestHandleReferences:
    def test_copies_file_reference(self, executor: SkillExecutor, tmp_path: Path) -> None:
        """Copies a file reference to the working directory."""
        skill_dir = tmp_path / "skill"
        skill_dir.mkdir()
        ref_file = skill_dir / "template.py"
        ref_file.write_text("# template")

        working_dir = tmp_path / "work"
        working_dir.mkdir()

        skill = _make_skill(references={"template": "template.py"})
        copied = executor.handle_references(skill, working_dir, skill_dir=skill_dir)
        assert len(copied) == 1
        assert (working_dir / "template.py").exists()
        assert (working_dir / "template.py").read_text() == "# template"

    def test_copies_directory_reference(self, executor: SkillExecutor, tmp_path: Path) -> None:
        """Copies a directory reference to the working directory."""
        skill_dir = tmp_path / "skill"
        skill_dir.mkdir()
        ref_dir = skill_dir / "templates"
        ref_dir.mkdir()
        (ref_dir / "a.py").write_text("# a")

        working_dir = tmp_path / "work"
        working_dir.mkdir()

        skill = _make_skill(references={"templates": "templates"})
        copied = executor.handle_references(skill, working_dir, skill_dir=skill_dir)
        assert len(copied) == 1
        assert (working_dir / "templates" / "a.py").exists()

    def test_missing_reference_skipped(self, executor: SkillExecutor, tmp_path: Path) -> None:
        """Missing reference files are skipped with a warning."""
        skill_dir = tmp_path / "skill"
        skill_dir.mkdir()
        working_dir = tmp_path / "work"
        working_dir.mkdir()

        skill = _make_skill(references={"missing": "nonexistent.py"})
        copied = executor.handle_references(skill, working_dir, skill_dir=skill_dir)
        assert copied == []

    def test_no_references(self, executor: SkillExecutor, tmp_path: Path) -> None:
        """No references returns empty list."""
        skill = _make_skill(references={})
        copied = executor.handle_references(skill, tmp_path)
        assert copied == []


# ---------------------------------------------------------------------------
# execute_skill
# ---------------------------------------------------------------------------


class TestExecuteSkill:
    @pytest.mark.asyncio
    async def test_execute_success(self, executor: SkillExecutor, tmp_path: Path) -> None:
        """Executes a skill successfully."""
        run_fn = AsyncMock(return_value="Task completed")
        context = {
            "working_dir": tmp_path,
            "run_fn": run_fn,
        }
        skill = _make_skill(prompt="Do work", tools=["read_file"])
        result = await executor.execute_skill(skill, context)
        assert result.success is True
        assert result.output == "Task completed"
        assert result.tools_used == ["read_file"]
        run_fn.assert_called_once_with("Do work", tmp_path)

    @pytest.mark.asyncio
    async def test_execute_with_assembler(self, executor: SkillExecutor, tmp_path: Path) -> None:
        """Injects skill into assembler during execution."""
        assembler = MagicMock()
        run_fn = AsyncMock(return_value="done")
        context = {
            "working_dir": tmp_path,
            "assembler": assembler,
            "run_fn": run_fn,
        }
        skill = _make_skill()
        await executor.execute_skill(skill, context)
        assembler.add_section.assert_called_once()

    @pytest.mark.asyncio
    async def test_execute_handles_failure(
        self, executor: SkillExecutor, tmp_path: Path
    ) -> None:
        """Returns failure result when run_fn raises."""
        run_fn = AsyncMock(side_effect=RuntimeError("Agent crashed"))
        context = {
            "working_dir": tmp_path,
            "run_fn": run_fn,
        }
        skill = _make_skill()
        result = await executor.execute_skill(skill, context)
        assert result.success is False
        assert "Agent crashed" in result.error

    @pytest.mark.asyncio
    async def test_execute_without_run_fn(
        self, executor: SkillExecutor, tmp_path: Path
    ) -> None:
        """Succeeds even without a run_fn (dry run)."""
        context = {"working_dir": tmp_path}
        skill = _make_skill()
        result = await executor.execute_skill(skill, context)
        assert result.success is True
        assert result.output == ""

    @pytest.mark.asyncio
    async def test_execute_with_references(
        self, executor: SkillExecutor, tmp_path: Path
    ) -> None:
        """Copies references during execution."""
        skill_dir = tmp_path / "skill"
        skill_dir.mkdir()
        (skill_dir / "config.yaml").write_text("key: value")

        working_dir = tmp_path / "work"
        working_dir.mkdir()

        context = {
            "working_dir": working_dir,
            "skill_dir": skill_dir,
        }
        skill = _make_skill(references={"config": "config.yaml"})
        result = await executor.execute_skill(skill, context)
        assert result.success is True
        assert (working_dir / "config.yaml").exists()
