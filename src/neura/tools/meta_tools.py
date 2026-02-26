"""Agent-callable meta-tools for dynamic tool discovery and memory (NEURA-294, NEURA-302).

These functions are designed to be registered as builtin tools so that
an agent can search for, load, and browse tools at runtime, and read/write
memories across scopes.

Each function operates on module-level references that must be set via
:func:`configure` before use.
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
_memory_store: Any | None = None


def configure(
    registry: ToolRegistry,
    orchestrator: ToolOrchestrator,
    memory_store: Any | None = None,
) -> None:
    """Wire the meta-tools to the running registry, orchestrator, and memory store.

    Must be called once during application startup.

    Args:
        registry: The global tool registry.
        orchestrator: The tool orchestrator for session management.
        memory_store: Optional MemoryStore for memory read/write tools.
    """
    global _registry, _orchestrator, _memory_store  # noqa: PLW0603
    _registry = registry
    _orchestrator = orchestrator
    _memory_store = memory_store
    log.info("meta_tools_configured", memory_enabled=memory_store is not None)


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


# ------------------------------------------------------------------
# Memory tools (NEURA-302)
# ------------------------------------------------------------------


async def memory_read(
    scope: str,
    key: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read memories from a specific scope.

    Args:
        scope: Memory scope -- one of "user", "chat", "repo".
        key: The primary key within the scope (user_id, chat_id,
            or owner/repo).
        context: Optional context dict with user_id, channel, thread_ts,
            repo_owner, repo_name.

    Returns:
        Dict of memory entries for the given scope and key.
    """
    if _memory_store is None:
        return {"error": "Memory store not configured"}

    try:
        result = await _memory_store.read(scope, key, context)
        return {"scope": scope, "key": key, "memories": result}
    except Exception as exc:
        return {"error": str(exc)}


async def memory_write(
    scope: str,
    key: str,
    value: Any,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write a memory entry to a specific scope.

    Args:
        scope: Memory scope -- one of "user", "chat", "repo".
        key: The primary key within the scope.
        value: The value to store.
        context: Optional context dict with memory_key, user_id, etc.

    Returns:
        Dict confirming the write or containing an error.
    """
    if _memory_store is None:
        return {"error": "Memory store not configured"}

    try:
        await _memory_store.write(scope, key, value, context)
        return {"scope": scope, "key": key, "status": "written"}
    except Exception as exc:
        return {"error": str(exc)}
