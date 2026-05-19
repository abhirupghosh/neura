"""Tests for SkillRegistry."""

from __future__ import annotations

from pathlib import Path

import pytest

from neura.skills.loader import SkillDefinition
from neura.skills.registry import SkillRegistry

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_skill(
    name: str = "test-skill",
    description: str = "A test skill",
    triggers: list[str] | None = None,
    tools: list[str] | None = None,
) -> SkillDefinition:
    return SkillDefinition(
        name=name,
        description=description,
        triggers=triggers or [],
        tools=tools or [],
        prompt="Test prompt",
    )


@pytest.fixture
def registry() -> SkillRegistry:
    return SkillRegistry()


@pytest.fixture
def skill_dir(tmp_path: Path) -> Path:
    """Create a temporary directory with SKILL.md files for directory loading."""
    for skill_name in ("alpha", "beta"):
        d = tmp_path / skill_name
        d.mkdir()
        (d / "SKILL.md").write_text(
            f"---\nname: {skill_name}\ndescription: Skill {skill_name}\n---\n\nBody.\n"
        )
    return tmp_path


# ---------------------------------------------------------------------------
# register / get
# ---------------------------------------------------------------------------


class TestRegisterGet:
    def test_register_and_get(self, registry: SkillRegistry) -> None:
        """Can register and retrieve a skill."""
        skill = _make_skill()
        registry.register(skill)
        result = registry.get("test-skill")
        assert result.name == "test-skill"

    def test_get_nonexistent_raises(self, registry: SkillRegistry) -> None:
        """Getting an unregistered skill raises KeyError."""
        with pytest.raises(KeyError, match="not found"):
            registry.get("nonexistent")

    def test_register_replaces_existing(self, registry: SkillRegistry) -> None:
        """Registering a skill with the same name replaces the old one."""
        registry.register(_make_skill(description="v1"))
        registry.register(_make_skill(description="v2"))
        assert registry.get("test-skill").description == "v2"


# ---------------------------------------------------------------------------
# list_all
# ---------------------------------------------------------------------------


class TestListAll:
    def test_list_all_empty(self, registry: SkillRegistry) -> None:
        """list_all returns empty list when empty."""
        assert registry.list_all() == []

    def test_list_all_returns_all(self, registry: SkillRegistry) -> None:
        """list_all returns all registered skills."""
        registry.register(_make_skill("a"))
        registry.register(_make_skill("b"))
        registry.register(_make_skill("c"))
        names = {s.name for s in registry.list_all()}
        assert names == {"a", "b", "c"}


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------


class TestSearch:
    def test_search_by_name(self, registry: SkillRegistry) -> None:
        """Search matches on skill name."""
        registry.register(_make_skill("coding-task", description="Code things"))
        registry.register(_make_skill("review", description="Review PRs"))
        results = registry.search("coding")
        assert len(results) == 1
        assert results[0].name == "coding-task"

    def test_search_by_description(self, registry: SkillRegistry) -> None:
        """Search matches on description."""
        registry.register(_make_skill("alpha", description="Build features"))
        registry.register(_make_skill("beta", description="Review code"))
        results = registry.search("features")
        assert len(results) == 1
        assert results[0].name == "alpha"

    def test_search_by_trigger(self, registry: SkillRegistry) -> None:
        """Search matches on triggers."""
        registry.register(_make_skill("task", triggers=["implement", "build"]))
        registry.register(_make_skill("review", triggers=["review", "check"]))
        results = registry.search("implement")
        assert len(results) == 1
        assert results[0].name == "task"

    def test_search_empty_query_returns_all(self, registry: SkillRegistry) -> None:
        """Empty query returns all skills."""
        registry.register(_make_skill("a"))
        registry.register(_make_skill("b"))
        results = registry.search("")
        assert len(results) == 2

    def test_search_no_match(self, registry: SkillRegistry) -> None:
        """Search returns empty list when nothing matches."""
        registry.register(_make_skill("alpha"))
        assert registry.search("zzzzz") == []

    def test_search_case_insensitive(self, registry: SkillRegistry) -> None:
        """Search is case-insensitive."""
        registry.register(_make_skill("Coding-Task", description="IMPLEMENT features"))
        results = registry.search("coding")
        assert len(results) == 1

    def test_search_priority_name_over_description(self, registry: SkillRegistry) -> None:
        """Name matches come before description matches."""
        registry.register(_make_skill("build", description="Something else"))
        registry.register(_make_skill("other", description="Build features"))
        results = registry.search("build")
        assert results[0].name == "build"
        assert results[1].name == "other"


# ---------------------------------------------------------------------------
# load_directory
# ---------------------------------------------------------------------------


class TestLoadDirectory:
    def test_load_directory(self, registry: SkillRegistry, skill_dir: Path) -> None:
        """Loads skills from a directory."""
        count = registry.load_directory(skill_dir)
        assert count == 2
        names = {s.name for s in registry.list_all()}
        assert names == {"alpha", "beta"}

    def test_load_directory_not_found(self, registry: SkillRegistry) -> None:
        """Raises FileNotFoundError for missing directory."""
        with pytest.raises(FileNotFoundError):
            registry.load_directory("/nonexistent/skills")


# ---------------------------------------------------------------------------
# clear
# ---------------------------------------------------------------------------


class TestClear:
    def test_clear(self, registry: SkillRegistry) -> None:
        """Clear removes all skills."""
        registry.register(_make_skill("a"))
        registry.register(_make_skill("b"))
        registry.clear()
        assert registry.list_all() == []


# ---------------------------------------------------------------------------
# DB persistence
# ---------------------------------------------------------------------------


class TestDBPersistence:
    @pytest.mark.asyncio
    async def test_save_to_db(self, registry: SkillRegistry) -> None:
        """save_to_db calls execute for each skill."""
        from unittest.mock import AsyncMock

        db = AsyncMock()
        db.dialect = "postgres"
        registry.register(_make_skill("s1"))
        registry.register(_make_skill("s2"))
        count = await registry.save_to_db(db)
        assert count == 2
        assert db.execute.call_count == 2

    @pytest.mark.asyncio
    async def test_load_from_db(self, registry: SkillRegistry) -> None:
        """load_from_db populates the registry from DB rows."""
        import json
        from unittest.mock import AsyncMock

        db = AsyncMock()
        db.fetch.return_value = [
            {
                "name": "from-db",
                "description": "Loaded from DB",
                "version": "1.0",
                "triggers": json.dumps(["trigger1"]),
                "tools": json.dumps(["tool1"]),
                "prompt": "DB prompt",
                "refs": json.dumps({}),
            }
        ]
        count = await registry.load_from_db(db)
        assert count == 1
        skill = registry.get("from-db")
        assert skill.description == "Loaded from DB"
        assert skill.triggers == ["trigger1"]
