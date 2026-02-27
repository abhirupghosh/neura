"""Context budget manager for per-session tool loading (NEURA-293).

Tracks which tools are loaded into each session's context window and
enforces a token budget, evicting least-recently-used tools when needed.
"""

from __future__ import annotations

import asyncio
import json
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

import structlog

from neura.agents.schema import ToolDefinition
from neura.redis_keys import tool_lru_key
from neura.tools.token_tracker import TokenUsage

log = structlog.get_logger()

# Default maximum tokens that tool definitions may occupy in context.
DEFAULT_BUDGET = 8192

# Redis TTL for LRU session data: 2 hours.
_LRU_TTL = 7200


@dataclass
class _SessionBudget:
    """In-memory state for a single session's tool budget."""

    tools: OrderedDict[str, ToolDefinition]
    budget: int


class ContextBudgetManager:
    """Manage per-session tool context budgets with LRU eviction.

    When *redis* is ``None`` the manager operates purely in-memory.
    """

    def __init__(
        self,
        redis: Any | None = None,
        default_budget: int = DEFAULT_BUDGET,
    ) -> None:
        self._redis = redis
        self._default_budget = default_budget
        # In-memory session tracking.
        self._sessions: dict[str, _SessionBudget] = {}

    def _get_session(self, session_id: str) -> _SessionBudget:
        if session_id not in self._sessions:
            self._sessions[session_id] = _SessionBudget(
                tools=OrderedDict(),
                budget=self._default_budget,
            )
        return self._sessions[session_id]

    def _used_tokens(self, session: _SessionBudget) -> int:
        return sum(t.token_estimate for t in session.tools.values())

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def can_load(self, session_id: str, tool: ToolDefinition) -> bool:
        """Check whether *tool* fits into the session's remaining budget.

        This does **not** account for LRU eviction; it simply checks
        whether the tool fits in the currently available space.

        Args:
            session_id: Session identifier.
            tool: The tool to check.

        Returns:
            True if the tool fits without eviction.
        """
        session = self._get_session(session_id)
        if tool.name in session.tools:
            return True  # Already loaded.
        remaining = session.budget - self._used_tokens(session)
        return tool.token_estimate <= remaining

    def load(self, session_id: str, tool: ToolDefinition) -> list[str]:
        """Load *tool* into the session, evicting LRU tools if necessary.

        Args:
            session_id: Session identifier.
            tool: The tool definition to load.

        Returns:
            List of tool names that were evicted to make room (may be empty).
        """
        session = self._get_session(session_id)

        # If already loaded, just move to end (most recently used).
        if tool.name in session.tools:
            session.tools.move_to_end(tool.name)
            self._persist_lru(session_id, session)
            return []

        evicted: list[str] = []
        # Evict LRU tools until there is room.
        while session.tools and (session.budget - self._used_tokens(session)) < tool.token_estimate:
            evicted_name, _ = session.tools.popitem(last=False)
            evicted.append(evicted_name)
            log.debug("budget_evict", session_id=session_id, evicted=evicted_name)

        # Guard: if after evicting all possible tools there is still not enough
        # room, refuse to load the tool (it exceeds the total budget).
        if (session.budget - self._used_tokens(session)) < tool.token_estimate:
            log.warning(
                "budget_exceeded",
                session_id=session_id,
                tool=tool.name,
                tool_tokens=tool.token_estimate,
                available=session.budget - self._used_tokens(session),
                budget=session.budget,
            )
            raise ValueError(
                f"Tool '{tool.name}' requires {tool.token_estimate} tokens but "
                f"only {session.budget - self._used_tokens(session)} available "
                f"(budget={session.budget})"
            )

        session.tools[tool.name] = tool
        self._persist_lru(session_id, session)

        log.debug(
            "budget_load",
            session_id=session_id,
            tool=tool.name,
            used=self._used_tokens(session),
            budget=session.budget,
            evicted=evicted,
        )
        return evicted

    def evict(self, session_id: str, tool_name: str) -> bool:
        """Remove *tool_name* from the session's loaded tools.

        Args:
            session_id: Session identifier.
            tool_name: Name of the tool to unload.

        Returns:
            True if the tool was present and removed.
        """
        session = self._get_session(session_id)
        if tool_name in session.tools:
            del session.tools[tool_name]
            self._persist_lru(session_id, session)
            return True
        return False

    def get_usage(self, session_id: str) -> TokenUsage:
        """Return current token usage for tool definitions in *session_id*.

        Args:
            session_id: Session identifier.

        Returns:
            TokenUsage where prompt_tokens reflects the tool-definition budget used.
        """
        session = self._get_session(session_id)
        used = self._used_tokens(session)
        return TokenUsage(prompt_tokens=used, completion_tokens=0, total_tokens=used)

    def get_loaded_tools(self, session_id: str) -> list[ToolDefinition]:
        """Return the list of currently loaded tools for *session_id*.

        Args:
            session_id: Session identifier.

        Returns:
            Ordered list of loaded ToolDefinitions (most recently used last).
        """
        session = self._get_session(session_id)
        return list(session.tools.values())

    def get_budget(self, session_id: str) -> int:
        """Return the total token budget for the session.

        Args:
            session_id: Session identifier.

        Returns:
            The budget in tokens.
        """
        return self._get_session(session_id).budget

    # ------------------------------------------------------------------
    # Redis persistence helpers
    # ------------------------------------------------------------------

    def _persist_lru(self, session_id: str, session: _SessionBudget) -> None:
        """Best-effort persist session LRU order to Redis via fire-and-forget.

        We store just the ordered list of tool names; tool definitions
        are looked up from the registry on reload.
        """
        if self._redis is None:
            return
        key = tool_lru_key(session_id)
        data = json.dumps(list(session.tools.keys()))
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._async_persist_lru(key, data, session_id))
        except RuntimeError:
            # No running event loop — skip Redis persistence.
            log.debug("redis_persist_lru_no_loop", session_id=session_id)

    async def _async_persist_lru(self, key: str, data: str, session_id: str) -> None:
        """Coroutine that actually persists LRU data to Redis."""
        try:
            await self._redis.set(key, data, ex=_LRU_TTL)
        except Exception:
            log.warning("redis_persist_lru_failed", session_id=session_id, exc_info=True)
