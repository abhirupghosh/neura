"""Parallel.ai web-search chat tool descriptors.

Exposes a single ``web_search`` tool to the chat agent, backed by
:class:`neura.parallel.client.ParallelClient`. The schema is intentionally
narrow — a query plus a coarse ``depth`` knob — so the model spends fewer
tokens reasoning about the surface area.
"""

from __future__ import annotations

from typing import Any

from neura.parallel.client import DEFAULT_DEPTH, ParallelClient


def build_parallel_tools(client: ParallelClient) -> list[dict[str, Any]]:
    """Return chat tool definitions bound to a ParallelClient.

    Each entry is ``{"name", "description", "parameters", "invoke"}`` — the
    same shape the toolset selector consumes when wrapping into
    ``ToolDescriptor``.
    """

    async def _search(args: dict[str, Any]) -> dict[str, Any]:
        depth = str(args.get("depth") or DEFAULT_DEPTH)
        return await client.search(
            query=str(args.get("query", "")),
            depth=depth,
            max_results=int(args.get("max_results", 5)),
        )

    return [
        {
            "name": "web_search",
            "description": (
                "Search the live internet for current, real-time information "
                "and return ranked results with source url, title, publish "
                "date, and text excerpts. Use this for anything outside the "
                "connected workspaces — recent news, current facts, docs, "
                "prices, people, or events — especially when freshness "
                "matters or you are unsure of the latest answer. Choose "
                "'depth': 'quick' for a fast single-pass lookup (default, "
                "low latency), or 'deep' for a slower agentic pass that reads "
                "more sources when the question is open-ended or freshness "
                "and coverage are critical. Always cite the returned urls."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": (
                            "Natural-language search objective or question, "
                            "e.g. 'latest stable Python release version'."
                        ),
                    },
                    "depth": {
                        "type": "string",
                        "enum": ["quick", "deep"],
                        "description": (
                            "Search depth. 'quick' = fast single pass "
                            "(default). 'deep' = slower agentic pass over more "
                            "sources for open-ended or freshness-critical "
                            "questions."
                        ),
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Max results to return (1-10, default 5).",
                    },
                },
                "required": ["query"],
            },
            "invoke": _search,
        },
    ]


__all__ = ["build_parallel_tools"]
