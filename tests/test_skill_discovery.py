"""Tests for SkillDiscovery."""

from __future__ import annotations

import pytest

from neura.skills.discovery import SkillDiscovery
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
        tools=tools or ["tool_a", "tool_b"],
        prompt="Test prompt body",
    )


@pytest.fixture
def registry() -> SkillRegistry:
    reg = SkillRegistry()
    reg.register(_make_skill("coding-task", "Code things", ["implement", "build"]))
    reg.register(_make_skill("review", "Review PRs", ["review", "check"]))
    reg.register(_make_skill("research", "Research code", ["analyze"]))
    return reg


@pytest.fixture
def discovery(registry: SkillRegistry) -> SkillDiscovery:
    return SkillDiscovery(registry)


@pytest.fixture
def budgeted_discovery(registry: SkillRegistry) -> SkillDiscovery:
    """Discovery with a tool budget set for session-1."""
    return SkillDiscovery(registry, tool_budget={"session-1": 5})


# ---------------------------------------------------------------------------
# skill_search
# ---------------------------------------------------------------------------


class TestSkillSearch:
    def test_search_returns_matches(self, discovery: SkillDiscovery) -> None:
        """Search returns matching skills as dicts."""
        results = discovery.skill_search("coding")
        assert len(results) == 1
        assert results[0]["name"] == "coding-task"
        assert "description" in results[0]
        assert "triggers" in results[0]
        assert "tools" in results[0]

    def test_search_empty_returns_all(self, discovery: SkillDiscovery) -> None:
        """Empty query returns all skills."""
        results = discovery.skill_search("")
        assert len(results) == 3

    def test_search_no_match(self, discovery: SkillDiscovery) -> None:
        """No matches returns empty list."""
        results = discovery.skill_search("nonexistent")
        assert results == []

    def test_search_result_format(self, discovery: SkillDiscovery) -> None:
        """Each result has the expected keys."""
        results = discovery.skill_search("review")
        assert len(results) == 1
        r = results[0]
        expected_keys = {"name", "description", "version", "triggers", "tools"}
        assert set(r.keys()) == expected_keys


# ---------------------------------------------------------------------------
# activate_skill
# ---------------------------------------------------------------------------


class TestActivateSkill:
    def test_activate_returns_activation_info(self, discovery: SkillDiscovery) -> None:
        """Activating a skill returns its metadata."""
        result = discovery.activate_skill("sess-1", "coding-task")
        assert result["name"] == "coding-task"
        assert result["activated"] is True
        assert "tools" in result

    def test_activate_nonexistent_raises(self, discovery: SkillDiscovery) -> None:
        """Activating a missing skill raises KeyError."""
        with pytest.raises(KeyError, match="not found"):
            discovery.activate_skill("sess-1", "nonexistent")

    def test_activate_tracks_active_skills(self, discovery: SkillDiscovery) -> None:
        """Activated skills are tracked for the session."""
        discovery.activate_skill("sess-1", "coding-task")
        discovery.activate_skill("sess-1", "review")
        active = discovery.get_active_skills("sess-1")
        names = {s.name for s in active}
        assert names == {"coding-task", "review"}

    def test_activate_different_sessions(self, discovery: SkillDiscovery) -> None:
        """Different sessions track skills independently."""
        discovery.activate_skill("sess-1", "coding-task")
        discovery.activate_skill("sess-2", "review")
        assert len(discovery.get_active_skills("sess-1")) == 1
        assert len(discovery.get_active_skills("sess-2")) == 1

    def test_prompt_preview_included(self, discovery: SkillDiscovery) -> None:
        """Activation result includes a prompt preview."""
        result = discovery.activate_skill("sess-1", "coding-task")
        assert "prompt_preview" in result


# ---------------------------------------------------------------------------
# Tool budget
# ---------------------------------------------------------------------------


class TestToolBudget:
    def test_budget_deducted_on_activate(
        self, budgeted_discovery: SkillDiscovery
    ) -> None:
        """Activating a skill deducts from tool budget."""
        budgeted_discovery.activate_skill("session-1", "coding-task")
        # coding-task has 2 tools, budget was 5, so 3 remaining
        assert budgeted_discovery._tool_budget["session-1"] == 3

    def test_budget_exceeded_raises(self, budgeted_discovery: SkillDiscovery) -> None:
        """Raises ValueError when budget would be exceeded."""
        # Activate twice (4 tools used), then try a third (would need 6 total)
        budgeted_discovery.activate_skill("session-1", "coding-task")  # 5 -> 3
        budgeted_discovery.activate_skill("session-1", "review")  # 3 -> 1
        with pytest.raises(ValueError, match="tool budget"):
            budgeted_discovery.activate_skill("session-1", "research")  # needs 2, only 1

    def test_no_budget_tracking_by_default(self, discovery: SkillDiscovery) -> None:
        """Without budget config, activation always succeeds."""
        # Should not raise even without budget tracking
        discovery.activate_skill("any-session", "coding-task")
        discovery.activate_skill("any-session", "review")
        discovery.activate_skill("any-session", "research")


# ---------------------------------------------------------------------------
# get_active_skills
# ---------------------------------------------------------------------------


class TestGetActiveSkills:
    def test_empty_for_unknown_session(self, discovery: SkillDiscovery) -> None:
        """Returns empty list for session with no active skills."""
        assert discovery.get_active_skills("unknown-session") == []

    def test_returns_skill_definitions(self, discovery: SkillDiscovery) -> None:
        """Returns actual SkillDefinition objects."""
        discovery.activate_skill("sess-1", "coding-task")
        active = discovery.get_active_skills("sess-1")
        assert len(active) == 1
        assert isinstance(active[0], SkillDefinition)
        assert active[0].name == "coding-task"


# ---------------------------------------------------------------------------
# deactivate_skill
# ---------------------------------------------------------------------------


class TestDeactivateSkill:
    def test_deactivate_removes_skill(self, discovery: SkillDiscovery) -> None:
        """Deactivating a skill removes it from active list."""
        discovery.activate_skill("sess-1", "coding-task")
        assert discovery.deactivate_skill("sess-1", "coding-task") is True
        assert discovery.get_active_skills("sess-1") == []

    def test_deactivate_not_active_returns_false(self, discovery: SkillDiscovery) -> None:
        """Returns False when deactivating a skill that is not active."""
        assert discovery.deactivate_skill("sess-1", "coding-task") is False

    def test_deactivate_unknown_session_returns_false(self, discovery: SkillDiscovery) -> None:
        """Returns False for unknown session."""
        assert discovery.deactivate_skill("unknown", "coding-task") is False
