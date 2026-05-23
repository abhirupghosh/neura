"""REST API router for the Neura frontend dashboard.

Provides CRUD endpoints for tasks, sessions, tools, skills, memory,
repository config, MCP server status, and SSE session streaming.

All /api/ routes are protected by bearer-token authentication and
per-token rate limiting via :func:`rate_limit_dependency`.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncGenerator, Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from neura.server.api_admin_orchestration import admin_orchestration_router
from neura.server.api_admin_purge import admin_purge_router
from neura.server.api_auth import rate_limit_dependency
from neura.server.api_entities import entity_router

logger = structlog.get_logger(__name__)

api_router = APIRouter(
    prefix="/api",
    tags=["api"],
    dependencies=[Depends(rate_limit_dependency)],
)


# ---------------------------------------------------------------------------
# Pydantic response / request models
# ---------------------------------------------------------------------------


# The canonical task models live in ``neura.server.models.tasks`` and are
# re-exported here (with explicit ``as`` aliases so ruff treats them as
# public names) so callers that import them from ``neura.server.api`` —
# the legacy import path used before the PR 1 split — keep working.
# PR 2 retires the in-memory ``_LegacyTask*`` shapes below along with
# the global ``/api/tasks`` placeholder routes
# (see docs/designs/tasks-linear-sync-stacked-prs.md).
from neura.server.models.tasks import (  # noqa: E402, F401
    TaskCreateRequest,
    TaskCreateResponse,
    TaskListResponse,
    TaskResponse,
)

# Re-export the canonical task models so the legacy ``neura.server.api``
# import path keeps working. PR 2 retires the placeholder routes below
# and these re-exports go away (the canonical home is
# ``neura.server.models.tasks``).
__all__ = [
    "TaskCreateRequest",
    "TaskCreateResponse",
    "TaskListResponse",
    "TaskResponse",
]


class _LegacyTaskCreateRequest(BaseModel):
    """Legacy in-memory POST /api/tasks body — preserved until PR 2."""

    title: str
    description: str = ""
    assigned_to: str = ""


class _LegacyTaskResponse(BaseModel):
    """Legacy in-memory task — preserved until PR 2 retires the route."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    description: str = ""
    assigned_to: str = ""
    status: str = "pending"
    result: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class _LegacyTaskCreateResponse(BaseModel):
    """Legacy create response — preserved until PR 2."""

    id: str
    status: str = "created"


class _LegacyTaskListResponse(BaseModel):
    """Legacy list response (``tasks``/``count``) — preserved until PR 2."""

    tasks: list[_LegacyTaskResponse]
    count: int


class SessionResponse(BaseModel):
    """A single agent session."""

    model_config = ConfigDict(from_attributes=True)

    session_id: str
    agent_name: str
    status: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SessionListResponse(BaseModel):
    """List of sessions."""

    sessions: list[SessionResponse]
    count: int


class ActionResponse(BaseModel):
    """A single action within a session."""

    model_config = ConfigDict(from_attributes=True)

    action_id: str
    session_id: str
    action_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ToolResponse(BaseModel):
    """A single tool definition."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    description: str = ""
    command_template: str | None = None
    function_ref: str | None = None
    category: str = "general"


class ToolListResponse(BaseModel):
    """List of available tools."""

    tools: list[ToolResponse]
    count: int


class SkillResponse(BaseModel):
    """A single skill definition."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    description: str = ""
    version: str = "1.0.0"


class SkillListResponse(BaseModel):
    """List of available skills."""

    skills: list[SkillResponse]
    count: int


class MemoryEntry(BaseModel):
    """A single memory entry."""

    model_config = ConfigDict(from_attributes=True)

    key: str
    value: str
    namespace: str = "default"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class MemoryResponse(BaseModel):
    """Response for memory read operations."""

    entries: list[MemoryEntry]
    count: int


class MemoryWriteRequest(BaseModel):
    """Request body for writing a memory entry."""

    key: str
    value: str
    namespace: str = "default"


class RepoConfigResponse(BaseModel):
    """Repository configuration."""

    model_config = ConfigDict(from_attributes=True)

    owner: str
    name: str
    full_name: str = ""
    default_branch: str = "main"
    agent_config: dict[str, Any] = Field(default_factory=dict)


class RepoConfigUpdateRequest(BaseModel):
    """Request body for updating repository configuration."""

    default_branch: str | None = None
    agent_config: dict[str, Any] | None = None


