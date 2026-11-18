"""Hosted review MCP for coding agents (``/mcp/reviews``, neura-review LIVE-CONTRACT A6.3).

Reads reviews, verdicts, findings and threads through the Reviews UI backend, and acts on
findings inside Neura only. Personal API tokens only; nothing here writes to GitHub.
"""

from __future__ import annotations

from neura.reviews_mcp.server import register_reviews_mcp

__all__ = ["register_reviews_mcp"]
