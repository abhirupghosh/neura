"""``/mcp/todo`` — FastMCP server for the owner-scoped to-do write surface.

Project 016 (Neura To-Do Layer), §Scope "Backend — MCP". Mounted on the
Neura FastAPI app at ``/mcp/todo`` over the Streamable HTTP transport.
Stateless — every request carries its own per-user bearer.

Tool surface (5 tools)
----------------------

All five are **owner-scoped writes-or-owner-reads**: each resolves the
actor from the per-user bearer and gates the operation by
``owner_user_id``. There is no shared-token path — even ``list_todos``
needs a resolved user identity, because a to-do has no meaning without an
owner.

- ``create_todo(title, …)`` — INSERT a ``todos`` projection row + a
  genesis ``todo_events`` row (and optionally a ``todo_sources`` row) in
  ONE transaction. ``event_kind='captured'`` (manual entry, default) →
  status ``active``-equivalent ``suggested`` per the genesis-kind map.
- ``complete_todo(todo_id)`` — append a ``completed`` event + move the
  projection to ``done`` (with ``completed_by`` / ``completed_at``
  derived from the event), owner-gated.
- ``snooze_todo(todo_id, defer_until)`` — append a ``snoozed`` event +
  set ``defer_until``. A snoozed row reads as ``active`` once that
  instant elapses (the repo's read-time rule).
- ``set_due(todo_id, due_at)`` — append an ``edited`` event + set
  ``due_at`` (marked authoritative, ``due_is_inferred=False``). Status is
  left untouched — a ``suggested`` row that gets a due date stays
  ``suggested`` until separately confirmed.
- ``list_todos(status?, include_terminal?)`` — the owner's to-dos,
  newest first, with read-time ``priority_score`` folded in and the
  snooze-elapsed-as-active transition surfaced.

These same tools double as the brief reply-to-act grants (spec §Brief =
Automation): the brief chat agent is handed exactly this tool set so the
owner can say "snooze #2 to Friday, done #1" and have it executed.

Auth
----

Every tool calls :func:`authorize_write_or_raise`, which rejects the
shared service token and returns the per-user auth context. The
context's ``user_id`` is the ``owner_user_id`` the repo scopes by — an
actor can only ever touch their own to-dos. A row owned by someone else
is invisible to reads and a no-op (``not_found``) to writes.

DB pool
-------

Unlike the agent-workbench / agent-orchestrator MCP servers (which open
their own pool against a sibling schema), the to-do tables live in the
**main app database**, so this server reuses the bootstrap
:class:`~neura.db.connection.DatabasePool` off ``app.state.ctx.db_pool``
and constructs a :class:`~neura.db.repositories.todo_repo.TodoRepository`
per call. The pool is resolved from the in-flight ASGI scope so the order
in which ``main.py`` mounts MCP servers vs attaches ``ctx`` does not
matter.
"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

import structlog
from fastapi import FastAPI, Request
from mcp.server.fastmcp import FastMCP
from pydantic import Field
from starlette.responses import JSONResponse, PlainTextResponse, Response

from neura.db.repositories.todo_repo import TodoRepository
from neura.server.mcp_auth import (
    BearerAuthASGIMiddleware,
    MCPToolError,
    authorize_write_or_raise,
    check_bearer_token,
    current_scope,
    instrumented,
    now_iso,
    unauthorized_response,
)

logger = structlog.get_logger(__name__)

_MOUNT_PATH = "/mcp/todo"
_LOG_EVENT = "todo_mcp"
_LOG_TOOL_EVENT = "todo_mcp.tool"
_AUTH_REALM = "neura-todo"
_CAP_WRITE = "write:todo"
_CAP_READ = "read:todo"

_MAX_LIMIT = 500
_MAX_TITLE = 2000
_MAX_NOTES = 20000
_MAX_EXCERPT = 20000
_MAX_REF = 2000

TitleStr = Annotated[str, Field(min_length=1, max_length=_MAX_TITLE)]
NotesStr = Annotated[str | None, Field(default=None, max_length=_MAX_NOTES)]


# ---------------------------------------------------------------------------
# Logger shim (so tests can monkeypatch mcp_module.logger)
# ---------------------------------------------------------------------------


def _module_logger() -> Any:
    """Re-resolve this module's ``logger`` attribute lazily."""
    return sys.modules[__name__].logger


