"""Agent mesh message HTTP surface. Routes land in later slices."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from neura.mesh.deps import require_mesh_enabled
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

agent_mesh_messages_router = APIRouter(
    prefix="/api/agent-mesh",
    tags=["agent-mesh"],
    dependencies=[
        Depends(rate_limit_dependency),
        Depends(api_auth_dependency),
        Depends(require_mesh_enabled),
    ],
)
