"""Skill executor -- injects skills into prompt assemblers and executes them."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog

from neura.skills.loader import SkillDefinition

logger = structlog.get_logger(__name__)


@dataclass
class SkillResult:
    """Result of a skill execution."""

    skill_name: str
    success: bool
    output: str = ""
    tools_used: list[str] = field(default_factory=list)
    error: str | None = None


class SkillExecutor:
    """Executes skills by injecting them into prompt assemblers and handling references.

    The executor manages the full lifecycle of a skill execution:
    1. Inject the skill's prompt content into a PromptAssembler
    2. Copy reference files to the agent's working directory
    3. Execute the skill and return results
    """

    def inject_skill(self, assembler: Any, skill: SkillDefinition) -> None:
        """Add skill content to a PromptAssembler instance.

        The skill prompt is added as a system section and the skill's tools
        are registered as required tools.

        Args:
            assembler: A PromptAssembler instance (or any object with
                       ``add_section(name, content)`` and
                       ``add_tools(tool_names)`` methods).
            skill: The skill definition to inject.
        """
        if hasattr(assembler, "add_section"):
            assembler.add_section(f"skill:{skill.name}", skill.prompt)
            logger.debug(
                "skill_executor.injected_prompt",
                skill=skill.name,
                prompt_length=len(skill.prompt),
            )

        if skill.tools and hasattr(assembler, "add_tools"):
            assembler.add_tools(skill.tools)
            logger.debug(
                "skill_executor.injected_tools",
                skill=skill.name,
                tools=skill.tools,
            )

    def handle_references(
        self, skill: SkillDefinition, working_dir: Path, *, skill_dir: Path | None = None
    ) -> list[Path]:
        """Copy reference files from the skill directory to the working directory.

        Args:
            skill: The skill definition containing reference paths.
            working_dir: Target directory where reference files should be placed.
            skill_dir: Base directory of the skill (for resolving relative paths).
                       If not provided, references with absolute paths are used as-is.

        Returns:
            List of paths to the copied reference files in the working directory.
        """
        copied: list[Path] = []
        if not skill.references:
            return copied

        for ref_name, ref_path_str in skill.references.items():
            ref_path = Path(ref_path_str)
            if not ref_path.is_absolute() and skill_dir:
                ref_path = skill_dir / ref_path

            if not ref_path.exists():
                logger.warning(
                    "skill_executor.reference_not_found",
                    skill=skill.name,
                    reference=ref_name,
                    path=str(ref_path),
                )
                continue

            dest = working_dir / ref_path.name
            if ref_path.is_file():
                shutil.copy2(ref_path, dest)
            elif ref_path.is_dir():
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(ref_path, dest)

            copied.append(dest)
            logger.debug(
                "skill_executor.reference_copied",
                skill=skill.name,
                reference=ref_name,
                src=str(ref_path),
                dest=str(dest),
            )

        return copied

    async def execute_skill(
        self,
        skill: SkillDefinition,
        context: dict[str, Any],
    ) -> SkillResult:
        """Execute a full skill pipeline.

        The context dict should include:
        - ``assembler``: A PromptAssembler instance (optional).
        - ``working_dir``: Path to the working directory.
        - ``skill_dir``: Path to the skill's source directory (optional).
        - ``run_fn``: An async callable ``(prompt, working_dir) -> output`` that
          actually runs the agent with the assembled prompt.

        Args:
            skill: The skill definition to execute.
            context: Execution context dict.

        Returns:
            SkillResult with execution outcome.
        """
        working_dir: Path = Path(context.get("working_dir", "/tmp"))
        skill_dir: Path | None = context.get("skill_dir")
        assembler = context.get("assembler")
        run_fn = context.get("run_fn")

        logger.info(
            "skill_executor.execute_start",
            skill=skill.name,
            working_dir=str(working_dir),
        )

        try:
            # Step 1: Inject skill into assembler
            if assembler is not None:
                self.inject_skill(assembler, skill)

            # Step 2: Handle reference files
            if skill_dir is not None:
                self.handle_references(skill, working_dir, skill_dir=skill_dir)

            # Step 3: Run the agent with the skill prompt
            output = ""
            if run_fn is not None:
                output = await run_fn(skill.prompt, working_dir)

            result = SkillResult(
                skill_name=skill.name,
                success=True,
                output=str(output) if output else "",
                tools_used=list(skill.tools),
            )

            logger.info(
                "skill_executor.execute_complete",
                skill=skill.name,
                success=True,
            )
            return result

        except Exception as exc:
            logger.error(
                "skill_executor.execute_failed",
                skill=skill.name,
                error=str(exc),
            )
            return SkillResult(
                skill_name=skill.name,
                success=False,
                error=str(exc),
            )
