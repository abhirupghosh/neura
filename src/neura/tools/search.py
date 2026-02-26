"""Fuzzy tool search engine (NEURA-293).

Provides keyword-based fuzzy matching over registered tool definitions
so that agents can discover tools dynamically.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import structlog

from neura.agents.schema import ToolCategory, ToolDefinition, ToolTier

log = structlog.get_logger()


@dataclass(frozen=True)
class ToolSummary:
    """Lightweight summary returned by search results."""

    name: str
    description: str
    category: ToolCategory
    tier: ToolTier
    token_estimate: int


class ToolSearchEngine:
    """Search registered tools by keyword with optional category filtering.

    The engine scores each tool against the query by counting how many
    query tokens appear in the tool's name or description (case-insensitive).
    """

    def __init__(self, tools: list[ToolDefinition] | None = None) -> None:
        self._tools: list[ToolDefinition] = list(tools) if tools else []

    def set_tools(self, tools: list[ToolDefinition]) -> None:
        """Replace the internal tool list.

        Args:
            tools: New set of tool definitions to search over.
        """
        self._tools = list(tools)

    def search(
        self,
        query: str,
        category: ToolCategory | None = None,
        limit: int = 10,
    ) -> list[ToolSummary]:
        """Search tools matching *query*.

        Args:
            query: Space-separated keywords to match against tool name
                and description.
            category: Optional category filter.
            limit: Maximum number of results.

        Returns:
            List of ToolSummary ordered by relevance (best first).
        """
        tokens = _tokenize(query)
        if not tokens:
            return []

        scored: list[tuple[float, ToolDefinition]] = []

        for tool in self._tools:
            if category is not None and tool.category != category:
                continue
            score = _score_tool(tool, tokens)
            if score > 0:
                scored.append((score, tool))

        # Sort descending by score, then alphabetically by name for stability.
        scored.sort(key=lambda pair: (-pair[0], pair[1].name))

        results: list[ToolSummary] = []
        for _score, tool in scored[:limit]:
            results.append(
                ToolSummary(
                    name=tool.name,
                    description=tool.description,
                    category=tool.category,
                    tier=tool.tier,
                    token_estimate=tool.token_estimate,
                )
            )

        log.debug("tool_search", query=query, category=category, results=len(results))
        return results


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

_SPLIT_RE = re.compile(r"[\s_\-/]+")


def _tokenize(text: str) -> list[str]:
    """Split *text* into lowercase tokens."""
    return [t for t in _SPLIT_RE.split(text.lower()) if t]


def _score_tool(tool: ToolDefinition, tokens: list[str]) -> float:
    """Score a tool against query tokens.

    Name matches are weighted more heavily than description matches.
    Exact substring match in the name gets a bonus.
    """
    name_lower = tool.name.lower()
    desc_lower = tool.description.lower()
    score = 0.0

    for token in tokens:
        if token in name_lower:
            score += 2.0
        if token in desc_lower:
            score += 1.0

    # Bonus for exact name match.
    if name_lower == " ".join(tokens):
        score += 5.0

    return score