class MCPServerStatusResponse(BaseModel):
    """MCP server status entry."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    status: str = "unknown"
    url: str = ""
    last_seen: datetime | None = None
    tools_count: int = 0


class MCPServerListResponse(BaseModel):
    """List of MCP server statuses."""

    servers: list[MCPServerStatusResponse]
    count: int


# ---------------------------------------------------------------------------
# CLI session models (NEURA-359)
# ---------------------------------------------------------------------------


class CLISessionCreateRequest(BaseModel):
    """Request body for creating a new CLI agent session."""

    prompt: str
    tool: str = "claude"
    name: str = ""
    base_branch: str = "main"


class CLISessionResumeRequest(BaseModel):
    """Request body for resuming a CLI agent session."""

    prompt: str


class CLISessionResponse(BaseModel):
    """A single CLI agent session."""

    session_id: str
    tool: str
    name: str
    status: str
    branch: str
    base_branch: str
    base_commit: str
    worktree_path: str
    agent_session_id: str | None = None
    exit_code: int | None = None
    total_cost_usd: float | None = None
    duration_ms: int | None = None
    created_at: float


class CLISessionListResponse(BaseModel):
    """List of CLI agent sessions."""

    sessions: list[CLISessionResponse]
    count: int


# ---------------------------------------------------------------------------
# In-memory stores (will be replaced by Redis / DB in production)
# TODO(SAI): Replace with DB/Redis-backed implementations before
# production deployment to support multi-instance scaling.
# ---------------------------------------------------------------------------

_tasks: dict[str, _LegacyTaskResponse] = {}
_sessions: dict[str, SessionResponse] = {}
_actions: dict[str, list[ActionResponse]] = {}  # session_id -> actions
_memory: dict[str, dict[str, MemoryEntry]] = {}  # namespace -> {key -> entry}
_repo_configs: dict[str, RepoConfigResponse] = {}  # "owner/name" -> config
_mcp_servers: dict[str, MCPServerStatusResponse] = {}


# ---------------------------------------------------------------------------
# Task endpoints
# ---------------------------------------------------------------------------


@api_router.post("/tasks", response_model=_LegacyTaskCreateResponse, status_code=201)
async def create_task(body: _LegacyTaskCreateRequest) -> _LegacyTaskCreateResponse:
    """Create a new task.

    Returns the task ID and status.
    """
    import uuid

    task_id = uuid.uuid4().hex[:12]
    now = datetime.now(UTC)
    task = _LegacyTaskResponse(
        id=task_id,
        title=body.title,
        description=body.description,
        assigned_to=body.assigned_to,
        status="pending",
        created_at=now,
        updated_at=now,
    )
    _tasks[task_id] = task
    logger.info("api.task_created", task_id=task_id, title=body.title)
    return _LegacyTaskCreateResponse(id=task_id, status="created")


@api_router.get("/tasks", response_model=_LegacyTaskListResponse)
async def list_tasks(
    status: str | None = Query(default=None),
) -> _LegacyTaskListResponse:
    """List all tasks, optionally filtered by status."""
    tasks = list(_tasks.values())
    if status is not None:
        tasks = [t for t in tasks if t.status == status]
    return _LegacyTaskListResponse(tasks=tasks, count=len(tasks))


# ---------------------------------------------------------------------------
# Session endpoints
# ---------------------------------------------------------------------------


@api_router.get("/sessions", response_model=SessionListResponse)
async def list_sessions() -> SessionListResponse:
    """List all agent sessions."""
    sessions = list(_sessions.values())
    return SessionListResponse(sessions=sessions, count=len(sessions))


@api_router.get(
    "/sessions/{session_id}/actions",
    response_model=list[ActionResponse],
)
async def list_session_actions(session_id: str) -> list[ActionResponse]:
    """List all actions for a given session."""
    actions = _actions.get(session_id, [])
    return actions


# ---------------------------------------------------------------------------
# SSE streaming endpoint (NEURA-309)
# ---------------------------------------------------------------------------


@api_router.get("/sessions/{session_id}/stream")
async def stream_session(session_id: str) -> StreamingResponse:
    """Stream real-time events for a session via Server-Sent Events.

    Connects to the Redis pub/sub channel ``stream:{session_id}`` and
    relays messages to the client as SSE frames.  Sends a heartbeat
    every 15 seconds when idle.
    """
    from redis.asyncio import Redis

    from neura.config import get_settings
    from neura.server.sse import create_sse_stream

    settings = get_settings()
    from neura.redis_keys import stream_key as _stream_key

    channel = _stream_key(session_id)

    async def _sse_with_cleanup() -> AsyncGenerator[str, None]:
        redis = Redis.from_url(settings.REDIS_URL)
        try:
            async for event in create_sse_stream(redis, channel):
                yield event
        finally:
            await redis.aclose()

    return StreamingResponse(
        _sse_with_cleanup(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------------------
# Tool endpoints
# ---------------------------------------------------------------------------


@api_router.get("/tools", response_model=ToolListResponse)
async def list_tools(
    request: Request,
    category: str | None = Query(default=None),
) -> ToolListResponse:
    """List all registered tools, optionally filtered by category."""
    # Use the application-level tool registry from AppContext when available,
    # rather than creating a new empty ToolRegistry on every request.
    tool_defs: list = []
    ctx = getattr(request.app.state, "ctx", None)
    if ctx is not None and ctx.tool_executor is not None:
        registry = ctx.tool_executor._registry
        tool_defs = registry.list_all()
    elif ctx is not None and hasattr(ctx, "tool_registry") and ctx.tool_registry is not None:
        tool_defs = ctx.tool_registry.list_all()

    tools = [
        ToolResponse(
            name=td.name,
            description=td.description,
            command_template=getattr(td, "command_template", None),
            function_ref=getattr(td, "function_ref", None),
        )
        for td in tool_defs
    ]
    if category is not None:
        tools = [t for t in tools if t.category == category]
    return ToolListResponse(tools=tools, count=len(tools))


# ---------------------------------------------------------------------------
# Skill endpoints
# ---------------------------------------------------------------------------


@api_router.get("/skills", response_model=SkillListResponse)
async def list_skills() -> SkillListResponse:
    """List all available skills.

    Returns an empty list until skill definitions are registered.
    """
    # Placeholder — skill registry will be wired here.
    skills: list[SkillResponse] = []
    return SkillListResponse(skills=skills, count=len(skills))


# ---------------------------------------------------------------------------
# Memory endpoints
# ---------------------------------------------------------------------------


@api_router.get("/memory", response_model=MemoryResponse)
async def read_memory(
    namespace: str = Query(default="default"),
    key: str | None = Query(default=None),
) -> MemoryResponse:
    """Read memory entries from a namespace, optionally filtered by key."""
    ns_store = _memory.get(namespace, {})
    if key is not None:
        entry = ns_store.get(key)
        entries = [entry] if entry else []
    else:
        entries = list(ns_store.values())
    return MemoryResponse(entries=entries, count=len(entries))


@api_router.post("/memory", response_model=MemoryEntry, status_code=201)
async def write_memory(body: MemoryWriteRequest) -> MemoryEntry:
    """Write a memory entry to the specified namespace."""
    now = datetime.now(UTC)
    entry = MemoryEntry(
        key=body.key,
        value=body.value,
        namespace=body.namespace,
        created_at=now,
    )
    if body.namespace not in _memory:
        _memory[body.namespace] = {}
    _memory[body.namespace][body.key] = entry
    logger.info("api.memory_written", namespace=body.namespace, key=body.key)
    return entry


@api_router.delete("/memory", status_code=204)
async def delete_memory(
    namespace: str = Query(default="default"),
    key: str = Query(...),
) -> None:
    """Delete a memory entry from the specified namespace."""
    ns_store = _memory.get(namespace)
    if ns_store is None or key not in ns_store:
        raise HTTPException(status_code=404, detail="Memory entry not found")
    del ns_store[key]
    if not ns_store:
        del _memory[namespace]
    logger.info("api.memory_deleted", namespace=namespace, key=key)


# ---------------------------------------------------------------------------
# Chat endpoints (frontend playground)
# ---------------------------------------------------------------------------


class ChatMessageRequest(BaseModel):
    """Request body for sending a chat message."""

    message: str
    session_id: str | None = None


class ChatMessageResponse(BaseModel):
    """Stored chat message."""

    id: str
    session_id: str
    role: str  # "user" or "assistant"
    content: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: str = "chat"


class ChatSessionResponse(BaseModel):
    """A chat session for the playground."""

    session_id: str
    title: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    message_count: int = 0
    source: str = "chat"


_chat_sessions: dict[str, ChatSessionResponse] = {}
_chat_messages: dict[str, list[ChatMessageResponse]] = {}  # session_id -> messages


def _get_conversation_repo_from_request(request: Request) -> Any | None:
    ctx = getattr(request.app.state, "ctx", None)
    return getattr(ctx, "conversation_repo", None) if ctx else None


def _get_request_user_id(request: Request) -> str | None:
    user = getattr(request.state, "user", None)
    return getattr(user, "id", None) or (user.get("id") if isinstance(user, dict) else None)


def _build_chat_prompt(session_id: str, user_message: str) -> str:
    """Build a prompt that includes conversation history for multi-turn context.

    Note: The current user message has already been appended to
    ``_chat_messages[session_id]`` before this function is called, so the
    history already contains it.  We therefore iterate the history (which
    includes the latest user message) without appending ``user_message``
    again — avoiding the duplicate-message bug.
    """
    history = _chat_messages.get(session_id, [])
    if not history:
        return user_message

    # Include up to the last 20 messages for context (to avoid token overflow)
    recent = history[-20:]
    parts: list[str] = ["Below is the conversation so far. Reply to the latest user message.\n"]
    for msg in recent:
        role = "User" if msg.role == "user" else "Assistant"
        parts.append(f"[{role}]: {msg.content}")
    return "\n\n".join(parts)


async def _run_agent_for_chat(
    session_id: str,
    user_message: str,
    *,
    user_id: str | None = None,
    conversation_id: int | None = None,
    usage_repo: Any | None = None,
) -> tuple[str, str | None, str | None]:
    """Run the real Neura agent and return the response text.

    Uses the same code path as the Slack mention flow:
    AgentLifecycleManager -> ClaudeAgentSDKBackend -> OpenRouter.

    Includes prior conversation history so the agent has multi-turn context.
    Also publishes SSE events to Redis for any stream subscribers.
    """
    from pathlib import Path

    from redis.asyncio import Redis

    from neura.agents.lifecycle import AgentLifecycleManager
    from neura.agents.registry import AgentRegistry
    from neura.config import get_settings
    from neura.llm_usage import LLMUsage
    from neura.observability.langfuse import (
        end_langfuse_observation,
        get_langfuse_client,
        observation_ids,
        start_langfuse_observation,
        update_langfuse_observation,
    )
    from neura.server.chat_renderer import ChatStreamRenderer

    settings = get_settings()
    redis = Redis.from_url(settings.REDIS_URL)
    from neura.redis_keys import stream_key as _stream_key

    channel = _stream_key(session_id)
    observation: Any | None = None

    try:
        # Ensure agents are loaded
        registry = AgentRegistry()
        if not registry.list_agents():
            agents_dir = Path(__file__).resolve().parent.parent.parent.parent / "agents"
            if agents_dir.is_dir():
                registry.load_from_directory(agents_dir)

        renderer = ChatStreamRenderer(redis, channel)
        manager = AgentLifecycleManager(registry)

        work_dir = Path("/tmp/neura-work")
        work_dir.mkdir(parents=True, exist_ok=True)

        # Build prompt with conversation history
        prompt = _build_chat_prompt(session_id, user_message)
        observation = start_langfuse_observation(
            get_langfuse_client(),
            name="neura.legacy_chat.turn",
            as_type="span",
            input={"message": user_message, "prompt": prompt},
            metadata={
                "session_id": session_id,
                "user_id": user_id,
                "conversation_id": conversation_id,
                "source": "legacy_chat",
            },
        )
        trace_id, observation_id = observation_ids(observation)

        async def _record_openrouter_usage(payload: dict[str, Any]) -> None:
            usage = LLMUsage.from_openrouter_response(payload)
            if usage is None or usage_repo is None or user_id is None:
                return
            await usage_repo.record_event(
                user_id=user_id,
                project_id=None,
                conversation_id=conversation_id,
                message_id=None,
                provider=usage.provider,
                source="legacy_chat",
                model=usage.model or settings.DEFAULT_AGENT_MODEL,
                usage=usage,
                metadata={"session_id": session_id},
            )

        extra: dict[str, object] = {}
        if usage_repo is not None and user_id is not None:
            extra["openrouter_usage_callback"] = _record_openrouter_usage

        _agent_id, result = await manager.spawn_streaming(
            "neura",
            prompt,
            work_dir,
            renderer,
            **extra,
        )

        reply = result.output or result.error or "No response from agent."
        update_langfuse_observation(
            observation,
            output={
                "output": result.output,
                "error": result.error,
                "exit_code": result.exit_code,
                "backend": result.backend,
            },
            level="ERROR" if not result.success else None,
            status_message=result.error if not result.success else None,
        )
        end_langfuse_observation(observation)
        return reply, trace_id, observation_id

    except Exception as exc:
        logger.error("api.chat_agent_error", error=str(exc), session_id=session_id)
        update_langfuse_observation(
            observation,
            level="ERROR",
            status_message=str(exc),
            output={"error": str(exc)},
        )
        end_langfuse_observation(observation)
        # Notify SSE subscribers of the error
        import json

        await redis.publish(channel, json.dumps({"_event": "error", "message": str(exc)}))
        return f"Error: {exc}", None, None
    finally:
        await redis.aclose()


class ChatSendResponse(BaseModel):
    """Response from sending a chat message."""

    session_id: str
    message: ChatMessageResponse | None = None


@api_router.post("/chat", response_model=ChatSendResponse, status_code=201)
async def send_chat_message(request: Request, body: ChatMessageRequest) -> ChatSendResponse:
    """Send a message to the chat playground.

    Stores the user message and runs the Neura agent to generate a
    response.  Also publishes SSE events to Redis for stream subscribers.
    """
    import uuid

    session_id = body.session_id or uuid.uuid4().hex[:12]
    now = datetime.now(UTC)
    repo = _get_conversation_repo_from_request(request)
    ctx = getattr(request.app.state, "ctx", None)
    user_id = _get_request_user_id(request)

    if repo and user_id:
        conversation = await repo.get_by_legacy_session_id(session_id)
        if not conversation:
            title = body.message[:50] + ("..." if len(body.message) > 50 else "")
            conversation = await repo.create(
                user_id=user_id,
                project_id=None,
                title=title,
                legacy_session_id=session_id,
            )
        conversation_id = int(conversation["id"])
        await repo.append_message(
            conversation_id=conversation_id,
            role="user",
            content=body.message,
            author_user_id=user_id,
        )

        logger.info("api.chat_message", session_id=session_id)
        persisted_messages = await repo.list_messages(conversation_id)
        _chat_messages[session_id] = [
            ChatMessageResponse(
                id=str(row["id"]),
                session_id=session_id,
                role=row["role"],
                content=row["content"],
                timestamp=row.get("created_at") or datetime.now(UTC),
            )
            for row in persisted_messages
        ]
        agent_reply = await _run_agent_for_chat(
            session_id,
            body.message,
            user_id=user_id,
            conversation_id=conversation_id,
            usage_repo=getattr(ctx, "llm_usage_repo", None) if ctx else None,
        )
        if isinstance(agent_reply, tuple):
            reply, langfuse_trace_id, langfuse_observation_id = agent_reply
        else:
            reply = str(agent_reply)
            langfuse_trace_id = None
            langfuse_observation_id = None
        assistant_kwargs: dict[str, Any] = {
            "conversation_id": conversation_id,
            "role": "assistant",
            "content": reply,
            "model": "legacy-neura-agent",
        }
        if langfuse_trace_id or langfuse_observation_id:
            assistant_kwargs["langfuse_trace_id"] = langfuse_trace_id
            assistant_kwargs["langfuse_observation_id"] = langfuse_observation_id
        assistant_msg = await repo.append_message(**assistant_kwargs)
        _chat_messages[session_id].append(
            ChatMessageResponse(
                id=str(assistant_msg["id"]),
                session_id=session_id,
                role="assistant",
                content=reply,
                timestamp=assistant_msg.get("created_at") or datetime.now(UTC),
            )
        )
        return ChatSendResponse(
            session_id=session_id,
            message=ChatMessageResponse(
                id=str(assistant_msg["id"]),
                session_id=session_id,
                role="assistant",
                content=reply,
                timestamp=assistant_msg.get("created_at") or datetime.now(UTC),
            ),
        )

    # Create session if new
    if session_id not in _chat_sessions:
        title = body.message[:50] + ("..." if len(body.message) > 50 else "")
        _chat_sessions[session_id] = ChatSessionResponse(
            session_id=session_id,
            title=title,
            created_at=now,
        )
        _chat_messages[session_id] = []

    # Store user message
    user_msg = ChatMessageResponse(
        id=uuid.uuid4().hex[:12],
        session_id=session_id,
        role="user",
        content=body.message,
        timestamp=now,
    )
    _chat_messages[session_id].append(user_msg)
    _chat_sessions[session_id].message_count = len(_chat_messages[session_id])

    logger.info("api.chat_message", session_id=session_id)

    # Run the real agent (same path as Slack mentions)
    agent_reply = await _run_agent_for_chat(
        session_id,
        body.message,
        user_id=user_id,
        usage_repo=getattr(ctx, "llm_usage_repo", None) if ctx else None,
    )
    reply = agent_reply[0] if isinstance(agent_reply, tuple) else str(agent_reply)

    assistant_msg = ChatMessageResponse(
        id=uuid.uuid4().hex[:12],
        session_id=session_id,
        role="assistant",
        content=reply,
        timestamp=datetime.now(UTC),
    )
    _chat_messages[session_id].append(assistant_msg)
    _chat_sessions[session_id].message_count = len(_chat_messages[session_id])

    return ChatSendResponse(session_id=session_id, message=assistant_msg)


@api_router.get("/chat/sessions", response_model=list[ChatSessionResponse])
async def list_chat_sessions(request: Request) -> list[ChatSessionResponse]:
    """List all chat sessions, including Slack threads."""
    from neura.slack.thread_store import list_threads

    sessions: list[ChatSessionResponse] = []
    repo = _get_conversation_repo_from_request(request)
    user_id = _get_request_user_id(request)
    if repo and user_id:
        rows = await repo.list_legacy_for_user(user_id)
        sessions.extend(
            ChatSessionResponse(
                session_id=row.get("legacy_session_id") or str(row["id"]),
                title=row.get("title", ""),
                created_at=row.get("created_at") or datetime.now(UTC),
                message_count=int(row.get("message_count") or 0),
            )
            for row in rows
        )
    else:
        sessions.extend(_chat_sessions.values())

    for thread in list_threads():
        created = (
            datetime.fromisoformat(thread.created_at) if thread.created_at else datetime.now(UTC)
        )
        title = f"#{thread.channel_name}: {thread.user_text[:40]}"
        sessions.append(
            ChatSessionResponse(
                session_id=f"slack:{thread.thread_ts}",
                title=title,
                created_at=created,
                message_count=thread.message_count,
                source="slack",
            )
        )

    sessions.sort(key=lambda s: s.created_at, reverse=True)
    return sessions


@api_router.get("/chat/{session_id}/messages", response_model=list[ChatMessageResponse])
async def get_chat_messages(request: Request, session_id: str) -> list[ChatMessageResponse]:
    """Get all messages for a chat session (including Slack threads)."""
    if session_id.startswith("slack:"):
        from neura.slack.thread_store import get_thread

        thread_ts = session_id[6:]
        thread = get_thread(thread_ts)
        if thread is None:
            return []
        return [
            ChatMessageResponse(
                id=msg.message_id,
                session_id=session_id,
                role="assistant" if msg.sender == "neura" else "user",
                content=msg.content,
                timestamp=datetime.fromisoformat(msg.timestamp),
                source="slack",
            )
            for msg in thread.messages
        ]

    repo = _get_conversation_repo_from_request(request)
    user_id = _get_request_user_id(request)
    if repo and user_id:
        conversation = await repo.get_by_legacy_session_id(session_id)
        if not conversation:
            return []
        rows = await repo.list_messages(int(conversation["id"]))
        return [
            ChatMessageResponse(
                id=str(row["id"]),
                session_id=session_id,
                role=row["role"],
                content=row["content"],
                timestamp=row.get("created_at") or datetime.now(UTC),
            )
            for row in rows
        ]

    return _chat_messages.get(session_id, [])


@api_router.get("/chat/{session_id}/stream")
async def stream_chat_session(session_id: str) -> StreamingResponse:
    """Stream real-time chat events for a session via Server-Sent Events."""
    from redis.asyncio import Redis

    from neura.config import get_settings
    from neura.server.sse import create_sse_stream

    settings = get_settings()
    from neura.redis_keys import stream_key as _stream_key

    channel = _stream_key(session_id)

    async def _sse_with_cleanup() -> AsyncGenerator[str, None]:
        redis = Redis.from_url(settings.REDIS_URL)
        try:
            async for event in create_sse_stream(redis, channel):
                yield event
        finally:
            await redis.aclose()

    return StreamingResponse(
        _sse_with_cleanup(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------------------
# Workspace endpoints (frontend dashboard)
# ---------------------------------------------------------------------------


class WorkspaceResponse(BaseModel):
    """A workspace."""

    id: str
    name: str
    description: str = ""
    participants: list[str] = Field(default_factory=list)
    thread_count: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


_workspaces: dict[str, WorkspaceResponse] = {}


@api_router.get("/workspaces", response_model=list[WorkspaceResponse])
async def list_workspaces() -> list[WorkspaceResponse]:
    """List all workspaces."""
    return list(_workspaces.values())


@api_router.get("/workspaces/{workspace_id}", response_model=WorkspaceResponse)
async def get_workspace(workspace_id: str) -> WorkspaceResponse:
    """Get a single workspace by ID."""
    ws = _workspaces.get(workspace_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    return ws


# ---------------------------------------------------------------------------
# Repository config endpoints
# ---------------------------------------------------------------------------


@api_router.get("/repos/{owner}/{name}", response_model=RepoConfigResponse)
async def get_repo_config(owner: str, name: str) -> RepoConfigResponse:
    """Get repository configuration."""
    full_name = f"{owner}/{name}"
    config = _repo_configs.get(full_name)
    if config is None:
        return RepoConfigResponse(
            owner=owner,
            name=name,
            full_name=full_name,
        )
    return config


@api_router.put("/repos/{owner}/{name}", response_model=RepoConfigResponse)
async def update_repo_config(
    owner: str,
    name: str,
    body: RepoConfigUpdateRequest,
) -> RepoConfigResponse:
    """Update repository configuration."""
    full_name = f"{owner}/{name}"
    existing = _repo_configs.get(full_name)
    if existing is None:
        existing = RepoConfigResponse(
            owner=owner,
            name=name,
            full_name=full_name,
        )

    if body.default_branch is not None:
        existing.default_branch = body.default_branch
    if body.agent_config is not None:
        existing.agent_config = body.agent_config

    _repo_configs[full_name] = existing
    logger.info("api.repo_config_updated", repo=full_name)
    return existing


# ---------------------------------------------------------------------------
# MCP server status endpoint
# ---------------------------------------------------------------------------


@api_router.get("/mcp/servers", response_model=MCPServerListResponse)
async def list_mcp_servers() -> MCPServerListResponse:
    """List all MCP server statuses.

    Returns an empty list until MCP servers are registered.
    """
    servers = list(_mcp_servers.values())
    return MCPServerListResponse(servers=servers, count=len(servers))


# ---------------------------------------------------------------------------
# CLI session endpoints (NEURA-359)
# ---------------------------------------------------------------------------

cli_router = APIRouter(
    prefix="/v1/cli-sessions",
    tags=["cli-sessions"],
)


def _meta_to_response(meta) -> CLISessionResponse:  # type: ignore[no-untyped-def]
    """Convert SessionMetadata to response model."""
    return CLISessionResponse(
        session_id=meta.session_id,
        tool=meta.tool,
        name=meta.name,
        status=(meta.status.value if hasattr(meta.status, "value") else str(meta.status)),
        branch=meta.branch,
        base_branch=meta.base_branch,
        base_commit=meta.base_commit,
        worktree_path=meta.worktree_path,
        agent_session_id=meta.agent_session_id,
        exit_code=meta.exit_code,
        total_cost_usd=meta.total_cost_usd,
        duration_ms=meta.duration_ms,
        created_at=meta.created_at,
    )


def _get_orchestrator(request: Request):  # type: ignore[no-untyped-def]
    """Extract the AgentOrchestrator from app state or raise 503."""
    ctx = getattr(request.app.state, "ctx", None)
    orch = getattr(ctx, "orchestrator", None) if ctx else None
    if not orch:
        raise HTTPException(503, "Orchestrator not available")
    return orch


@cli_router.post(
    "/",
    response_model=CLISessionResponse,
    status_code=201,
)
async def create_cli_session(
    body: CLISessionCreateRequest,
    request: Request,
) -> CLISessionResponse:
    """Create a new CLI agent session."""
    orch = _get_orchestrator(request)

    session_id = await orch.create_session(
        prompt=body.prompt,
        tool=body.tool,
        name=body.name,
        base_branch=body.base_branch,
    )
    meta = orch.sessions[session_id]
    return _meta_to_response(meta)


@cli_router.get("/", response_model=CLISessionListResponse)
async def list_cli_sessions(
    request: Request,
    tool: str | None = None,
    status: str | None = None,
) -> CLISessionListResponse:
    """List all CLI agent sessions, optionally filtered."""
    orch = _get_orchestrator(request)

    sessions = list(orch.sessions.values())
    if tool:
        sessions = [s for s in sessions if s.tool == tool]
    if status:
        sessions = [s for s in sessions if s.status.value == status]

    return CLISessionListResponse(
        sessions=[_meta_to_response(s) for s in sessions],
        count=len(sessions),
    )


@cli_router.get(
    "/{session_id}",
    response_model=CLISessionResponse,
)
async def get_cli_session(
    session_id: str,
    request: Request,
) -> CLISessionResponse:
    """Get CLI session detail."""
    orch = _get_orchestrator(request)

    meta = orch.sessions.get(session_id)
    if not meta:
        raise HTTPException(404, f"Session {session_id} not found")
    return _meta_to_response(meta)


@cli_router.post(
    "/{session_id}/resume",
    response_model=CLISessionResponse,
)
async def resume_cli_session(
    session_id: str,
    body: CLISessionResumeRequest,
    request: Request,
) -> CLISessionResponse:
    """Resume a stopped/completed session."""
    orch = _get_orchestrator(request)

    try:
        await orch.resume_session(session_id, body.prompt)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e

    meta = orch.sessions[session_id]
    return _meta_to_response(meta)


@cli_router.post("/{session_id}/stop", status_code=204)
async def stop_cli_session(
    session_id: str,
    request: Request,
) -> None:
    """Stop a running session."""
    orch = _get_orchestrator(request)
    await orch.stop_session(session_id)


@cli_router.delete("/{session_id}", status_code=204)
async def destroy_cli_session(
    session_id: str,
    request: Request,
) -> None:
    """Destroy a session (kill + remove worktree)."""
    orch = _get_orchestrator(request)
    await orch.destroy_session(session_id)


@cli_router.get("/{session_id}/stream")
async def stream_cli_session(
    session_id: str,
    request: Request,
) -> StreamingResponse:
    """Stream OutputEvents in real-time via SSE."""
    import asyncio

    orch = _get_orchestrator(request)

    meta = orch.sessions.get(session_id)
    if not meta:
        raise HTTPException(404, f"Session {session_id} not found")

    queue: asyncio.Queue[str] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def on_event(event: Any) -> None:
        import json as _json

        data_str = _json.dumps(event.data) if isinstance(event.data, dict) else str(event.data)
        loop.call_soon_threadsafe(queue.put_nowait, f"event: {event.type}\ndata: {data_str}\n\n")

    # Register the callback on the managed process.
    # Use a list of listeners so multiple concurrent SSE clients are safe.
    managed = orch._pm.get(session_id)
    if managed:
        if not hasattr(managed, "_sse_listeners"):
            # First SSE client — wrap original callback + listener list.
            managed._sse_listeners: list[Callable] = []  # type: ignore[annotation-unchecked]
            _original_cb = managed.output_callback

            def _fan_out(evt: Any) -> None:
                if _original_cb:
                    _original_cb(evt)
                for listener in list(managed._sse_listeners):  # type: ignore[union-attr]
                    listener(evt)

            managed.output_callback = _fan_out

        managed._sse_listeners.append(on_event)  # type: ignore[union-attr]

    terminal_statuses = {"completed", "error", "stopped"}

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            while True:
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=30)
                    yield data
                except TimeoutError:
                    yield ": keepalive\n\n"
                # Check if session is done
                m = orch.sessions.get(session_id)
                if (
                    m
                    and (m.status.value if hasattr(m.status, "value") else str(m.status))
                    in terminal_statuses
                ):
                    # Drain remaining events
                    while not queue.empty():
                        yield queue.get_nowait()
                    break
        finally:
            # Remove this listener from the fan-out list
            if managed and hasattr(managed, "_sse_listeners"):
                with contextlib.suppress(ValueError):
                    managed._sse_listeners.remove(on_event)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


api_router.include_router(entity_router)
api_router.include_router(admin_orchestration_router)
api_router.include_router(admin_purge_router)
api_router.include_router(cli_router)


# ---------------------------------------------------------------------------
# Orchestrator health check (NEURA-366)
# ---------------------------------------------------------------------------


@api_router.get("/health/orchestrator")
async def orchestrator_health(request: Request) -> dict[str, Any]:
    """Health check for the CLI agent orchestrator."""
    ctx = getattr(request.app.state, "ctx", None)
    orch = getattr(ctx, "orchestrator", None) if ctx else None
    if not orch:
        return {"status": "unavailable", "active_sessions": 0}
    active = sum(
        1 for s in orch.sessions.values() if s.status in ("running", "waiting", "initializing")
    )
    return {
        "status": "ok",
        "active_sessions": active,
        "total_sessions": len(orch.sessions),
    }


# ---------------------------------------------------------------------------
# Graceful shutdown (NEURA-366)
# ---------------------------------------------------------------------------


def setup_graceful_shutdown(orchestrator: Any) -> None:
    """Register SIGTERM handler to kill all managed CLI processes."""
    import signal as _signal

    def _handler(signum: int, frame: Any) -> None:
        for sid in list(orchestrator.sessions):
            orchestrator._pm.kill(sid)

    _signal.signal(_signal.SIGTERM, _handler)
