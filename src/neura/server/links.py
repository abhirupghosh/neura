"""Public links into the Neura dashboard, built in one place.

The workbench MCP tools hand these links to agents, and the digest export
feed hands them to the knowledge base as ``source_url`` citations. The two
must always point at the same page, so neither builds the host or the path
itself.
"""

from __future__ import annotations

from neura.config import get_settings

#: Used when ``APP_PUBLIC_BASE_URL`` is unset.
DEFAULT_APP_PUBLIC_BASE_URL = "https://neura.abhirupghosh.com"


def app_public_base_url() -> str:
    """The dashboard origin, without a trailing slash."""
    return (get_settings().APP_PUBLIC_BASE_URL or DEFAULT_APP_PUBLIC_BASE_URL).rstrip("/")


def transcript_page_url(session_id: str, *, agent: bool = False) -> str:
    """A session's transcript page; ``agent=True`` for a subagent (child) session."""
    path = f"/transcripts/agents/{session_id}" if agent else f"/transcripts/{session_id}"
    return f"{app_public_base_url()}{path}"