def _tool(name: str) -> Any:
    return instrumented(name, log_event=_LOG_TOOL_EVENT, log=_module_logger)


# ---------------------------------------------------------------------------
# Owner + repo resolution
# ---------------------------------------------------------------------------


def _resolve_owner_repo() -> tuple[str, TodoRepository]:
    """Resolve ``(owner_user_id, TodoRepository)`` for the in-flight request.

    Two-stage gate:

    1. :func:`authorize_write_or_raise` rejects the shared service token
       (and any request that skipped the auth middleware) and returns the
       per-user auth context. ``ctx["user_id"]`` is the owner every read
       and write scopes by — there is no un-scoped path to a row.
    2. The main-app DB pool is pulled off ``app.state.ctx.db_pool`` via
       the in-flight ASGI scope. A missing pool surfaces as a retryable
       ``external:db_unavailable`` so a misconfigured deployment never
       leaks a raw ``AttributeError`` to the client.

    Returns the stringified ``owner_user_id`` and a freshly-bound repo.
    """
    ctx = authorize_write_or_raise()
    owner_user_id = ctx.get("user_id")
    if not owner_user_id:
        # Defensive: authorize_write_or_raise already guarantees a user
        # ctx, but a future widening could drop user_id.
        raise MCPToolError(
            category="client",
            code="write_requires_user_token",
            message="Authenticated per-user token is missing user_id — cannot scope by owner.",
        )
    db_pool = _scope_main_db_pool()
    if db_pool is None or getattr(db_pool, "pool", None) is None:
        raise MCPToolError(
            category="external",
            code="db_unavailable",
            message="The Neura application database is not available.",
            retry_after_s=5,
        )
    return str(owner_user_id), TodoRepository(db_pool)


def _scope_main_db_pool() -> Any | None:
    """Pull the bootstrap ``DatabasePool`` off ``app.state.ctx.db_pool``.

    Returns ``None`` when the app has no bootstrap context (e.g. a unit
    test that mounts the MCP server on a bare FastAPI app, or a
    deployment that failed to connect the pool).
    """
    scope = current_scope()
    if not isinstance(scope, dict):
        return None
    app = scope.get("app")
    state = getattr(app, "state", None)
    ctx = getattr(state, "ctx", None) if state is not None else None
    return getattr(ctx, "db_pool", None) if ctx is not None else None


def _normalize_todo_id(todo_id: str) -> str:
    """Validate an LLM/agent-supplied ``todo_id`` as a UUID at the boundary.

    The id arrives from an untrusted caller (the brief reply-to-act agent,
    or any MCP client) and is passed straight to a ``%s`` parameter that
    asyncpg casts to ``UUID``. A malformed string would otherwise raise a
    raw ``asyncpg.DataError`` deep in the repo, which :func:`instrumented`
    turns into a generic ``server:internal_error`` plus a logged traceback
    — wrong category (the *caller* is at fault) and noisy. Normalize here:
    a value that is not a UUID can never name a row this owner owns, so it
    collapses to the same ``not_found`` shape a valid-but-foreign id gets,
    keeping owner isolation uniform and the trust boundary clean.
    """
    try:
        return str(uuid.UUID(str(todo_id)))
    except (ValueError, AttributeError, TypeError) as exc:
        raise MCPToolError(
            category="client",
            code="not_found",
            message=f"No to-do with id={todo_id!r} owned by the calling user.",
        ) from exc


