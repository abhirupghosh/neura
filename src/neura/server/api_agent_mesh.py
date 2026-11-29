"""Agent mesh HTTP surface. Host report and session directory."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from neura.db.repositories.agent_mesh_message_repo import AgentMeshMessageRepository
from neura.db.repositories.agent_mesh_repo import AgentMeshRepository
from neura.db.repositories.user_repo import UserRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.mesh.deps import require_mesh_enabled
from neura.mesh.models import (
    HostReportRequest,
    HostReportResponse,
    ReportedSessionId,
    SessionsResponse,
    State,
    Tool,
)
from neura.mesh.registry import list_directory
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

agent_mesh_router = APIRouter(
    prefix="/api/agent-mesh",
    tags=["agent-mesh"],
    dependencies=[
        Depends(require_mesh_enabled),
        Depends(rate_limit_dependency),
        Depends(api_auth_dependency),
    ],
)

POLL_AFTER_SECONDS = 10


def _user_id(request: Request) -> str:
    """Caller id, same shape as telemetry: the user row, or 401 without one."""
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(
            401, "Agent mesh requires a per-user identity (use a per-user API token)"
        )
    user_id = user.get("id") if isinstance(user, dict) else getattr(user, "id", None)
    if not isinstance(user_id, str) or not user_id:
        raise HTTPException(401, "Authenticated user has no id")
    return user_id


def _pool(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    pool = getattr(ctx, "db_pool", None) if ctx else None
    if pool is None or getattr(pool, "pool", None) is None:
        raise HTTPException(status_code=503, detail="database unavailable")
    return pool


def _tenant_id(request: Request) -> str:
    return getattr(request.state, "tenant_id", None) or DEFAULT_TENANT_ID


@agent_mesh_router.post("/hosts/report")
async def report_host(body: HostReportRequest, request: Request) -> HostReportResponse:
    host, sessions = await AgentMeshRepository(_pool(request)).report_host(
        user_id=_user_id(request),
        report=body,
        tenant_id=_tenant_id(request),
    )
    return HostReportResponse(
        host_id=host["id"],
        sessions=[
            ReportedSessionId(
                tool=row["tool"],
                external_session_id=row["external_session_id"],
                session_id=row["id"],
            )
            for row in sessions
        ],
        poll_after_seconds=POLL_AFTER_SECONDS,
    )


@agent_mesh_router.get("/sessions")
async def list_sessions(
    request: Request,
    ticket_id: Annotated[str | None, Query()] = None,
    repo: Annotated[str | None, Query()] = None,
    user_id: Annotated[str | None, Query()] = None,
    tool: Annotated[Tool | None, Query()] = None,
    state: Annotated[State | None, Query()] = None,
    include_gone: Annotated[bool, Query()] = False,
) -> SessionsResponse:
    pool = _pool(request)
    _user_id(request)
    return await list_directory(
        AgentMeshRepository(pool),
        UserRepository(pool),
        AgentMeshMessageRepository(pool),
        ticket_id=ticket_id,
        repo=repo,
        user_id=user_id,
        tool=tool,
        state=state,
        include_gone=include_gone,
        tenant_id=_tenant_id(request),
    )
