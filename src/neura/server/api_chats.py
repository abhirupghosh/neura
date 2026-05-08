"""Persistent chat API routes."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from neura.agents.chat_agent import ChatAgent
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import require_project_role_for_request

DEFAULT_CHAT_MODEL = "anthropic/claude-sonnet-4.5"
DEFAULT_REASONING_EFFORT = "medium"
log = structlog.get_logger(__name__)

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


class AttachmentRequest(BaseModel):
    artifact_id: int


class ConversationMessageRequest(BaseModel):
    message: str
    model: str | None = None
    reasoning_effort: str | None = None
    attachments: list[AttachmentRequest] | None = None


class ChatDefaultsResponse(BaseModel):
    default_model: str
    default_reasoning_effort: str


def _ctx(request: Request) -> Any:
    return getattr(request.app.state, "ctx", None)


def _repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "conversation_repo", None)
    if not repo:
        raise HTTPException(503, "Conversation repository not available")
    return repo


def _user_repo(request: Request) -> Any | None:
    return getattr(_ctx(request), "user_repo", None)


def _user_id(request: Request) -> str:
    user = getattr(request.state, "user", None)
    user_id = getattr(user, "id", None) or (user.get("id") if isinstance(user, dict) else None)
    if not user_id:
        raise HTTPException(401, "Not authenticated")
    return str(user_id)


async def _resolve_model_reasoning(
    request: Request,
    user_id: str,
    body: ConversationMessageRequest,
) -> tuple[str, str]:
    repo = _user_repo(request)
    prefs: dict[str, Any] = {}
    if repo:
        try:
            prefs = await repo.get_model_reasoning_prefs(user_id)
        except Exception:
            log.warning("chat.model_reasoning_prefs_load_failed", user_id=user_id, exc_info=True)
    reasoning_by_model = prefs.get("reasoning_by_model", {})
    if not isinstance(reasoning_by_model, dict):
        reasoning_by_model = {}

    model = body.model or prefs.get("default_model") or DEFAULT_CHAT_MODEL
    reasoning_effort = (
        body.reasoning_effort or reasoning_by_model.get(model) or DEFAULT_REASONING_EFFORT
    )

    if repo and (body.model is not None or body.reasoning_effort is not None):
        reasoning_by_model[model] = reasoning_effort
        try:
            await repo.set_model_reasoning_prefs(
                user_id,
                {
                    **prefs,
                    "default_model": model,
                    "reasoning_by_model": reasoning_by_model,
                },
            )
        except Exception:
            log.warning("chat.model_reasoning_prefs_save_failed", user_id=user_id, exc_info=True)

    return str(model), str(reasoning_effort)


async def _require_access(request: Request, conversation_id: int) -> dict:
    conversation = await _repo(request).get(conversation_id)
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    user_id = _user_id(request)
    if conversation.get("project_id") is None and conversation.get("user_id") != user_id:
        raise HTTPException(403, "Conversation not accessible")
    if conversation.get("project_id") is not None:
        await require_project_role_for_request(
            request,
            str(conversation["project_id"]),
            "viewer",
            not_found_on_denied=True,
        )
    return conversation


async def _require_conversation_role(
    request: Request,
    conversation: dict,
    min_role: str,
) -> None:
    project_id = conversation.get("project_id")
    if project_id is not None:
        await require_project_role_for_request(
            request,
            str(project_id),
            min_role,  # type: ignore[arg-type]
            not_found_on_denied=True,
        )


async def _validate_attachments(
    request: Request,
    conversation: dict,
    user_id: str,
    attachments: list[AttachmentRequest] | None,
) -> list[dict[str, Any]] | None:
    if not attachments:
        return None
    artifact_repo = getattr(_ctx(request), "artifact_repo", None)
    if not artifact_repo:
        raise HTTPException(503, "Artifact repository not available")

    normalized: list[dict[str, Any]] = []
    conversation_project_id = conversation.get("project_id")
    for attachment in attachments:
        artifact = await artifact_repo.get(attachment.artifact_id)
        if not artifact:
            raise HTTPException(404, "Artifact not found")
        if artifact.get("scope") == "user":
            if artifact.get("owner_user_id") != user_id:
                raise HTTPException(404, "Artifact not found")
        else:
            artifact_project_id = str(artifact.get("project_id"))
            await require_project_role_for_request(
                request,
                artifact_project_id,
                "viewer",
                not_found_on_denied=True,
            )
            if conversation_project_id and artifact_project_id != str(conversation_project_id):
                raise HTTPException(400, "Artifact belongs to a different project")
        metadata = artifact.get("metadata") or {}
        normalized.append(
            {
                "artifact_id": int(artifact["id"]),
                "kind": artifact["kind"],
                "name": artifact["name"],
                "size_bytes": metadata.get("size_bytes"),
            }
        )
    return normalized


@chat_router.post("", response_model=ConversationResponse, status_code=201)
async def create_conversation(
    request: Request,
    body: ConversationCreateRequest,
) -> ConversationResponse:
    if body.project_id:
        await require_project_role_for_request(
            request,
            body.project_id,
            "editor",
            not_found_on_denied=True,
        )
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
    personal_only: bool = False,
    cursor: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(le=100)] = 50,
) -> list[ConversationResponse]:
    repo = _repo(request)
    if project_id:
        await require_project_role_for_request(
            request,
            project_id,
            "viewer",
            not_found_on_denied=True,
        )
    if project_id:
        rows = await repo.list_for_project(project_id, cursor=cursor, limit=limit)
    elif personal_only:
        rows = await repo.list_personal_for_user(_user_id(request), cursor=cursor, limit=limit)
    else:
        rows = await repo.list_for_user(_user_id(request), cursor=cursor, limit=limit)
    return [ConversationResponse.model_validate(row) for row in rows]


@chat_router.get("/defaults", response_model=ChatDefaultsResponse)
async def get_chat_defaults(request: Request) -> ChatDefaultsResponse:
    model = DEFAULT_CHAT_MODEL
    reasoning_effort = DEFAULT_REASONING_EFFORT
    repo = _user_repo(request)
    user_id = _user_id(request)
    if repo:
        try:
            prefs = await repo.get_model_reasoning_prefs(user_id)
        except Exception:
            log.warning("chat.model_reasoning_prefs_load_failed", user_id=user_id, exc_info=True)
        else:
            saved_model = prefs.get("default_model")
            reasoning_by_model = prefs.get("reasoning_by_model", {})
            if not isinstance(reasoning_by_model, dict):
                reasoning_by_model = {}
            if saved_model:
                model = str(saved_model)
                reasoning_effort = str(reasoning_by_model.get(model) or DEFAULT_REASONING_EFFORT)

    return ChatDefaultsResponse(
        default_model=model,
        default_reasoning_effort=reasoning_effort,
    )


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
    conversation = await _require_access(request, conversation_id)
    await _require_conversation_role(request, conversation, "editor")
    ctx = _ctx(request)
    user_id = _user_id(request)
    attachments = await _validate_attachments(request, conversation, user_id, body.attachments)
    model, reasoning_effort = await _resolve_model_reasoning(request, user_id, body)
    agent = ChatAgent(
        conversation_repo=_repo(request),
        project_integration_repo=getattr(ctx, "project_integration_repo", None),
        artifact_repo=getattr(ctx, "artifact_repo", None),
        mcp_manager=getattr(ctx, "mcp_manager", None),
    )

    async def _events():
        async for event in agent.run_chat_turn(
            conversation_id=conversation_id,
            user_message=body.message,
            user_id=user_id,
            model=model,
            reasoning_effort=reasoning_effort,
            attachments=attachments,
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
    conversation = await _require_access(request, conversation_id)
    await _require_conversation_role(request, conversation, "editor")
    if body.project_id is not None:
        await require_project_role_for_request(
            request,
            body.project_id,
            "editor",
            not_found_on_denied=True,
        )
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
        project_id = conversation.get("project_id")
        if project_id is None:
            raise HTTPException(403, "Only the creator can delete this conversation")
        await require_project_role_for_request(
            request,
            str(project_id),
            "owner",
            not_found_on_denied=True,
        )
    await _repo(request).delete(conversation_id)
