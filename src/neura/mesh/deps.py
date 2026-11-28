"""Feature gate for the agent mesh HTTP surface."""

from __future__ import annotations

from fastapi import HTTPException

from neura.config import get_settings


def require_mesh_enabled() -> None:
    if not get_settings().AGENT_MESH_ENABLED:
        raise HTTPException(status_code=404)
