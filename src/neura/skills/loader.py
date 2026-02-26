"""Skill loader -- parses SKILL.md files with YAML frontmatter + markdown body."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import structlog
import yaml

logger = structlog.get_logger(__name__)

# Regex to extract YAML frontmatter delimited by --- lines at the start of a file.
_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n(.*)", re.DOTALL)


@dataclass(frozen=True)
class SkillDefinition:
    """A parsed skill definition loaded from a SKILL.md file.

    Attributes:
        name: Unique identifier for the skill (e.g. "coding-task").
        description: Human-readable description of what the skill does.
        version: Semantic version string (e.g. "1.0").
        triggers: Keywords that can activate this skill.
        tools: Tool names the skill requires.
        prompt: Markdown body containing instructions for the agent.
        references: Mapping of reference name to file path (relative to skill dir).
    """

    name: str
    description: str = ""
    version: str = "1.0"
    triggers: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    prompt: str = ""
    references: dict[str, str] = field(default_factory=dict)


class SkillLoader:
    """Loads skill definitions from SKILL.md files.

    SKILL.md files contain a YAML frontmatter block (delimited by ``---``) followed
    by a markdown body that becomes the skill's prompt.
    """

    def load_from_file(self, path: str | Path) -> SkillDefinition:
        """Parse a single SKILL.md file and return its SkillDefinition.

        Args:
            path: Path to the SKILL.md file.

        Returns:
            Parsed SkillDefinition.

        Raises:
            FileNotFoundError: If the file does not exist.
            ValueError: If the file does not contain valid YAML frontmatter.
            yaml.YAMLError: If the frontmatter is not valid YAML.
        """
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"Skill file not found: {path}")

        content = path.read_text(encoding="utf-8")
        match = _FRONTMATTER_RE.match(content)
        if match is None:
            raise ValueError(
                f"Skill file '{path}' does not contain valid YAML frontmatter "
                "(expected --- delimiters)"
            )

        frontmatter_raw = match.group(1)
        body = match.group(2).strip()

        meta: dict = yaml.safe_load(frontmatter_raw) or {}

        skill = SkillDefinition(
            name=meta.get("name", path.parent.name),
            description=meta.get("description", ""),
            version=str(meta.get("version", "1.0")),
            triggers=meta.get("triggers", []),
            tools=meta.get("tools", []),
            prompt=body,
            references=meta.get("references", {}),
        )

        logger.debug(
            "skill.loaded",
            name=skill.name,
            version=skill.version,
            trigger_count=len(skill.triggers),
            tool_count=len(skill.tools),
        )
        return skill

    def load_from_directory(self, dir_path: str | Path) -> list[SkillDefinition]:
        """Scan a directory for SKILL.md files and load them all.

        Searches for files named ``SKILL.md`` in immediate subdirectories of
        *dir_path* (e.g. ``skills/coding-task/SKILL.md``).

        Args:
            dir_path: Root directory to scan.

        Returns:
            List of parsed SkillDefinitions.

        Raises:
            FileNotFoundError: If the directory does not exist.
        """
        dir_path = Path(dir_path)
        if not dir_path.is_dir():
            raise FileNotFoundError(f"Skills directory not found: {dir_path}")

        skills: list[SkillDefinition] = []
        for skill_file in sorted(dir_path.glob("*/SKILL.md")):
            try:
                skill = self.load_from_file(skill_file)
                skills.append(skill)
                logger.info("skill.discovered", name=skill.name, path=str(skill_file))
            except (ValueError, yaml.YAMLError) as exc:
                logger.warning(
                    "skill.load_error", path=str(skill_file), error=str(exc)
                )

        logger.info("skill.directory_scan_complete", dir=str(dir_path), count=len(skills))
        return skills
