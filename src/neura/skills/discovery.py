"""Skill discovery -- meta-tool for agents to search and activate skills."""

from __future__ import annotations

from typing import Any

import structlog

from neura.skills.loader import SkillDefinition
from neura.skills.registry import SkillRegistry

logger = structlog.get_logger(__name__)


class SkillDiscovery:
    """Provides meta-tool interfaces for agents to discover and activate skills.

    Agents can use :meth:`skill_search` to find relevant skills and
    :meth:`activate_skill` to inject a skill into their active session.
    """

    def __init__(
        self,
        registry: SkillRegistry,
        *,
        tool_budget: dict[str, int] | None = None,
    ) -> None:
        """Initialize the discovery service.

        Args:
            registry: The skill registry to search.
            tool_budget: Optional mapping of session_id -> remaining tool budget.
                         When provided, activating a skill deducts its tool count.
        """
        self._registry = registry
        self._tool_budget = tool_budget if tool_budget is not None else {}
        self._active_skills: dict[str, list[str]] = {}  # session_id -> [skill_names]

    def skill_search(self, query: str) -> list[dict[str, Any]]:
        """Search available skills by keyword.

        This method is designed to be exposed as a meta-tool that agents can
        call to discover skills at runtime.

        Args:
            query: Free-text search query.

        Returns:
            List of dicts with skill metadata (name, description, triggers, tools).
        """
        matches = self._registry.search(query)
        results = [
            {
                "name": s.name,
                "description": s.description,
                "version": s.version,
                "triggers": s.triggers,
                "tools": s.tools,
            }
            for s in matches
        ]
        logger.debug("skill_discovery.search", query=query, result_count=len(results))
        return results

    def activate_skill(
        self, session_id: str, skill_name: str
    ) -> dict[str, Any]:
        """Activate a skill for a specific session.

        Loads the skill definition and tracks it as active for the session.
        If a tool budget is configured, the skill's tool count is deducted.

        Args:
            session_id: The active agent session identifier.
            skill_name: Name of the skill to activate.

        Returns:
            Dict with activation details (name, tools, prompt snippet).

        Raises:
            KeyError: If the skill is not found.
            ValueError: If the tool budget would be exceeded.
        """
        skill = self._registry.get(skill_name)

        # Check tool budget if configured
        if session_id in self._tool_budget:
            remaining = self._tool_budget[session_id]
            tool_cost = len(skill.tools)
            if tool_cost > remaining:
                raise ValueError(
                    f"Activating skill '{skill_name}' requires {tool_cost} tools "
                    f"but only {remaining} tool budget remains for session {session_id}"
                )
            self._tool_budget[session_id] = remaining - tool_cost

        # Track activation
        if session_id not in self._active_skills:
            self._active_skills[session_id] = []
        self._active_skills[session_id].append(skill_name)

        logger.info(
            "skill_discovery.activated",
            session_id=session_id,
            skill=skill_name,
            tools=skill.tools,
        )

        return {
            "name": skill.name,
            "description": skill.description,
            "tools": skill.tools,
            "prompt_preview": skill.prompt[:200] if skill.prompt else "",
            "activated": True,
        }

    def get_active_skills(self, session_id: str) -> list[SkillDefinition]:
        """Return all active skill definitions for a session.

        Args:
            session_id: The session identifier.

        Returns:
            List of SkillDefinitions currently active in the session.
        """
        skill_names = self._active_skills.get(session_id, [])
        skills: list[SkillDefinition] = []
        for name in skill_names:
            try:
                skills.append(self._registry.get(name))
            except KeyError:
                logger.warning(
                    "skill_discovery.active_skill_missing",
                    session_id=session_id,
                    skill=name,
                )
        return skills

    def deactivate_skill(self, session_id: str, skill_name: str) -> bool:
        """Deactivate a skill for a session.

        Args:
            session_id: The session identifier.
            skill_name: Name of the skill to deactivate.

        Returns:
            True if the skill was deactivated, False if it was not active.
        """
        if session_id not in self._active_skills:
            return False
        if skill_name not in self._active_skills[session_id]:
            return False
        self._active_skills[session_id].remove(skill_name)
        logger.info(
            "skill_discovery.deactivated",
            session_id=session_id,
            skill=skill_name,
        )
        return True
