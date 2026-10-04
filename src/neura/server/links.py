"""Public links into the Neura dashboard (workbench MCP tools, digest export)."""

from __future__ import annotations

from neura.config import get_settings


def transcript_page_url(session_id: str, *, agent: bool = False) -> str:
    """A session's transcript page; ``agent=True`` for a subagent (child) session."""
    base = (get_settings().APP_PUBLIC_BASE_URL or "https://neura.abhirupghosh.com").rstrip("/")
    path = f"/transcripts/agents/{session_id}" if agent else f"/transcripts/{session_id}"
    return f"{base}{path}"
