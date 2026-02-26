"""Agent-callable meta-tools for dynamic tool discovery (NEURA-294).

These functions are designed to be registered as builtin tools so that
an agent can search for, load, and browse tools at runtime.

Each function operates on a module-level ``_registry`` / ``_orchestrator``
reference that must be set via :func:`configure` before use.
"""

from __future__ import annotations

from typing import Any

import structlog

from neura.agents.schema import ToolCategory
from neura.tools.orchestrator import ToolOrchestrator
from neura.tools.registry import ToolRegistry

log = structlog.get_logger()

# Module-level references, set by configure().
_registry: ToolRegistry | None = None
_orchestrator: ToolOrchestrator | None = None


def configure(
    registry: ToolRegistry,
    orchestrator: ToolOrchestrator,
) -> None:
    """Wire the meta-tools to the running registry and orchestrator.

    Must be called once during application startup.

    Args:
        registry: The global tool registry.
        orchestrator: The tool orchestrator for session management.
    """
    global _registry, _orchestrator  # noqa: PLW0603
    _registry = registry
    _orchestrator = orchestrator
    log.info("meta_tools_configured")


# ------------------------------------------------------------------
# Meta-tool functions
# ------------------------------------------------------------------


def tool_search(query: str, category: str | None = None) -> list[dict[str, Any]]:
    """Search for available tools by keyword.

    Args:
        query: Search keywords.
        category: Optional category name to filter results.

    Returns:
        List of tool summary dicts.
    """
    if _registry is None:
        return [{"error": "Tool registry not configured"}]

    cat_enum: ToolCategory | None = None
    if category is not None:
        try:
            cat_enum = ToolCategory(category)
        except ValueError:
            return [{"error": f"Unknown category: {category}"}]

    summaries = _registry.search(query, category=cat_enum)
    return [
        {
            "name": s.name,
            "description": s.description,
            "category": s.category.value,
            "tier": s.tier.value,
            "token_estimate": s.token_estimate,
        }
        for s in summaries
    ]


def load_tool(session_id: str, tool_name: str) -> dict[str, Any]:
    """Load a deferred tool into the session context.

    Args:
        session_id: Current session identifier.
        tool_name: Name of the tool to load.

    Returns:
        Dict with load status and any evicted tools.
    """
    if _orchestrator is None:
        return {"error": "Tool orchestrator not configured"}

    try:
        evicted = _orchestrator.load_tool(session_id, tool_name)
        return {
            "loaded": tool_name,
            "evicted": evicted,
        }
    except Exception as exc:
        return {"error": str(exc)}


def list_categories() -> list[dict[str, str]]:
    """Return all available tool categories.

    Returns:
        List of dicts with ``name`` and ``value`` keys.
    """
    return [
        {"name": cat.name, "value": cat.value}
        for cat in ToolCategory
    ]
