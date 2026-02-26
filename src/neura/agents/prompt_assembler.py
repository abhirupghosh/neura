"""Layered prompt assembler for agent sessions (NEURA-295).

Composes a final system prompt from multiple layers:

1. System prompt (base instructions)
2. Repository context (conventions, memory)
3. User context (preferences)
4. Active skill content
5. Task description
6. Tool summaries (deferred tools available for discovery)
7. Always-loaded tool definitions (full schemas)

Each layer is implemented as an overridable method so subclasses can
customise assembly for different agent types.
"""

from __future__ import annotations

import json
from typing import Any

import structlog

from neura.agents.schema import ToolDefinition

log = structlog.get_logger()


class PromptAssembler:
    """Build a complete prompt from layered components.

    Parameters:
        system_prompt: Base system instructions.
    """

    def __init__(self, system_prompt: str = "") -> None:
        self._system_prompt = system_prompt

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    def assemble(
        self,
        task: str,
        session_tools: list[ToolDefinition] | None = None,
        deferred_tools: list[ToolDefinition] | None = None,
        skill: str | None = None,
        memories: list[str] | None = None,
        repo_context: str | None = None,
        user_context: str | None = None,
    ) -> str:
        """Assemble the full prompt.

        Args:
            task: The task description / user message.
            session_tools: Tools currently loaded in the session
                (full schemas will be included).
            deferred_tools: Deferred tools not yet loaded (summaries only).
            skill: Active skill content to inject.
            memories: Repository-level memory strings.
            repo_context: Repository-specific conventions / context.
            user_context: User preference context.

        Returns:
            Assembled prompt string.
        """
        session_tools = session_tools or []
        deferred_tools = deferred_tools or []

        sections: list[str] = []

        # 1. System prompt
        sys_section = self.build_system_section()
        if sys_section:
            sections.append(sys_section)

        # 2. Repository context
        repo_section = self.build_repo_section(repo_context, memories)
        if repo_section:
            sections.append(repo_section)

        # 3. User context
        user_section = self.build_user_section(user_context)
        if user_section:
            sections.append(user_section)

        # 4. Skill content
        skill_section = self.build_skill_section(skill)
        if skill_section:
            sections.append(skill_section)

        # 5. Task
        task_section = self.build_task_section(task)
        if task_section:
            sections.append(task_section)

        # 6. Deferred tool summaries
        deferred_section = self.build_deferred_tools_section(deferred_tools)
        if deferred_section:
            sections.append(deferred_section)

        # 7. Loaded tool definitions
        loaded_section = self.build_loaded_tools_section(session_tools)
        if loaded_section:
            sections.append(loaded_section)

        prompt = "\n\n".join(sections)
        log.debug(
            "prompt_assembled",
            sections=len(sections),
            chars=len(prompt),
            loaded_tools=len(session_tools),
            deferred_tools=len(deferred_tools),
        )
        return prompt

    # ------------------------------------------------------------------
    # Layer builders (override in subclasses)
    # ------------------------------------------------------------------

    def build_system_section(self) -> str:
        """Return the base system prompt."""
        return self._system_prompt

    def build_repo_section(
        self,
        repo_context: str | None,
        memories: list[str] | None,
    ) -> str:
        """Build repository context section."""
        parts: list[str] = []
        if repo_context:
            parts.append(f"## Repository Context\n{repo_context}")
        if memories:
            parts.append("## Memories\n" + "\n".join(f"- {m}" for m in memories))
        return "\n\n".join(parts)

    def build_user_section(self, user_context: str | None) -> str:
        """Build user preferences section."""
        if not user_context:
            return ""
        return f"## User Preferences\n{user_context}"

    def build_skill_section(self, skill: str | None) -> str:
        """Build active skill section."""
        if not skill:
            return ""
        return f"## Active Skill\n{skill}"

    def build_task_section(self, task: str) -> str:
        """Build the task description section."""
        if not task:
            return ""
        return f"## Task\n{task}"

    def build_deferred_tools_section(
        self,
        deferred_tools: list[ToolDefinition],
    ) -> str:
        """Build a summary section for tools available but not yet loaded."""
        if not deferred_tools:
            return ""
        lines = ["## Available Tools (not yet loaded)"]
        lines.append("Use the `load_tool` meta-tool to load any of these into your session.\n")
        for tool in deferred_tools:
            lines.append(f"- **{tool.name}** ({tool.category.value}): {tool.description}")
        return "\n".join(lines)

    def build_loaded_tools_section(
        self,
        session_tools: list[ToolDefinition],
    ) -> str:
        """Build full schema section for loaded tools."""
        if not session_tools:
            return ""
        lines = ["## Loaded Tools"]
        for tool in session_tools:
            schema = _tool_schema_block(tool)
            lines.append(schema)
        return "\n\n".join(lines)


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------


def _tool_schema_block(tool: ToolDefinition) -> str:
    """Format a tool definition as a readable schema block."""
    parts = [f"### {tool.name}"]
    if tool.description:
        parts.append(tool.description)
    if tool.parameters_schema:
        parts.append(f"Parameters: ```json\n{json.dumps(tool.parameters_schema, indent=2)}\n```")
    meta: dict[str, Any] = {
        "tier": tool.tier.value,
        "category": tool.category.value,
    }
    if tool.mcp_server:
        meta["mcp_server"] = tool.mcp_server
    parts.append(f"Metadata: {json.dumps(meta)}")
    return "\n".join(parts)
