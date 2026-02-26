"""Tests for SkillLoader and SkillDefinition."""

from __future__ import annotations

from pathlib import Path

import pytest

from neura.skills.loader import SkillDefinition, SkillLoader

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def loader() -> SkillLoader:
    return SkillLoader()


@pytest.fixture
def skill_dir(tmp_path: Path) -> Path:
    """Create a temporary directory with SKILL.md files."""
    # Skill 1: coding-task
    coding = tmp_path / "coding-task"
    coding.mkdir()
    (coding / "SKILL.md").write_text(
        "---\n"
        "name: coding-task\n"
        "description: Implement coding tasks\n"
        'version: "1.0"\n'
        "triggers:\n"
        "  - implement\n"
        "  - build\n"
        "tools:\n"
        "  - read_file\n"
        "  - write_file\n"
        "references:\n"
        "  template: templates/base.py\n"
        "---\n"
        "\n"
        "# Coding Task\n"
        "\n"
        "Instructions for coding.\n"
    )

    # Skill 2: review
    review = tmp_path / "review"
    review.mkdir()
    (review / "SKILL.md").write_text(
        "---\n"
        "name: review\n"
        "description: Review PRs\n"
        "---\n"
        "\n"
        "# Review\n"
        "\n"
        "Review instructions.\n"
    )

    # A non-skill directory (should be ignored)
    other = tmp_path / "not-a-skill"
    other.mkdir()
    (other / "README.md").write_text("Not a skill")

    return tmp_path


@pytest.fixture
def single_skill_file(tmp_path: Path) -> Path:
    """Create a single SKILL.md file."""
    skill_dir = tmp_path / "test-skill"
    skill_dir.mkdir()
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(
        "---\n"
        "name: test-skill\n"
        "description: A test skill\n"
        'version: "2.0"\n'
        "triggers:\n"
        "  - test\n"
        "  - check\n"
        "tools:\n"
        "  - run_tests\n"
        "---\n"
        "\n"
        "# Test Skill\n"
        "\n"
        "This is the prompt body.\n"
    )
    return skill_file


# ---------------------------------------------------------------------------
# SkillDefinition dataclass
# ---------------------------------------------------------------------------


class TestSkillDefinition:
    def test_defaults(self) -> None:
        """SkillDefinition has sensible defaults."""
        skill = SkillDefinition(name="minimal")
        assert skill.name == "minimal"
        assert skill.description == ""
        assert skill.version == "1.0"
        assert skill.triggers == []
        assert skill.tools == []
        assert skill.prompt == ""
        assert skill.references == {}

    def test_full_construction(self) -> None:
        """Can construct with all fields."""
        skill = SkillDefinition(
            name="full",
            description="Full skill",
            version="3.0",
            triggers=["a", "b"],
            tools=["t1", "t2"],
            prompt="Do stuff",
            references={"ref": "path/to/ref"},
        )
        assert skill.name == "full"
        assert skill.triggers == ["a", "b"]
        assert skill.tools == ["t1", "t2"]
        assert skill.references == {"ref": "path/to/ref"}

    def test_frozen(self) -> None:
        """SkillDefinition is frozen (immutable)."""
        skill = SkillDefinition(name="frozen")
        with pytest.raises(AttributeError):
            skill.name = "changed"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# SkillLoader.load_from_file
# ---------------------------------------------------------------------------


class TestLoadFromFile:
    def test_load_valid_file(self, loader: SkillLoader, single_skill_file: Path) -> None:
        """Loads a valid SKILL.md and parses all fields."""
        skill = loader.load_from_file(single_skill_file)
        assert skill.name == "test-skill"
        assert skill.description == "A test skill"
        assert skill.version == "2.0"
        assert skill.triggers == ["test", "check"]
        assert skill.tools == ["run_tests"]
        assert "# Test Skill" in skill.prompt
        assert "This is the prompt body." in skill.prompt

    def test_file_not_found(self, loader: SkillLoader) -> None:
        """Raises FileNotFoundError for missing file."""
        with pytest.raises(FileNotFoundError, match="not found"):
            loader.load_from_file("/nonexistent/SKILL.md")

    def test_no_frontmatter_raises(self, loader: SkillLoader, tmp_path: Path) -> None:
        """Raises ValueError when file has no YAML frontmatter."""
        bad_file = tmp_path / "SKILL.md"
        bad_file.write_text("# Just markdown, no frontmatter\n")
        with pytest.raises(ValueError, match="does not contain valid YAML frontmatter"):
            loader.load_from_file(bad_file)

    def test_empty_frontmatter(self, loader: SkillLoader, tmp_path: Path) -> None:
        """Handles empty frontmatter gracefully, using directory name as fallback."""
        skill_dir = tmp_path / "fallback-name"
        skill_dir.mkdir()
        skill_file = skill_dir / "SKILL.md"
        skill_file.write_text("---\n\n---\n\nBody text.\n")
        skill = loader.load_from_file(skill_file)
        assert skill.name == "fallback-name"
        assert skill.prompt == "Body text."

    def test_minimal_frontmatter(self, loader: SkillLoader, tmp_path: Path) -> None:
        """Handles frontmatter with only name."""
        skill_file = tmp_path / "SKILL.md"
        skill_file.write_text("---\nname: minimal\n---\n\nMinimal body.\n")
        skill = loader.load_from_file(skill_file)
        assert skill.name == "minimal"
        assert skill.triggers == []
        assert skill.tools == []

    def test_references_parsed(self, loader: SkillLoader, skill_dir: Path) -> None:
        """References dict is parsed from frontmatter."""
        skill = loader.load_from_file(skill_dir / "coding-task" / "SKILL.md")
        assert skill.references == {"template": "templates/base.py"}


# ---------------------------------------------------------------------------
# SkillLoader.load_from_directory
# ---------------------------------------------------------------------------


class TestLoadFromDirectory:
    def test_loads_all_skills(self, loader: SkillLoader, skill_dir: Path) -> None:
        """Loads all SKILL.md files from subdirectories."""
        skills = loader.load_from_directory(skill_dir)
        assert len(skills) == 2
        names = {s.name for s in skills}
        assert names == {"coding-task", "review"}

    def test_directory_not_found(self, loader: SkillLoader) -> None:
        """Raises FileNotFoundError for missing directory."""
        with pytest.raises(FileNotFoundError, match="not found"):
            loader.load_from_directory("/nonexistent/skills")

    def test_empty_directory(self, loader: SkillLoader, tmp_path: Path) -> None:
        """Returns empty list for directory with no SKILL.md files."""
        skills = loader.load_from_directory(tmp_path)
        assert skills == []

    def test_skips_invalid_files(self, loader: SkillLoader, tmp_path: Path) -> None:
        """Skips files with invalid frontmatter and logs a warning."""
        bad_skill = tmp_path / "bad-skill"
        bad_skill.mkdir()
        (bad_skill / "SKILL.md").write_text("No frontmatter here!\n")

        good_skill = tmp_path / "good-skill"
        good_skill.mkdir()
        (good_skill / "SKILL.md").write_text("---\nname: good\n---\n\nGood body.\n")

        skills = loader.load_from_directory(tmp_path)
        assert len(skills) == 1
        assert skills[0].name == "good"
