"""Tool orchestrator: per-session tool lifecycle management (NEURA-292).

Coordinates the tool registry, context budget, and search engine to
provide a single interface for loading / unloading / querying tools
within an agent session.
"""

from __future__ import annotations

import structlog

from neura.agents.schema import ToolDefinition, ToolTier
from neura.errors import ToolNotFoundError
from neura.tools.budget import ContextBudgetManager
from neura.tools.registry import ToolRegistry
from neura.tools.token_tracker import TokenUsage

log = structlog.get_logger()


class ToolOrchestrator:
    """Manage tool loading per session within a token budget.

    Parameters:
        registry: The global tool registry.
        budget_manager: Budget manager for context-window tracking.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        budget_manager: ContextBudgetManager,
    ) -> None:
        self._registry = registry
        self._budget = budget_manager

    # ------------------------------------------------------------------
    # Session bootstrapping
    # ------------------------------------------------------------------

    def bootstrap_session(self, session_id: str) -> list[ToolDefinition]:
        """Load all ALWAYS_LOADED tools into *session_id*.

        Should be called once when a new session starts.

        Args:
            session_id: Session identifier.

        Returns:
            List of tools that were loaded.
        """
        always = self._registry.list_by_tier(ToolTier.ALWAYS_LOADED)
        loaded: list[ToolDefinition] = []
        for tool in always:
            self._budget.load(session_id, tool)
            loaded.append(tool)
        log.info("session_bootstrapped", session_id=session_id, tools=len(loaded))
        return loaded

    # ------------------------------------------------------------------
    # Tool management
    # ------------------------------------------------------------------

    def get_session_tools(self, session_id: str) -> list[ToolDefinition]:
        """Return currently loaded tools for *session_id*.

        Args:
            session_id: Session identifier.

        Returns:
            Ordered list of loaded tools.
        """
        return self._budget.get_loaded_tools(session_id)

    def load_tool(self, session_id: str, tool_name: str) -> list[str]:
        """Explicitly load a tool into the session context.

        Args:
            session_id: Session identifier.
            tool_name: Name of the tool to load.

        Returns:
            List of tool names evicted to make room (may be empty).

        Raises:
            ToolNotFoundError: If the tool does not exist in the registry.
        """
        try:
            tool = self._registry.get(tool_name)
        except KeyError as exc:
            raise ToolNotFoundError(str(exc)) from exc
        evicted = self._budget.load(session_id, tool)
        if evicted:
            log.info(
                "tools_evicted",
                session_id=session_id,
                loaded=tool_name,
                evicted=evicted,
            )
        return evicted

    def unload_tool(self, session_id: str, tool_name: str) -> bool:
        """Remove a tool from the session context.

        Args:
            session_id: Session identifier.
            tool_name: Name of the tool to unload.

        Returns:
            True if the tool was present and removed.
        """
        removed = self._budget.evict(session_id, tool_name)
        if removed:
            log.debug("tool_unloaded", session_id=session_id, tool=tool_name)
        return removed

    def get_budget_usage(self, session_id: str) -> TokenUsage:
        """Return current token budget usage for tool definitions.

        Args:
            session_id: Session identifier.

        Returns:
            TokenUsage reflecting how much of the budget is consumed.
        """
        return self._budget.get_usage(session_id)
