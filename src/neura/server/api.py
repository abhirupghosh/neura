"""REST API router for the Neura frontend dashboard.

Provides CRUD endpoints for tasks, sessions, tools, skills, memory,
repository config, MCP server status, and SSE session streaming.

All /api/ routes are protected by bearer-token authentication and
per-token rate limiting via :func:`rate_limit_dependency`.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from neura.server.api_auth import rate_limit_dependency

logger = structlog.get_logger(__name__)

api_router = APIRouter(
    prefix="/api",
    tags=["api"],
    dependencies=[Depends(rate_limit_dependency)],
)


# ---------------------------------------------------------------------------
# Pydantic response / request models
# ---------------------------------------------------------------------------


class TaskCreateRequest(BaseModel):
    """Request body for creating a new task."""

    title: str
    description: str = ""
    assigned_to: str = ""


class TaskResponse(BaseModel):
    """A single task returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    description: str = ""
    assigned_to: str = ""
    status: str = "pending"
    result: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class TaskCreateResponse(BaseModel):
    """Response after creating a task."""

    id: str
    status: str = "created"


class TaskListResponse(BaseModel):
    """Paginated list of tasks."""

    tasks: list[TaskResponse]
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
# In-memory stores (will be replaced by Redis / DB in production)
# TODO(SAI): Replace with DB/Redis-backed implementations before
# production deployment to support multi-instance scaling.
# ---------------------------------------------------------------------------

_tasks: dict[str, TaskResponse] = {}
_sessions: dict[str, SessionResponse] = {}
_actions: dict[str, list[ActionResponse]] = {}  # session_id -> actions
_memory: dict[str, dict[str, MemoryEntry]] = {}  # namespace -> {key -> entry}
_repo_configs: dict[str, RepoConfigResponse] = {}  # "owner/name" -> config
_mcp_servers: dict[str, MCPServerStatusResponse] = {}


# ---------------------------------------------------------------------------
# Task endpoints
# ---------------------------------------------------------------------------


@api_router.post("/tasks", response_model=TaskCreateResponse, status_code=201)
async def create_task(body: TaskCreateRequest) -> TaskCreateResponse:
    """Create a new task.

    Returns the task ID and status.
    """
    import uuid

    task_id = uuid.uuid4().hex[:12]
    now = datetime.now(UTC)
    task = TaskResponse(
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
    return TaskCreateResponse(id=task_id, status="created")


@api_router.get("/tasks", response_model=TaskListResponse)
async def list_tasks(
    status: str | None = Query(default=None),
) -> TaskListResponse:
    """List all tasks, optionally filtered by status."""
    tasks = list(_tasks.values())
    if status is not None:
        tasks = [t for t in tasks if t.status == status]
    return TaskListResponse(tasks=tasks, count=len(tasks))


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
    channel = f"stream:{session_id}"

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


async def _run_agent_for_chat(session_id: str, user_message: str) -> str:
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
    from neura.server.chat_renderer import ChatStreamRenderer

    settings = get_settings()
    redis = Redis.from_url(settings.REDIS_URL)
    channel = f"stream:{session_id}"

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

        _agent_id, result = await manager.spawn_streaming("neura", prompt, work_dir, renderer)

        return result.output or result.error or "No response from agent."

    except Exception as exc:
        logger.error("api.chat_agent_error", error=str(exc), session_id=session_id)
        # Notify SSE subscribers of the error
        import json

        await redis.publish(channel, json.dumps({"_event": "error", "message": str(exc)}))
        return f"Error: {exc}"
    finally:
        await redis.aclose()


class ChatSendResponse(BaseModel):
    """Response from sending a chat message."""

    session_id: str
    message: ChatMessageResponse | None = None


@api_router.post("/chat", response_model=ChatSendResponse, status_code=201)
async def send_chat_message(body: ChatMessageRequest) -> ChatSendResponse:
    """Send a message to the chat playground.

    Stores the user message and runs the Neura agent to generate a
    response.  Also publishes SSE events to Redis for stream subscribers.
    """
    import uuid

    session_id = body.session_id or uuid.uuid4().hex[:12]
    now = datetime.now(UTC)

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
    reply = await _run_agent_for_chat(session_id, body.message)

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
async def list_chat_sessions() -> list[ChatSessionResponse]:
    """List all chat sessions, including Slack threads."""
    from neura.slack.thread_store import list_threads

    sessions: list[ChatSessionResponse] = list(_chat_sessions.values())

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
async def get_chat_messages(session_id: str) -> list[ChatMessageResponse]:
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

    return _chat_messages.get(session_id, [])


@api_router.get("/chat/{session_id}/stream")
async def stream_chat_session(session_id: str) -> StreamingResponse:
    """Stream real-time chat events for a session via Server-Sent Events."""
    from redis.asyncio import Redis

    from neura.config import get_settings
    from neura.server.sse import create_sse_stream

    settings = get_settings()
    channel = f"stream:{session_id}"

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
