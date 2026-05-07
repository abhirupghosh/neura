"""Persistent chat API routes."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from neura.agents.chat_agent import ChatAgent
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

chat_router = APIRouter(
    prefix="/api/chats",
    tags=["chats"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


class ConversationResponse(BaseModel):
    id: int
    user_id: str
    project_id: str | None = None
    title: str
    created_at: datetime | str | None = None
    updated_at: datetime | str | None = None


class ConversationMessageResponse(BaseModel):
    id: int
    conversation_id: int
    author_user_id: str | None = None
    role: str
    content: str
    model: str | None = None
    status: str = "complete"
    finish_reason: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    attachments: list[dict[str, Any]] | None = None
    created_at: datetime | str | None = None


class ConversationCreateRequest(BaseModel):
    title: str = "New chat"
    project_id: str | None = None


class ConversationPatchRequest(BaseModel):
    title: str | None = None
    project_id: str | None = None


class ConversationMessageRequest(BaseModel):
    message: str
    model: str = "anthropic/claude-sonnet-4.5"
    reasoning_effort: str = "medium"


def _ctx(request: Request) -> Any:
    return getattr(request.app.state, "ctx", None)


def _repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "conversation_repo", None)
    if not repo:
        raise HTTPException(503, "Conversation repository not available")
    return repo


def _user_id(request: Request) -> str:
    user = getattr(request.state, "user", None)
    user_id = getattr(user, "id", None) or (user.get("id") if isinstance(user, dict) else None)
    if not user_id:
        raise HTTPException(401, "Not authenticated")
    return str(user_id)


async def _require_access(request: Request, conversation_id: int) -> dict:
    conversation = await _repo(request).get(conversation_id)
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    user_id = _user_id(request)
    if conversation.get("user_id") != user_id:
        raise HTTPException(403, "Conversation not accessible")
    return conversation


@chat_router.post("", response_model=ConversationResponse, status_code=201)
async def create_conversation(
    request: Request,
    body: ConversationCreateRequest,
) -> ConversationResponse:
    created = await _repo(request).create(
        user_id=_user_id(request),
        project_id=body.project_id,
        title=body.title,
    )
    return ConversationResponse.model_validate(created)


@chat_router.get("", response_model=list[ConversationResponse])
async def list_conversations(
    request: Request,
    project_id: str | None = None,
    cursor: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(le=100)] = 50,
) -> list[ConversationResponse]:
    repo = _repo(request)
    user_id = _user_id(request)
    if project_id:
        rows = await repo.list_for_project(project_id, cursor=cursor, limit=limit)
        rows = [row for row in rows if row.get("user_id") == user_id]
    else:
        rows = await repo.list_for_user(user_id, cursor=cursor, limit=limit)
    return [ConversationResponse.model_validate(row) for row in rows]


@chat_router.get("/{conversation_id}", response_model=ConversationResponse)
async def get_conversation(request: Request, conversation_id: int) -> ConversationResponse:
    return ConversationResponse.model_validate(await _require_access(request, conversation_id))


@chat_router.get("/{conversation_id}/messages", response_model=list[ConversationMessageResponse])
async def get_conversation_messages(
    request: Request,
    conversation_id: int,
    before_id: int | None = None,
    limit: Annotated[int, Query(le=200)] = 100,
) -> list[ConversationMessageResponse]:
    await _require_access(request, conversation_id)
    rows = await _repo(request).list_messages(conversation_id, limit=limit, before_id=before_id)
    return [ConversationMessageResponse.model_validate(row) for row in rows]


@chat_router.post("/{conversation_id}/messages")
async def send_conversation_message(
    request: Request,
    conversation_id: int,
    body: ConversationMessageRequest,
) -> StreamingResponse:
    await _require_access(request, conversation_id)
    ctx = _ctx(request)
    agent = ChatAgent(
        conversation_repo=_repo(request),
        project_integration_repo=getattr(ctx, "project_integration_repo", None),
        mcp_manager=getattr(ctx, "mcp_manager", None),
    )

    async def _events():
        async for event in agent.run_chat_turn(
            conversation_id=conversation_id,
            user_message=body.message,
            user_id=_user_id(request),
            model=body.model,
            reasoning_effort=body.reasoning_effort,
        ):
            payload = event.model_dump(mode="json")
            yield f"event: {event.type}\ndata: {json.dumps(payload)}\n\n"

    return StreamingResponse(
        _events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@chat_router.patch("/{conversation_id}", response_model=ConversationResponse)
async def patch_conversation(
    request: Request,
    conversation_id: int,
    body: ConversationPatchRequest,
) -> ConversationResponse:
    await _require_access(request, conversation_id)
    repo = _repo(request)
    if body.title is not None:
        await repo.update_title(conversation_id, body.title)
    if "project_id" in body.model_fields_set:
        await repo.update_project_id(conversation_id, body.project_id)
    updated = await repo.get(conversation_id)
    return ConversationResponse.model_validate(updated)


@chat_router.delete("/{conversation_id}", status_code=204)
async def delete_conversation(request: Request, conversation_id: int) -> None:
    conversation = await _require_access(request, conversation_id)
    if conversation.get("user_id") != _user_id(request):
        raise HTTPException(403, "Only the creator can delete this conversation")
    await _repo(request).delete(conversation_id)
