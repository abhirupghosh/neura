"""Agent mesh message HTTP surface."""

from __future__ import annotations

import asyncio
import time
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from neura.agent_orchestrator.pool import get_pool as get_orchestrator_pool
from neura.agent_orchestrator.repositories import TicketClaimRepository
from neura.db.repositories.agent_mesh_message_repo import AgentMeshMessageRepository
from neura.db.repositories.user_repo import UserRepository
from neura.mesh.deps import require_mesh_enabled
from neura.mesh.models import (
    AckRequest,
    AckResponse,
    DndRequest,
    DndResponse,
    InboxResponse,
    MessagesResponse,
    SendMessageRequest,
    SendMessageResponse,
)
from neura.mesh.routing import MeshError
from neura.mesh.service import (
    acknowledge,
    get_preference,
    read_messages,
    send_message,
    set_preference,
    take_inbox,
)
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

agent_mesh_messages_router = APIRouter(
    prefix="/api/agent-mesh",
    tags=["agent-mesh"],
    dependencies=[
        Depends(require_mesh_enabled),
        Depends(rate_limit_dependency),
        Depends(api_auth_dependency),
    ],
)


def _user_id(request: Request) -> str:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(401, "Mesh requires a per-user identity (use a per-user API token)")
    user_id = user.get("id") if isinstance(user, dict) else getattr(user, "id", None)
    if not isinstance(user_id, str) or not user_id:
        raise HTTPException(401, "Authenticated user has no id")
    return user_id


class _LazyClaimsRepo:
    """Resolve the JSONB-codec-enabled orchestrator pool only when ticket-claim fallback runs."""

    def __init__(self, orchestrator_pool: Any = None) -> None:
        self._pool = orchestrator_pool

    async def get_active_for_issue(self, ticket_id: str) -> Any:
        pool = self._pool if self._pool is not None else await get_orchestrator_pool()
        return await TicketClaimRepository(pool).get_active_for_issue(ticket_id)


def _deps(request: Request) -> tuple[Any, Any, Any]:
    ctx = getattr(request.app.state, "ctx", None)
    pool = getattr(ctx, "db_pool", None) if ctx else None
    if pool is None or getattr(pool, "pool", None) is None:
        raise HTTPException(status_code=503, detail="database unavailable")
    repo = AgentMeshMessageRepository(pool)
    users = getattr(ctx, "user_repo", None) or UserRepository(pool)
    claims = getattr(ctx, "claim_repo", None)
    if claims is None:
        claims = _LazyClaimsRepo(getattr(ctx, "orchestrator_pool", None))
    return repo, users, claims


async def _run(awaitable: Any) -> Any:
    try:
        return await awaitable
    except MeshError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc


@agent_mesh_messages_router.post("/messages", response_model=SendMessageResponse, status_code=201)
async def post_message(
    body: SendMessageRequest, request: Request, response: Response
) -> SendMessageResponse:
    repo, users, claims = _deps(request)
    response.status_code = 201
    return await _run(
        send_message(
            repo=repo,
            claims_repo=claims,
            user_repo=users,
            caller_user_id=_user_id(request),
            request=body,
            response=response,
        )
    )


@agent_mesh_messages_router.get("/messages", response_model=MessagesResponse)
async def get_messages(
    request: Request,
    thread_id: UUID | None = None,
    session_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> MessagesResponse:
    repo, _users, _claims = _deps(request)
    _user_id(request)
    return await read_messages(repo=repo, thread_id=thread_id, session_id=session_id, limit=limit)


@agent_mesh_messages_router.get("/messages/{message_id}", response_model=MessagesResponse)
async def get_message(message_id: UUID, request: Request) -> MessagesResponse:
    repo, _users, _claims = _deps(request)
    _user_id(request)
    return await read_messages(repo=repo, message_id=message_id)


@agent_mesh_messages_router.get("/hosts/{host_id}/inbox", response_model=InboxResponse)
async def get_inbox(
    host_id: UUID, request: Request, wait: Annotated[int, Query(ge=0)] = 25
) -> InboxResponse:
    repo, users, _claims = _deps(request)
    caller = _user_id(request)
    host = await repo.get_host(host_id)
    if host is None or host["user_id"] != caller:
        raise HTTPException(status_code=404)
    deadline = time.monotonic() + min(wait, 30)
    while True:
        if await request.is_disconnected():
            return InboxResponse(deliveries=[])
        deliveries = await take_inbox(repo=repo, user_repo=users, host_id=host_id)
        remaining = deadline - time.monotonic()
        if deliveries or remaining <= 0:
            return InboxResponse(deliveries=deliveries)
        await asyncio.sleep(min(1.0, remaining))


@agent_mesh_messages_router.post("/deliveries/ack", response_model=AckResponse)
async def post_ack(body: AckRequest, request: Request) -> AckResponse:
    repo, _users, _claims = _deps(request)
    return await acknowledge(repo=repo, caller_user_id=_user_id(request), acks=body.acks)


@agent_mesh_messages_router.get("/prefs/dnd", response_model=DndResponse)
async def get_dnd(request: Request) -> DndResponse:
    repo, _users, _claims = _deps(request)
    return await get_preference(repo=repo, caller_user_id=_user_id(request))


@agent_mesh_messages_router.put("/prefs/dnd", response_model=DndResponse)
async def put_dnd(body: DndRequest, request: Request) -> DndResponse:
    repo, _users, _claims = _deps(request)
    return await set_preference(repo=repo, caller_user_id=_user_id(request), minutes=body.minutes)
