"""``/mcp/agent-memory`` — FastMCP server for per-PR / per-repo learnings.

Mounted on the Neura FastAPI app at ``/mcp/agent-memory`` over the
Streamable HTTP transport. Stores agent-authored learnings (root causes,
patterns, gotchas, decisions, references) and lets agents grep them by
full-text search, tags, or recency.

Tool surface (6 tools)
----------------------

Writes (per-user bearer required):

- ``record_learning(repo, kind, title, content, …)`` — INSERT a learning row.
- ``delete_learning(learning_id)`` — hard DELETE.
- ``tag_learning(learning_id, add_tags=[], remove_tags=[])`` — atomic
  tag mutation via the repo's ``update_tags`` CTE.

Reads (shared OR per-user bearer):

- ``search_learnings(query?, …)`` — full-text via ``ts_rank_cd`` when a
  ``query`` is supplied, recency fallback otherwise. The response carries
  ``ranked_by="ts_rank"`` or ``"recency"`` so callers know how the page
  was ordered.
- ``list_learnings_for_pr(repo, pr_number, …)`` — paginated recency scan
  scoped to one PR.
- ``get_learning(learning_id)`` — 404 → ``client:not_found``.

Auth
----

* Reads: shared ``API_AUTH_TOKEN`` or active per-user token.
* Writes: per-user only — :func:`authorize_write_or_raise` rejects the
  shared service token.
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

import structlog
from fastapi import FastAPI, Request
from mcp.server.fastmcp import FastMCP
from pydantic import Field
from starlette.responses import JSONResponse, PlainTextResponse, Response

from neura.agent_workbench.models import (
    AgentLearning,
    AgentLearningInput,
    LearningKind,
    LearningSearchQuery,
    LearningSeverity,
)
from neura.agent_workbench.pool import (
    AgentWorkbenchNotConfiguredError,
    close_pool,
    get_pool,
    pool_status,
)
from neura.agent_workbench.repositories import AgentLearningRepo
from neura.server.mcp_auth import (
    BearerAuthASGIMiddleware,
    MCPToolError,
    authorize_write_or_raise,
    check_bearer_token,
    instrumented,
    now_iso,
    unauthorized_response,
)

logger = structlog.get_logger(__name__)

_MOUNT_PATH = "/mcp/agent-memory"
_LOG_EVENT = "agent_memory_mcp"
_LOG_TOOL_EVENT = "agent_memory_mcp.tool"
_AUTH_REALM = "neura-agent-memory"
_CAP_READ = "read:agent_memory"
_CAP_WRITE = "write:agent_memory"


def _deprecated(new_tool_name: str) -> str:
    """Return the standard deprecation prefix tagging each legacy tool description."""
    return (
        f"[DEPRECATED -> /mcp/agent-workbench/{new_tool_name}] "
        f"This tool will be removed once telemetry shows no live traffic "
        f"(targeting ~4 weeks after the consolidated server ships). "
    )


_MAX_LIMIT = 200

LimitInt = Annotated[int, Field(default=50, ge=1, le=_MAX_LIMIT)]
SearchLimitInt = Annotated[int, Field(default=25, ge=1, le=_MAX_LIMIT)]
OffsetInt = Annotated[int, Field(default=0, ge=0)]
QueryStr = Annotated[str | None, Field(default=None, max_length=500)]


# ---------------------------------------------------------------------------
# Logger shim (so tests can monkeypatch mcp_module.logger)
# ---------------------------------------------------------------------------


def _module_logger() -> Any:
    """Re-resolve this module's ``logger`` attribute lazily."""
    return sys.modules[__name__].logger


def _tool(name: str) -> Any:
    return instrumented(name, log_event=_LOG_TOOL_EVENT, log=_module_logger)


async def _check_pool_breaker() -> None:
    """Guard before any DB-touching tool. Raises ``external:db_*`` on failure."""
    try:
        pool = await get_pool()
    except AgentWorkbenchNotConfiguredError as exc:
        raise MCPToolError(
            category="external",
            code="db_not_configured",
            message=(
                "AGENT_WORKBENCH_DATABASE_URL (and the DESIGN_SYSTEM_DATABASE_URL "
                "fallback) is not configured on this Neura deployment."
            ),
            retry_after_s=60,
        ) from exc

    is_closing = getattr(pool, "is_closing", None)
    if callable(is_closing) and is_closing():
        raise MCPToolError(
            category="external",
            code="db_unavailable",
            message="The agent-workbench database pool is closing.",
            retry_after_s=5,
        )