def _require_todo(row: dict[str, Any] | None, todo_id: str) -> dict[str, Any]:
    """Translate a ``None`` repo result into a ``client:not_found`` error.

    The repo returns ``None`` for an unknown id OR a row owned by another
    user (owner-scoping is enforced at the repository layer). Both
    collapse to ``not_found`` here so the to-do MCP never reveals whether
    a foreign id exists — owner isolation extends to error shape.
    """
    if row is None:
        raise MCPToolError(
            category="client",
            code="not_found",
            message=f"No to-do with id={todo_id} owned by the calling user.",
        )
    return row


# ---------------------------------------------------------------------------
# FastMCP build + tool registration
# ---------------------------------------------------------------------------


def _build_mcp() -> FastMCP:
    """Construct the FastMCP instance with all five owner-scoped to-do tools."""
    from mcp.server.transport_security import TransportSecuritySettings

    from neura.agent_workbench.config import get_agent_workbench_settings

    # FastMCP defaults to DNS-rebinding protection that only accepts
    # localhost as Host. In production the request arrives with
    # Host: api.neura.abhirupghosh.com, so widen the allow-list via the same
    # env-driven settings the other hosted MCP servers use (NEURA-541).
    allowed_hosts = list(get_agent_workbench_settings().mcp_allowed_hosts)
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
    )

    mcp = FastMCP(
        name="neura-todo",
        instructions=_INSTRUCTIONS,
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
    )

    # ------------------------------------------------------------------
    # create_todo
    # ------------------------------------------------------------------

    @mcp.tool(
        name="create_todo",
        description=(
            "Create a to-do owned by the calling user. Writes the ``todos`` "
            "projection row AND its genesis ``todo_events`` row (and, when "
            "``source_*`` is supplied, a ``todo_sources`` provenance row) in "
            "ONE transaction. Manual entry (the default) lands as a "
            "``captured`` event; pass ``due_at`` (ISO 8601) to set a deadline. "
            "Returns the created to-do with its read-time ``priority_score`` "
            "(``null`` at creation — no factors yet)."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("create_todo")
    async def create_todo(
        title: TitleStr,
        notes: NotesStr = None,
        due_at: datetime | None = None,
        source_type: str | None = None,
        source_ref: Annotated[str | None, Field(default=None, max_length=_MAX_REF)] = None,
        source_excerpt: Annotated[str | None, Field(default=None, max_length=_MAX_EXCERPT)] = None,
    ) -> dict[str, Any]:
        owner_user_id, repo = _resolve_owner_repo()
        source: dict[str, Any] | None = None
        if source_type is not None or source_ref is not None or source_excerpt is not None:
            source = {
                "source_type": source_type or "manual",
                "source_ref": source_ref,
                "raw_excerpt": source_excerpt,
                "captured_via": "mcp",
            }
        try:
            row = await repo.create_todo(
                owner_user_id=owner_user_id,
                title=title,
                event_kind="captured",
                actor="user",
                actor_user_id=owner_user_id,
                notes=notes,
                due_at=due_at,
                due_is_inferred=False,
                source=source,
            )
        except Exception as exc:
            # Only a DB integrity violation (commonly: the per-user token's
            # owner row no longer exists, so the owner FK fails) is a CLIENT
            # error. Re-raise anything else so `instrumented` logs the full
            # traceback and returns server:internal_error — we never want to
            # swallow a real bug behind a generic message with no stack.
            constraint_error = _as_constraint_error(exc)
            if constraint_error is None:
                raise
            raise constraint_error from exc
        return _todo_dump(row)

    # ------------------------------------------------------------------
    # complete_todo
    # ------------------------------------------------------------------

    @mcp.tool(
        name="complete_todo",
        description=(
            "Mark a to-do you own as done. Appends a ``completed`` event and "
            "moves the projection to ``done`` with ``completed_by`` / "
            "``completed_at`` derived from the event — atomically. A to-do "
            "owned by another user surfaces as ``error.code=not_found``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("complete_todo")
    async def complete_todo(todo_id: str) -> dict[str, Any]:
        owner_user_id, repo = _resolve_owner_repo()
        todo_id = _normalize_todo_id(todo_id)
        row = await repo.complete(
            todo_id,
            owner_user_id=owner_user_id,
            actor="user",
            actor_user_id=owner_user_id,
        )
        return _todo_dump(_require_todo(row, todo_id))

    # ------------------------------------------------------------------
    # snooze_todo
    # ------------------------------------------------------------------

    @mcp.tool(
        name="snooze_todo",
        description=(
            "Snooze a to-do you own until ``defer_until`` (ISO 8601). Appends "
            "a ``snoozed`` event and sets ``defer_until`` atomically. The row "
            "reads back as ``snoozed`` until that instant, then surfaces as "
            "``active`` again. A foreign to-do surfaces as "
            "``error.code=not_found``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("snooze_todo")
    async def snooze_todo(todo_id: str, defer_until: datetime) -> dict[str, Any]:
        owner_user_id, repo = _resolve_owner_repo()
        todo_id = _normalize_todo_id(todo_id)
        row = await repo.snooze(
            todo_id,
            owner_user_id=owner_user_id,
            actor_user_id=owner_user_id,
            defer_until=defer_until,
        )
        return _todo_dump(_require_todo(row, todo_id))

    # ------------------------------------------------------------------
    # set_due
    # ------------------------------------------------------------------

    @mcp.tool(
        name="set_due",
        description=(
            "Set (or change) the due date of a to-do you own. Appends an "
            "``edited`` event carrying the new ``due_at`` (ISO 8601) and marks "
            "it authoritative (``due_is_inferred=false``); the projection "
            "``status`` is left untouched. A foreign to-do surfaces as "
            "``error.code=not_found``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("set_due")
    async def set_due(todo_id: str, due_at: datetime) -> dict[str, Any]:
        owner_user_id, repo = _resolve_owner_repo()
        todo_id = _normalize_todo_id(todo_id)
        row = await repo.edit_due(
            todo_id,
            owner_user_id=owner_user_id,
            actor_user_id=owner_user_id,
            due_at=due_at,
        )
        return _todo_dump(_require_todo(row, todo_id))

    # ------------------------------------------------------------------
    # list_todos
    # ------------------------------------------------------------------

    @mcp.tool(
        name="list_todos",
        description=(
            "List the calling user's to-dos, newest first. Each row carries "
            "its read-time ``priority_score`` (Σ value×weight over priority "
            "factors) and its EFFECTIVE ``status`` (a snoozed row whose "
            "``defer_until`` has elapsed reads as ``active``). ``status`` "
            "filters on that effective value; terminal rows (``done`` / "
            "``dismissed``) are excluded unless ``include_terminal`` is set or "
            "an explicit terminal ``status`` is requested. This is an "
            "owner-scoped read — only your own to-dos are ever returned."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("list_todos")
    async def list_todos(
        status: str | None = None,
        include_terminal: bool = False,
    ) -> dict[str, Any]:
        owner_user_id, repo = _resolve_owner_repo()
        rows = await repo.list_todos(
            owner_user_id=owner_user_id,
            status=status,
            include_terminal=include_terminal,
        )
        items = [_todo_dump(r) for r in rows[:_MAX_LIMIT]]
        return {"items": items, "count": len(items)}

    return mcp


def _as_constraint_error(exc: Exception) -> MCPToolError | None:
    """Map an asyncpg integrity error to a ``client:invalid_input`` error.

    The dominant client-fault failure mode on ``create_todo`` is a
    foreign-key violation: the per-user bearer resolved to a ``users`` id
    that the ``todos.owner_user_id`` FK cannot satisfy (e.g. a stale token
    after the user row was purged). Surfacing that as a client error — not
    a generic ``server:internal_error`` — tells the caller their identity,
    not the server, is at fault.

    Returns ``None`` for any exception that is NOT a recognized integrity
    violation, so the caller re-raises the original and
    :func:`instrumented` logs the full traceback. An already-typed
    :class:`MCPToolError` passes straight through.
    """
    if isinstance(exc, MCPToolError):
        return exc
    name = type(exc).__name__
    if name in ("ForeignKeyViolationError", "NotNullViolationError", "CheckViolationError"):
        return MCPToolError(
            category="client",
            code="invalid_input",
            message=(
                "The to-do could not be created — the request violated a "
                "database constraint (commonly: the authenticated user no "
                "longer has a Neura account row)."
            ),
        )
    return None


def _todo_dump(row: dict[str, Any]) -> dict[str, Any]:
    """JSON-safe serialization of a repo to-do dict.

    The repo returns plain dicts straight off asyncpg (datetimes,
    ``Decimal`` priority/confidence, ``UUID`` ids). Coerce every
    non-JSON-native value so the FastMCP JSON response never chokes.
    """
    out: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, datetime):
            out[key] = value.isoformat()
        elif isinstance(value, (bytes, bytearray)):
            out[key] = value.decode("utf-8", "replace")
        elif value is None or isinstance(value, (str, int, float, bool, dict, list)):
            out[key] = value
        else:
            # Decimal, UUID, and anything else stringify cleanly.
            out[key] = str(value)
    return out


_INSTRUCTIONS = (
    "Neura To-Do MCP — the owner-scoped commitment surface (project 016). "
    "Every tool acts on the to-dos owned by the authenticated per-user "
    "bearer; you can never see or mutate another user's to-dos. Writes "
    "(create_todo / complete_todo / snooze_todo / set_due) each append an "
    "event to the append-only todo_events log AND update the todos "
    "projection in one transaction, so the audit trail and current state "
    "never drift. list_todos folds priority at read time and surfaces "
    "snoozed-then-elapsed rows as active. These tools are also the "
    "reply-to-act grants for the daily brief: a brief chat agent uses them "
    "to execute natural-language commands like 'done #1, snooze #2 to "
    "Friday' on the owner's behalf."
)


# ---------------------------------------------------------------------------
# Public registration entrypoint
# ---------------------------------------------------------------------------


def register_todo_mcp(app: FastAPI) -> FastMCP:
    """Wire the to-do MCP server onto ``app`` at ``/mcp/todo``.

    Mirrors :func:`neura.agent_workbench.memory_mcp.register_agent_memory_mcp`:
    mount under the shared bearer-auth ASGI middleware, register
    ``/health`` + ``/ready`` + ``/setup`` routes, and append the session
    manager's ``run`` to ``app.state.mcp_session_starters`` so the shared
    FastAPI lifespan enters it in the single AsyncExitStack ("Task group
    is not initialized" lesson).

    No DB pool is opened here — the to-do tables live in the main app
    database, so each tool reuses ``app.state.ctx.db_pool`` at call time.
    """
    mcp = _build_mcp()
    tool_count = len(mcp._tool_manager.list_tools())  # type: ignore[attr-defined]

    @app.get(f"{_MOUNT_PATH}/health", include_in_schema=False)
    async def todo_mcp_health(request: Request) -> Response:
        if not await check_bearer_token(request.scope, log_event=_LOG_EVENT, log=_module_logger):
            return await unauthorized_response(
                request.scope,
                log_event=_LOG_EVENT,
                realm=_AUTH_REALM,
                log=_module_logger,
            )
        snapshot = await _build_health_snapshot(request, tool_count)
        return JSONResponse(snapshot)

    @app.get(f"{_MOUNT_PATH}/ready", include_in_schema=False)
    async def todo_mcp_ready(request: Request) -> Response:
        if not await check_bearer_token(request.scope, log_event=_LOG_EVENT, log=_module_logger):
            return await unauthorized_response(
                request.scope,
                log_event=_LOG_EVENT,
                realm=_AUTH_REALM,
                log=_module_logger,
            )
        snapshot = await _build_health_snapshot(request, tool_count)
        status_code = 200 if snapshot["status"] == "healthy" else 503
        return JSONResponse(snapshot, status_code=status_code)

    @app.get(
        f"{_MOUNT_PATH}/setup",
        response_class=PlainTextResponse,
        include_in_schema=False,
    )
    def todo_mcp_public_setup() -> Response:
        return _public_setup_response()

    @app.get(
        "/.well-known/mcp/todo",
        response_class=PlainTextResponse,
        include_in_schema=False,
    )
    def todo_mcp_public_setup_well_known() -> Response:
        return _public_setup_response()

    mcp_app = mcp.streamable_http_app()
    guarded = BearerAuthASGIMiddleware(
        mcp_app,
        log_event=_LOG_EVENT,
        realm=_AUTH_REALM,
        log=_module_logger,
    )
    app.mount(_MOUNT_PATH, guarded)

    # Session-manager lifecycle is owned by the shared FastAPI lifespan in
    # neura/main.py (single AsyncExitStack enters every server in one task
    # to satisfy anyio's task-bound cancel scope).
    starters = getattr(app.state, "mcp_session_starters", [])
    starters.append(mcp.session_manager.run)
    app.state.mcp_session_starters = starters

    logger.info(
        "todo_mcp.registered",
        mount_path=_MOUNT_PATH,
        transport="streamable_http",
        tool_count=tool_count,
    )
    return mcp


async def _build_health_snapshot(request: Request, tool_count: int) -> dict[str, Any]:
    db_check = await _check_main_db_pool(request)
    overall = "healthy" if db_check["status"] == "healthy" else "degraded"
    return {
        "status": overall,
        "checks": {"db_pool": db_check},
        "transport": "streamable_http",
        "tool_count": tool_count,
        "checked_at": now_iso(),
    }


async def _check_main_db_pool(request: Request) -> dict[str, Any]:
    """SELECT 1 against the main app pool with a 2s timeout."""
    import asyncio

    app = request.scope.get("app")
    ctx = getattr(getattr(app, "state", None), "ctx", None)
    db_pool = getattr(ctx, "db_pool", None) if ctx is not None else None
    raw = getattr(db_pool, "pool", None) if db_pool is not None else None
    if raw is None:
        return {"status": "degraded", "error": "main app db pool not connected"}
    try:
        async with raw.acquire() as conn:
            await asyncio.wait_for(conn.fetchval("SELECT 1"), timeout=2.0)
    except TimeoutError:
        return {"status": "degraded", "error": "SELECT 1 exceeded 2.0s"}
    except Exception as exc:  # noqa: BLE001
        return {"status": "degraded", "error": f"{type(exc).__name__}: {exc}"}
    return {"status": "healthy"}


_SETUP_DOC_PATH = Path(__file__).resolve().parent / "docs" / "todo_setup.md"


def _load_setup_doc() -> tuple[str | None, str | None]:
    try:
        return _SETUP_DOC_PATH.read_text(encoding="utf-8"), None
    except FileNotFoundError:
        return None, "setup-doc file missing on disk"
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


_SETUP_DOC, _SETUP_DOC_ERROR = _load_setup_doc()


def _public_setup_response() -> Response:
    if _SETUP_DOC is None:
        reason = _SETUP_DOC_ERROR or "unknown error"
        return PlainTextResponse(
            f"setup guide unavailable: {reason}",
            status_code=503,
            media_type="text/plain; charset=utf-8",
        )
    return PlainTextResponse(
        _SETUP_DOC,
        media_type="text/markdown; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300", "X-Robots-Tag": "noindex"},
    )


__all__ = [
    "register_todo_mcp",
]
