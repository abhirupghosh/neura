"""``/mcp/docs`` — MCPServer for hosting documents tied to a repo/project.

The agent-native half of the hosted-documents feature: anything a user can do
in the dashboard (upload a markdown/HTML doc, name it, tie it to a repo, get a
shareable link, list/flip/delete), an agent can do here.

Tool surface (5 tools)
----------------------

* ``upload_document(repo|project_id, name, filename, content_base64, …)`` —
  store + render a document and return its shareable link.
* ``list_documents(repo|project_id)`` — documents for a project.
* ``get_document(document_id)`` — one document's metadata + share link.
* ``set_document_visibility(document_id, visibility)`` — flip
  ``project`` ↔ ``public`` (the latter publishes to ``share.neura.abhirupghosh.com``).
* ``delete_document(document_id)`` — remove the blob + row.

Auth + scoping
--------------

Every tool requires a **per-user** bearer (shared service token is rejected)
and additionally checks that the caller is at least an **editor** of the
target project (reads need ``viewer``) — the same RBAC the dashboard enforces,
so the MCP surface can't bypass project permissions. ``repo`` (owner/name) is
resolved to a project via the ``github_prs`` cache; pass ``project_id``
directly when a repo maps to more than one project.

DB pool
-------

Like :mod:`neura.todo.todo_mcp`, the ``documents`` table lives in the main app
DB, so this server opens no pool of its own — it reuses
``app.state.ctx.db_pool`` / ``ctx.s3_storage`` / ``ctx.project_member_repo``
resolved from the in-flight ASGI scope at call time.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import sys
import uuid
from typing import Annotated, Any

import structlog
from fastapi import FastAPI, Request
from mcp.server.mcpserver import MCPServer
from pydantic import Field
from starlette.responses import JSONResponse, Response

from neura.db.repositories.document_repo import DocumentRepository
from neura.documents.service import (
    CONTENT_TYPE,
    infer_doc_type,
    make_storage_key,
    share_url,
)
from neura.server.dependencies import ROLE_RANK
from neura.server.mcp_auth import (
    MCP_MAX_REQUEST_BODY_SIZE,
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

_MOUNT_PATH = "/mcp/docs"
_LOG_EVENT = "docs_mcp"
_LOG_TOOL_EVENT = "docs_mcp.tool"
_AUTH_REALM = "neura-docs"
_CAP_WRITE = "write:docs"
_CAP_READ = "read:docs"

_MAX_NAME = 500
_MAX_FILENAME = 300

NameStr = Annotated[str, Field(min_length=1, max_length=_MAX_NAME)]


def _module_logger() -> Any:
    return sys.modules[__name__].logger


def _tool(name: str) -> Any:
    return instrumented(name, log_event=_LOG_TOOL_EVENT, log=_module_logger)


# ---------------------------------------------------------------------------
# App-context resolution off the in-flight ASGI scope (mirrors todo_mcp)
# ---------------------------------------------------------------------------


def _scope_ctx() -> Any | None:
    scope = current_scope()
    if not isinstance(scope, dict):
        return None
    app = scope.get("app")
    state = getattr(app, "state", None)
    return getattr(state, "ctx", None) if state is not None else None


def _require_db_pool(ctx: Any) -> Any:
    db_pool = getattr(ctx, "db_pool", None) if ctx is not None else None
    if db_pool is None or getattr(db_pool, "pool", None) is None:
        raise MCPToolError(
            category="external",
            code="db_unavailable",
            message="The Neura application database is not available.",
            retry_after_s=5,
        )
    return db_pool


def _require_storage(ctx: Any) -> Any:
    storage = getattr(ctx, "s3_storage", None) if ctx is not None else None
    if storage is None:
        raise MCPToolError(
            category="external",
            code="storage_unavailable",
            message="Object storage is not configured on this deployment.",
            retry_after_s=5,
        )
    return storage


async def _require_project_role(ctx: Any, project_id: str, user_id: str, min_role: str) -> None:
    """Gate the caller by project membership — the MCP twin of the API RBAC."""
    member_repo = getattr(ctx, "project_member_repo", None) if ctx is not None else None
    if member_repo is None:
        raise MCPToolError(
            category="external",
            code="rbac_unavailable",
            message="Project membership repository is not available.",
            retry_after_s=5,
        )
    role = await member_repo.get_role(project_id, user_id)
    if not role or ROLE_RANK.get(role, 0) < ROLE_RANK[min_role]:
        # not_found (not forbidden) so the tool never reveals a project the
        # caller can't access — matches the API's not_found_on_denied gate.
        raise MCPToolError(
            category="client",
            code="not_found",
            message=f"No project {project_id!r} accessible to the calling user.",
        )


async def _resolve_project_id(ctx: Any, *, project_id: str | None, repo: str | None) -> str:
    """Resolve the target project from an explicit id or a repo (owner/name).

    A repo maps to a project via the ``github_prs`` cache. Zero matches → the
    caller must pass ``project_id``; more than one → ambiguous, same ask.
    """
    if project_id:
        return project_id
    if not repo:
        raise MCPToolError(
            category="client",
            code="invalid_input",
            message="Pass either project_id or repo (owner/name).",
        )
    db_pool = _require_db_pool(ctx)
    rows = await db_pool.execute(
        "SELECT DISTINCT project_id FROM github_prs "
        "WHERE repo_full_name = %s AND project_id IS NOT NULL",
        (repo,),
    )
    ids = [str(r["project_id"]) for r in rows if r.get("project_id")]
    if len(ids) == 1:
        return ids[0]
    if not ids:
        raise MCPToolError(
            category="client",
            code="not_found",
            message=(
                f"No Neura project is linked to repo {repo!r}. Pass project_id "
                "explicitly, or link the repo to a project first."
            ),
        )
    raise MCPToolError(
        category="client",
        code="ambiguous",
        message=(
            f"Repo {repo!r} is linked to {len(ids)} projects; pass project_id to disambiguate."
        ),
        details={"project_ids": ids},
    )


def _normalize_doc_id(document_id: str) -> str:
    try:
        return str(uuid.UUID(str(document_id)))
    except (ValueError, AttributeError, TypeError) as exc:
        raise MCPToolError(
            category="client",
            code="not_found",
            message=f"No document with id={document_id!r}.",
        ) from exc


def _doc_dump(ctx: Any, row: dict[str, Any]) -> dict[str, Any]:
    from neura.config import get_settings

    settings = get_settings()
    out: dict[str, Any] = {}
    for key, value in row.items():
        if hasattr(value, "isoformat"):
            out[key] = value.isoformat()
        elif value is None or isinstance(value, (str, int, float, bool, dict, list)):
            out[key] = value
        else:
            out[key] = str(value)
    out["share_url"] = share_url(
        row,
        public_docs_base=settings.PUBLIC_DOCS_BASE_URL,
        app_base=settings.APP_PUBLIC_BASE_URL,
    )
    return out


# ---------------------------------------------------------------------------
# MCPServer build + tool registration
# ---------------------------------------------------------------------------


def _build_mcp() -> MCPServer:
    mcp = MCPServer(
        name="neura-docs",
        version="0.1.0",
        instructions=_INSTRUCTIONS,
    )

    @mcp.tool(
        name="upload_document",
        description=(
            "Upload and host a markdown or HTML document, tie it to a Neura "
            "project, and get a shareable link. Pass ``repo`` (owner/name) OR "
            "``project_id``; ``content_base64`` is the document bytes; "
            "``filename`` decides the format (.md / .html). ``visibility`` "
            "defaults to 'project' (auth-gated, members only); set 'public' to "
            "publish at the share.neura.abhirupghosh.com link. Requires editor rights on "
            "the project. Returns the document incl. ``share_url``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("upload_document")
    async def upload_document(
        name: NameStr,
        filename: Annotated[str, Field(min_length=1, max_length=_MAX_FILENAME)],
        content_base64: str,
        repo: str | None = None,
        project_id: str | None = None,
        content_type: str | None = None,
        visibility: str = "project",
    ) -> dict[str, Any]:
        from neura.config import get_settings

        ctx_auth = authorize_write_or_raise()
        user_id = str(ctx_auth.get("user_id"))
        ctx = _scope_ctx()
        target_project = await _resolve_project_id(ctx, project_id=project_id, repo=repo)
        await _require_project_role(ctx, target_project, user_id, "editor")

        doc_type = infer_doc_type(filename, content_type)
        if doc_type is None:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="Only markdown (.md) or HTML (.html) documents can be hosted.",
            )
        if visibility not in ("project", "public"):
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="visibility must be 'project' or 'public'.",
            )
        try:
            data = base64.b64decode(content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise MCPToolError(
                category="client",
                code="invalid_base64",
                message="content_base64 is not valid base64.",
            ) from exc
        if not data:
            raise MCPToolError(
                category="client", code="invalid_input", message="Document is empty."
            )
        max_bytes = get_settings().DOCUMENTS_MAX_BYTES
        if len(data) > max_bytes:
            raise MCPToolError(
                category="client",
                code="payload_too_large",
                message=f"Document {len(data)} bytes exceeds the {max_bytes}-byte cap.",
                details={"max_bytes": max_bytes, "actual_bytes": len(data)},
            )

        storage = _require_storage(ctx)
        storage_key = make_storage_key(target_project, filename)
        canonical_type = CONTENT_TYPE[doc_type]
        stored = await storage.upload(
            storage_key=storage_key,
            data=data,
            content_type=canonical_type,
            public=False,
        )
        repo_obj = DocumentRepository(_require_db_pool(ctx))
        row = await repo_obj.create(
            project_id=target_project,
            owner_user_id=user_id,
            name=name,
            doc_type=doc_type,
            storage_key=stored.storage_key,
            content_type=canonical_type,
            size_bytes=stored.size_bytes,
            checksum_sha256=stored.checksum_sha256,
            repo_full_name=repo,
            visibility=visibility,  # type: ignore[arg-type]
        )
        return _doc_dump(ctx, row)

    @mcp.tool(
        name="list_documents",
        description=(
            "List hosted documents for a project (pass ``repo`` owner/name OR "
            "``project_id``), newest first. Requires viewer rights. Each row "
            "carries its ``share_url``."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("list_documents")
    async def list_documents(
        repo: str | None = None, project_id: str | None = None
    ) -> dict[str, Any]:
        ctx_auth = authorize_write_or_raise()
        user_id = str(ctx_auth.get("user_id"))
        ctx = _scope_ctx()
        target_project = await _resolve_project_id(ctx, project_id=project_id, repo=repo)
        await _require_project_role(ctx, target_project, user_id, "viewer")
        repo_obj = DocumentRepository(_require_db_pool(ctx))
        rows = await repo_obj.list_for_project(target_project)
        return {"items": [_doc_dump(ctx, r) for r in rows], "count": len(rows)}

    @mcp.tool(
        name="get_document",
        description=(
            "Fetch one hosted document's metadata + ``share_url`` by id. "
            "Requires viewer rights on its project."
        ),
        annotations={"capabilities": [_CAP_READ]},  # type: ignore[arg-type]
    )
    @_tool("get_document")
    async def get_document(document_id: str) -> dict[str, Any]:
        ctx_auth = authorize_write_or_raise()
        user_id = str(ctx_auth.get("user_id"))
        ctx = _scope_ctx()
        document_id = _normalize_doc_id(document_id)
        repo_obj = DocumentRepository(_require_db_pool(ctx))
        row = await repo_obj.get(document_id)
        if row is None:
            raise MCPToolError(
                category="client", code="not_found", message=f"No document id={document_id}."
            )
        await _require_project_role(ctx, str(row["project_id"]), user_id, "viewer")
        return _doc_dump(ctx, row)

    @mcp.tool(
        name="set_document_visibility",
        description=(
            "Flip a document between 'project' (auth-gated, members only) and "
            "'public' (anyone with the link, served on share.neura.abhirupghosh.com). "
            "Requires editor rights. Returns the updated document + ``share_url``."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("set_document_visibility")
    async def set_document_visibility(document_id: str, visibility: str) -> dict[str, Any]:
        ctx_auth = authorize_write_or_raise()
        user_id = str(ctx_auth.get("user_id"))
        ctx = _scope_ctx()
        document_id = _normalize_doc_id(document_id)
        if visibility not in ("project", "public"):
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="visibility must be 'project' or 'public'.",
            )
        repo_obj = DocumentRepository(_require_db_pool(ctx))
        row = await repo_obj.get(document_id)
        if row is None:
            raise MCPToolError(
                category="client", code="not_found", message=f"No document id={document_id}."
            )
        await _require_project_role(ctx, str(row["project_id"]), user_id, "editor")
        updated = await repo_obj.update_meta(document_id, visibility=visibility)  # type: ignore[arg-type]
        return _doc_dump(ctx, updated or row)

    @mcp.tool(
        name="delete_document",
        description=(
            "Delete a hosted document (its stored bytes + row). Requires editor "
            "rights on its project. Idempotent — a missing id is not_found."
        ),
        annotations={"capabilities": [_CAP_WRITE]},  # type: ignore[arg-type]
    )
    @_tool("delete_document")
    async def delete_document(document_id: str) -> dict[str, Any]:
        ctx_auth = authorize_write_or_raise()
        user_id = str(ctx_auth.get("user_id"))
        ctx = _scope_ctx()
        document_id = _normalize_doc_id(document_id)
        repo_obj = DocumentRepository(_require_db_pool(ctx))
        row = await repo_obj.get(document_id)
        if row is None:
            raise MCPToolError(
                category="client", code="not_found", message=f"No document id={document_id}."
            )
        await _require_project_role(ctx, str(row["project_id"]), user_id, "editor")
        # An orphaned blob is acceptable; the row must be removed regardless.
        with contextlib.suppress(Exception):
            await _require_storage(ctx).delete(row["storage_key"])
        await repo_obj.delete(document_id)
        return {"deleted": True, "id": document_id}

    return mcp


_INSTRUCTIONS = (
    "Neura Docs MCP — host markdown/HTML documents tied to a repo/project and "
    "get shareable links. Every tool needs a per-user bearer and checks "
    "project membership (editor to write, viewer to read), so it never "
    "bypasses dashboard permissions. upload_document stores + renders a doc and "
    "returns share_url; set_document_visibility flips project↔public (public "
    "publishes to the origin-isolated share.neura.abhirupghosh.com service)."
)


def register_docs_mcp(app: FastAPI) -> MCPServer:
    """Wire the docs MCP server onto ``app`` at ``/mcp/docs`` (mirrors todo_mcp)."""
    from mcp.server.transport_security import TransportSecuritySettings

    from neura.agent_workbench.config import get_agent_workbench_settings

    mcp = _build_mcp()
    tool_count = len(mcp._tool_manager.list_tools())  # type: ignore[attr-defined]
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(get_agent_workbench_settings().mcp_allowed_hosts),
    )

    @app.get(f"{_MOUNT_PATH}/health", include_in_schema=False)
    async def docs_mcp_health(request: Request) -> Response:
        if not await check_bearer_token(request.scope, log_event=_LOG_EVENT, log=_module_logger):
            return await unauthorized_response(
                request.scope, log_event=_LOG_EVENT, realm=_AUTH_REALM, log=_module_logger
            )
        return JSONResponse(await _build_health_snapshot(request, tool_count))

    @app.get(f"{_MOUNT_PATH}/ready", include_in_schema=False)
    async def docs_mcp_ready(request: Request) -> Response:
        if not await check_bearer_token(request.scope, log_event=_LOG_EVENT, log=_module_logger):
            return await unauthorized_response(
                request.scope, log_event=_LOG_EVENT, realm=_AUTH_REALM, log=_module_logger
            )
        snapshot = await _build_health_snapshot(request, tool_count)
        return JSONResponse(snapshot, status_code=200 if snapshot["status"] == "healthy" else 503)

    mcp_app = mcp.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        max_request_body_size=MCP_MAX_REQUEST_BODY_SIZE,
        transport_security=transport_security,
    )
    guarded = BearerAuthASGIMiddleware(
        mcp_app, log_event=_LOG_EVENT, realm=_AUTH_REALM, log=_module_logger
    )
    app.mount(_MOUNT_PATH, guarded)

    starters = getattr(app.state, "mcp_session_starters", [])
    starters.append(mcp.session_manager.run)
    app.state.mcp_session_starters = starters

    logger.info(
        "docs_mcp.registered",
        mount_path=_MOUNT_PATH,
        transport="streamable_http",
        tool_count=tool_count,
    )
    return mcp


async def _build_health_snapshot(request: Request, tool_count: int) -> dict[str, Any]:
    db_check = await _check_main_db_pool(request)
    return {
        "status": "healthy" if db_check["status"] == "healthy" else "degraded",
        "checks": {"db_pool": db_check},
        "transport": "streamable_http",
        "tool_count": tool_count,
        "checked_at": now_iso(),
    }


async def _check_main_db_pool(request: Request) -> dict[str, Any]:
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


__all__ = ["register_docs_mcp"]