# ---------------------------------------------------------------------------
# FastMCP build + tool registration
# ---------------------------------------------------------------------------


def _build_mcp() -> FastMCP:
    """Construct the FastMCP instance with all six agent-memory tools."""
    from mcp.server.transport_security import TransportSecuritySettings

    from neura.agent_workbench.config import get_agent_workbench_settings

    # FastMCP defaults to DNS-rebinding protection that only accepts
    # 127.0.0.1 / localhost / [::1] as Host. In production the request
    # arrives with Host: api.neura.abhirupghosh.com (or the Railway-generated
    # alias), so widen the allow-list via env-driven settings. See NEURA-541
    # for the misdirected-request symptom this avoids.
    allowed_hosts = list(get_agent_workbench_settings().mcp_allowed_hosts)
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
    )

    mcp = FastMCP(
        name="neura-agent-memory",
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
    )

    # ------------------------------------------------------------------
    # record_learning
    # ------------------------------------------------------------------

    @mcp.tool(
        name="record_learning",
        description=(
            _deprecated("record_learning")
            + "Persist a learning attached to a repo (and optionally a "
            "specific PR). ``kind`` is one of root_cause / pattern / "
            "surprise / gotcha / decision / reference. The row is "
            "automatically indexed by tsvector (title weighted A, body "
            "weighted B) for ``search_learnings``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("record_learning")
    async def record_learning(
        repo: str,
        agent_id: str,
        kind: LearningKind,
        title: str,
        content: str,
        pr_number: int | None = None,
        tags: list[str] | None = None,
        severity: LearningSeverity = "info",
        related_evidence_ids: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        ctx = authorize_write_or_raise()
        input_ = AgentLearningInput(
            repo=repo,
            pr_number=pr_number,
            agent_id=agent_id,
            kind=kind,
            title=title,
            content=content,
            tags=tags or [],
            severity=severity,
            related_evidence_ids=related_evidence_ids or [],
            metadata=metadata or {},
        )
        repo_ = AgentLearningRepo(await get_pool())
        row = await repo_.insert(input_, created_by=ctx.get("email"))
        return row.model_dump(mode="json")

    # ------------------------------------------------------------------
    # search_learnings
    # ------------------------------------------------------------------

    @mcp.tool(
        name="search_learnings",
        description=(
            _deprecated("search_learnings")
            + "Search across all learnings. With ``query`` set, results are "
            "ranked by Postgres ``ts_rank_cd`` over the title-A / "
            "content-B tsvector and the response carries "
            "``ranked_by='ts_rank'``. Without a query the response is a "
            "recency scan with ``ranked_by='recency'``. Filters compose: "
            "``repo`` / ``pr_number`` / ``agent_id`` / ``kind`` / "
            "``since`` (ISO 8601) / ``tags_any`` / ``tags_all``."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("search_learnings")
    async def search_learnings(
        query: QueryStr = None,
        repo: str | None = None,
        pr_number: int | None = None,
        tags_any: list[str] | None = None,
        tags_all: list[str] | None = None,
        agent_id: str | None = None,
        kind: LearningKind | None = None,
        since: datetime | None = None,
        limit: SearchLimitInt = 25,
        offset: OffsetInt = 0,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        query_ = LearningSearchQuery(
            query=query,
            repo=repo,
            pr_number=pr_number,
            tags_any=tags_any or [],
            tags_all=tags_all or [],
            agent_id=agent_id,
            kind=kind,
            since=since,
            limit=limit,
            offset=offset,
        )
        repo_ = AgentLearningRepo(await get_pool())
        items, total, ranked_by = await repo_.search(query_)
        next_offset = offset + len(items) if offset + len(items) < total else None
        return {
            "items": [_learning_dump(r) for r in items],
            "total": total,
            "next_offset": next_offset,
            "ranked_by": ranked_by,
        }

    # ------------------------------------------------------------------
    # list_learnings_for_pr
    # ------------------------------------------------------------------

    @mcp.tool(
        name="list_learnings_for_pr",
        description=(
            _deprecated("search_learnings (use repo + pr_number filter)")
            + "Paginate learnings scoped to a single PR, ordered by "
            "``created_at DESC``. Optional ``kind`` filter."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("list_learnings_for_pr")
    async def list_learnings_for_pr(
        repo: str,
        pr_number: int,
        kind: LearningKind | None = None,
        limit: LimitInt = 50,
        offset: OffsetInt = 0,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        # Re-use the same validator for the repo+pr_number pair.
        _ = AgentLearningInput(
            repo=repo,
            pr_number=pr_number,
            agent_id="-",
            kind="reference",
            title="-",
            content="-",
        )
        repo_ = AgentLearningRepo(await get_pool())
        items, total = await repo_.list_for_pr(
            repo=repo, pr_number=pr_number, kind=kind, limit=limit, offset=offset
        )
        next_offset = offset + len(items) if offset + len(items) < total else None
        return {
            "items": [_learning_dump(r) for r in items],
            "total": total,
            "next_offset": next_offset,
        }

    # ------------------------------------------------------------------
    # get_learning
    # ------------------------------------------------------------------

    @mcp.tool(
        name="get_learning",
        description=(
            _deprecated("uv run neura workbench get-learning (CLI)")
            + "Fetch one learning row by id. 404 surfaces as ``error.code=not_found``."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("get_learning")
    async def get_learning(learning_id: str) -> dict[str, Any]:
        await _check_pool_breaker()
        repo_ = AgentLearningRepo(await get_pool())
        row = await repo_.get(learning_id)
        if row is None:
            raise MCPToolError(
                category="client",
                code="not_found",
                message=f"No learning row with id={learning_id}.",
            )
        return _learning_dump(row)

    # ------------------------------------------------------------------
    # delete_learning
    # ------------------------------------------------------------------

    @mcp.tool(
        name="delete_learning",
        description=(
            _deprecated("uv run neura workbench delete-learning (CLI)")
            + "Hard-delete a learning row. The row is gone — there is no "
            "soft-delete or status workflow on agent-memory."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("delete_learning")
    async def delete_learning(learning_id: str) -> dict[str, Any]:
        await _check_pool_breaker()
        authorize_write_or_raise()
        repo_ = AgentLearningRepo(await get_pool())
        deleted = await repo_.delete(learning_id)
        return {"deleted": deleted}

    # ------------------------------------------------------------------
    # tag_learning
    # ------------------------------------------------------------------

    @mcp.tool(
        name="tag_learning",
        description=(
            _deprecated("uv run neura workbench tag-learning (CLI)")
            + "Atomically add and/or remove tags on one learning row. Both "
            "lists are optional but at least one must be non-empty. "
            "Returns the updated row. 404 surfaces as "
            "``error.code=not_found``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("tag_learning")
    async def tag_learning(
        learning_id: str,
        add_tags: list[str] | None = None,
        remove_tags: list[str] | None = None,
    ) -> dict[str, Any]:
        await _check_pool_breaker()
        authorize_write_or_raise()
        add = add_tags or []
        remove = remove_tags or []
        if not add and not remove:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="tag_learning requires at least one of add_tags or remove_tags.",
            )
        # Re-use the input validator so each tag is checked against the
        # same regex used at INSERT time.
        AgentLearningInput.model_validate(
            {
                "repo": "owner/name",
                "agent_id": "-",
                "kind": "reference",
                "title": "-",
                "content": "-",
                "tags": list(add),
            }
        )
        AgentLearningInput.model_validate(
            {
                "repo": "owner/name",
                "agent_id": "-",
                "kind": "reference",
                "title": "-",
                "content": "-",
                "tags": list(remove),
            }
        )

        repo_ = AgentLearningRepo(await get_pool())
        row = await repo_.update_tags(learning_id=learning_id, add_tags=add, remove_tags=remove)
        if row is None:
            raise MCPToolError(
                category="client",
                code="not_found",
                message=f"No learning row with id={learning_id}.",
            )
        return _learning_dump(row)

    return mcp


def _learning_dump(row: AgentLearning) -> dict[str, Any]:
    """JSON-safe serialization of an :class:`AgentLearning` row."""
    return row.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Public registration entrypoint
# ---------------------------------------------------------------------------


def register_agent_memory_mcp(app: FastAPI) -> FastMCP:
    """Wire the agent-memory MCP server onto ``app``.

    Side effects mirror :func:`register_pr_evidence_mcp` — mount with
    bearer-auth, register /health + /ready + /setup routes, wire the
    session_manager lifespan ("Task group is not initialized" lesson).
    """
    mcp = _build_mcp()
    tool_count = len(mcp._tool_manager.list_tools())  # type: ignore[attr-defined]

    @app.get(f"{_MOUNT_PATH}/health", include_in_schema=False)
    async def agent_memory_mcp_health(request: Request) -> Response:
        if not await check_bearer_token(request.scope, log_event=_LOG_EVENT, log=_module_logger):
            return await unauthorized_response(
                request.scope,
                log_event=_LOG_EVENT,
                realm=_AUTH_REALM,
                log=_module_logger,
            )
        snapshot = await _build_health_snapshot(tool_count)
        return JSONResponse(snapshot)

    @app.get(f"{_MOUNT_PATH}/ready", include_in_schema=False)
    async def agent_memory_mcp_ready(request: Request) -> Response:
        if not await check_bearer_token(request.scope, log_event=_LOG_EVENT, log=_module_logger):
            return await unauthorized_response(
                request.scope,
                log_event=_LOG_EVENT,
                realm=_AUTH_REALM,
                log=_module_logger,
            )
        snapshot = await _build_health_snapshot(tool_count)
        status_code = 200 if snapshot["status"] == "healthy" else 503
        return JSONResponse(snapshot, status_code=status_code)

    @app.get(
        f"{_MOUNT_PATH}/setup",
        response_class=PlainTextResponse,
        include_in_schema=False,
    )
    def agent_memory_mcp_public_setup() -> Response:
        return _public_setup_response()

    @app.get(
        "/.well-known/mcp/agent-memory",
        response_class=PlainTextResponse,
        include_in_schema=False,
    )
    def agent_memory_mcp_public_setup_well_known() -> Response:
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
    # neura/main.py (single AsyncExitStack enters all three servers in one
    # task to satisfy anyio's task-bound cancel scope).
    starters = getattr(app.state, "mcp_session_starters", [])
    starters.append(mcp.session_manager.run)
    app.state.mcp_session_starters = starters

    # Pool close is registered once by whichever server registers first;
    # idempotency is guaranteed by :func:`close_pool`. Registering here
    # too is harmless and keeps the contract self-contained.
    @app.on_event("shutdown")
    async def _close_agent_memory_pool() -> None:
        await close_pool()

    logger.info(
        "agent_memory_mcp.registered",
        mount_path=_MOUNT_PATH,
        transport="streamable_http",
        tool_count=tool_count,
    )
    return mcp


async def _build_health_snapshot(tool_count: int) -> dict[str, Any]:
    db_check = await _check_db_pool()
    overall = "healthy" if db_check["status"] == "healthy" else "degraded"
    return {
        "status": overall,
        "checks": {"db_pool": db_check},
        "transport": "streamable_http",
        "tool_count": tool_count,
        "checked_at": now_iso(),
    }


async def _check_db_pool() -> dict[str, Any]:
    """SELECT 1 with a 2s timeout, plus a pool-state snapshot."""
    import asyncio

    try:
        pool = await get_pool()
    except AgentWorkbenchNotConfiguredError as exc:
        return {
            "status": "degraded",
            "pool_status": await pool_status(),
            "error": str(exc),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "degraded",
            "pool_status": await pool_status(),
            "error": f"{type(exc).__name__}: {exc}",
        }

    is_closing = getattr(pool, "is_closing", None)
    if callable(is_closing) and is_closing():
        return {
            "status": "degraded",
            "pool_status": await pool_status(),
            "error": "pool is closing",
        }
    try:
        await asyncio.wait_for(pool.fetchval("SELECT 1"), timeout=2.0)
    except TimeoutError:
        return {
            "status": "degraded",
            "pool_status": await pool_status(),
            "error": "SELECT 1 exceeded 2.0s",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "degraded",
            "pool_status": await pool_status(),
            "error": f"{type(exc).__name__}: {exc}",
        }
    return {"status": "healthy", "pool_status": await pool_status()}


_SETUP_DOC_PATH = Path(__file__).resolve().parent / "docs" / "agent_memory_setup.md"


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
    "register_agent_memory_mcp",
]
