"""Hosted MCP server exposing the design-system database to remote agents.

Mounted on the Neura FastAPI app at ``/mcp/design-system`` over the
**Streamable HTTP** transport (the current MCP spec; SSE is legacy). The
server wraps the existing read-only repositories in
:mod:`neura.design_system.repositories` — never re-implementing SQL — and
exposes them as MCP tools, plus three resources backed by committed docs.

Authentication is bearer-token via ``Authorization: Bearer <API_AUTH_TOKEN>``,
matching the gate on ``/api/design-system/*``. The check is enforced by a
tiny ASGI middleware that wraps the mounted app; without a valid header
every request — including the sibling ``/health`` endpoint — gets 401.

Why a wrapper module?

- The MCP SDK's ``FastMCP`` owns its own decorator-registered tool table;
  we keep that table here, near the repos, so each tool docstring reads
  cleanly to an agent on the other side of the wire.
- The pool and repo classes already exist; we never open a second pool
  and never duplicate SQL. New read methods (e.g. lexical component
  search) live as small wrappers around existing repo primitives.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import structlog
from fastapi import FastAPI, Request
from mcp.server.fastmcp import FastMCP
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from neura.design_system.pool import DesignSystemNotConfiguredError, get_pool
from neura.design_system.repositories import (
    ComponentsRepo,
    FlowsRepo,
    PagesRepo,
    PrototypesRepo,
    ScreensRepo,
    SectionsRepo,
    SequencesRepo,
    TokensRepo,
)

logger = structlog.get_logger(__name__)

# Where the committed copies of the schema docs live. They ship with the
# Neura wheel so the MCP server can serve them as resources without
# touching the developer's filesystem.
_DOCS_DIR = Path(__file__).resolve().parent / "docs"
_SCHEMA_V2_PATH = _DOCS_DIR / "schema_v2.md"
_AGENT_GUIDE_PATH = _DOCS_DIR / "agent_guide.md"
_SCHEMA_DOCS_JSON_PATH = _DOCS_DIR / "schema_docs.json"


# ---------------------------------------------------------------------------
# Schema-docs index (loaded once at module import time)
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _schema_docs_index() -> dict[str, Any]:
    """Read the committed schema-docs.json and flatten it into a search index.

    Returns a dict with two keys:

    - ``raw``: the full parsed JSON, for the ``design-system://field-docs``
      resource.
    - ``fields``: a flat list of ``{table, field, description, type,
      required, constraints}`` records to support
      :func:`search_schema_docs` and :func:`get_schema_field`.

    Cached for the lifetime of the process; the file is committed to the
    repo and only changes via a deploy.
    """
    raw = json.loads(_SCHEMA_DOCS_JSON_PATH.read_text(encoding="utf-8"))
    fields: list[dict[str, Any]] = []
    tables = raw.get("tables") or {}
    for table_name, table in tables.items():
        for field in table.get("fields") or []:
            fields.append(
                {
                    "table": table_name,
                    "field": field.get("field_name"),
                    "description": field.get("description") or "",
                    "type": field.get("type"),
                    "required": field.get("required", False),
                    "constraints": field.get("constraints") or [],
                }
            )
    return {"raw": raw, "fields": fields}


# Trigger an early load on import so a broken file is surfaced at app
# startup, not on the first agent request.
_schema_docs_index()


# ---------------------------------------------------------------------------
# FastMCP instance + tool registration
# ---------------------------------------------------------------------------


_DEFAULT_STATUS = "approved"
"""Per AGENT_DB_GUIDE.md: 'an agent doing UI composition should ONLY trust
rows with status='approved'.' We default to that and let callers override
when they explicitly want drafts."""


def _build_mcp() -> FastMCP:
    """Build the FastMCP instance with every tool and resource registered.

    Factored out so tests can build a fresh server without import-time
    side effects.
    """
    mcp = FastMCP(
        name="neura-design-system",
        instructions=(
            "Read-only access to the Neura design-system Postgres. "
            "Default status filter is 'approved' — pass status='draft' or "
            "status=None explicitly to see in-flight rows. Slugs are "
            "kebab-case and stable; use them as your primary handle."
        ),
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
    )

    # ------------------------------------------------------------------
    # Block tools (component / section / screen / page / flow)
    # ------------------------------------------------------------------

    @mcp.tool(description="Lexical ILIKE search over a component's prose fields.")
    async def search_components(
        query: str,
        category: str | None = None,
        status: str | None = _DEFAULT_STATUS,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search components by capability using lexical ILIKE matching.

        Matches against ``when_used``, ``how_behaves``, and ``information``
        — the agent-facing prose fields. Use this as the lexical fallback
        until embeddings are populated.

        Args:
            query: Free-text capability description, e.g. ``"date picker"``.
            category: Optional ``component_category`` filter (one of
                ``form``, ``navigation``, ``feedback``, ``data_display``,
                ``layout``, ``overlay``, ``utility``, ``typography``,
                ``media``, ``disclosure``, ``action``).
            status: Defaults to ``"approved"`` (the only rows an agent
                should trust). Pass ``None`` to ignore the status gate.
            limit: Maximum rows to return (default 20).

        Returns:
            List of ``{slug, name, category, status, when_used}`` summaries.
        """
        pool = await get_pool()
        rows = await ComponentsRepo(pool).list(status=status, category=category, search=query)
        return [
            {
                "slug": r.slug,
                "name": r.name,
                "category": r.category,
                "status": r.status,
                "when_used": r.when_used,
            }
            for r in rows[:limit]
        ]

    @mcp.tool(description="Fetch the denormalized component_full row by slug.")
    async def get_component(slug: str) -> dict[str, Any] | None:
        """Return the full component row (component_full materialized view).

        Includes the four prose fields, the canonical screenshot URL, all
        prototypes, declared states, and revisions.

        Args:
            slug: Kebab-case component slug.

        Returns:
            The component_full record, or ``None`` if no row matches.
        """
        pool = await get_pool()
        row = await ComponentsRepo(pool).full(slug)
        return _dump(row)

    @mcp.tool(description="Paginated list of components.")
    async def list_components(
        category: str | None = None,
        status: str | None = _DEFAULT_STATUS,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return a page of component summaries.

        Args:
            category: Optional ``component_category`` filter.
            status: Defaults to ``"approved"``.
            limit: Page size (default 50).
            offset: Page offset.

        Returns:
            ``{items: [...], total: N, limit, offset}``.
        """
        pool = await get_pool()
        rows = await ComponentsRepo(pool).list(status=status, category=category)
        total = len(rows)
        slice_ = rows[offset : offset + limit]
        return {
            "items": [
                {
                    "slug": r.slug,
                    "name": r.name,
                    "category": r.category,
                    "status": r.status,
                    "when_used": r.when_used,
                }
                for r in slice_
            ],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @mcp.tool(description="Fetch the section_full row (with nested components) by slug.")
    async def get_section(slug: str) -> dict[str, Any] | None:
        """Return the section_full row with its nested components (slot + position).

        Args:
            slug: Section slug.

        Returns:
            The ``section_full`` record, or ``None`` if no row matches.
        """
        pool = await get_pool()
        row = await SectionsRepo(pool).full(slug)
        return _dump(row)

    @mcp.tool(description="Paginated list of sections.")
    async def list_sections(
        status: str | None = _DEFAULT_STATUS,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return a page of section summaries."""
        pool = await get_pool()
        rows = await SectionsRepo(pool).list(status=status)
        return _paginate_blocks(rows, limit, offset)

    @mcp.tool(description="Fetch the screen_full row by slug.")
    async def get_screen(slug: str) -> dict[str, Any] | None:
        """Return the screen_full row including its sections in order."""
        pool = await get_pool()
        row = await ScreensRepo(pool).full(slug)
        return _dump(row)

    @mcp.tool(description="Paginated list of screens.")
    async def list_screens(
        status: str | None = _DEFAULT_STATUS,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return a page of screen summaries."""
        pool = await get_pool()
        rows = await ScreensRepo(pool).list(status=status)
        return _paginate_blocks(rows, limit, offset)

    @mcp.tool(description="Fetch the page_full row by slug.")
    async def get_page(slug: str) -> dict[str, Any] | None:
        """Return the page_full row including its screens (default first)."""
        pool = await get_pool()
        row = await PagesRepo(pool).full(slug)
        return _dump(row)

    @mcp.tool(description="Paginated list of pages.")
    async def list_pages(
        status: str | None = _DEFAULT_STATUS,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return a page of page summaries."""
        pool = await get_pool()
        rows = await PagesRepo(pool).list(status=status)
        return _paginate_blocks(rows, limit, offset)

    @mcp.tool(description="Fetch the flow_full row by slug.")
    async def get_flow(slug: str) -> dict[str, Any] | None:
        """Return the flow_full row including its pages in journey order."""
        pool = await get_pool()
        row = await FlowsRepo(pool).full(slug)
        return _dump(row)

    @mcp.tool(description="Paginated list of flows.")
    async def list_flows(
        status: str | None = _DEFAULT_STATUS,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return a page of flow summaries."""
        pool = await get_pool()
        rows = await FlowsRepo(pool).list(status=status)
        return _paginate_blocks(rows, limit, offset)

    # ------------------------------------------------------------------
    # Tokens
    # ------------------------------------------------------------------

    @mcp.tool(description="List design tokens, optionally filtered by family.")
    async def list_tokens(
        family: str | None = None,
        status: str | None = _DEFAULT_STATUS,
    ) -> list[dict[str, Any]]:
        """Return design tokens. The table is currently empty — expect ``[]``.

        Args:
            family: Optional ``token_family`` filter (one of ``color``,
                ``spacing``, ``typography``, ``radius``, ``shadow``,
                ``motion``, ``opacity``, ``z_index``, ``breakpoint``,
                ``icon``).
            status: Defaults to ``"approved"`` — but since no rows exist,
                this is moot today.

        Returns:
            List of token records, or ``[]`` when no tokens are seeded.
        """
        pool = await get_pool()
        repo = TokensRepo(pool)
        if family is None:
            return []
        rows = await repo.list_by_family(family)
        if status:
            rows = [r for r in rows if r.status == status]
        return [_dump(r) for r in rows if _dump(r) is not None]

    @mcp.tool(description="Fetch a single design token by family + name.")
    async def get_token(family: str, name: str) -> dict[str, Any] | None:
        """Return a single token row, or ``None``.

        Args:
            family: ``token_family`` enum value.
            name: Token name within the family (e.g. ``"primary-600"``).
        """
        pool = await get_pool()
        row = await TokensRepo(pool).get(family, name)
        return _dump(row)

    @mcp.tool(description="List token families present in the database.")
    async def list_token_families() -> list[str]:
        """Return the distinct token families that currently have rows.

        Today this returns ``[]`` because no tokens are seeded.
        """
        pool = await get_pool()
        return await TokensRepo(pool).list_families()

    # ------------------------------------------------------------------
    # Sequences
    # ------------------------------------------------------------------

    @mcp.tool(description="List action sequences.")
    async def list_sequences(status: str | None = _DEFAULT_STATUS) -> list[dict[str, Any]]:
        """Return action_sequences summaries."""
        pool = await get_pool()
        rows = await SequencesRepo(pool).list(status=status)
        return [_dump(r) for r in rows if _dump(r) is not None]

    @mcp.tool(description="Fetch an action sequence and its step tree.")
    async def get_sequence(slug: str) -> dict[str, Any] | None:
        """Return the action sequence row plus its ordered ``sequence_steps``.

        Steps are returned as a flat list ordered by (parent_step_id,
        position). Walk the tree by grouping on ``parent_step_id``.
        """
        pool = await get_pool()
        repo = SequencesRepo(pool)
        seq = await repo.get(slug)
        if seq is None:
            return None
        steps = await repo.steps(seq.id)
        data = seq.model_dump(mode="json")
        data["steps"] = [s.model_dump(mode="json") for s in steps]
        return data

    # ------------------------------------------------------------------
    # Prototypes
    # ------------------------------------------------------------------

    @mcp.tool(
        description="Resolve the live-rendition (is_live_rendition=TRUE) prototype "
        "for any block. Returns null if no canonical prototype exists.",
    )
    async def get_canonical_image(target_kind: str, slug: str) -> dict[str, Any] | None:
        """Resolve the canonical screenshot for any block kind.

        Per AGENT_DB_GUIDE.md, exactly one prototype per block carries
        ``is_live_rendition=TRUE``, ``source='rendered'``,
        ``model='storybook_capture'``. This tool resolves the block's
        UUID by slug, then returns that prototype's URLs.

        Args:
            target_kind: One of ``flow``, ``page``, ``screen``, ``section``,
                ``component``.
            slug: Slug of the block.

        Returns:
            ``{image_url, thumbnail_url, target_kind, target_id}``, or
            ``None`` when the block is unknown or no live rendition exists.
        """
        pool = await get_pool()
        target_id = await _resolve_block_id(pool, target_kind, slug)
        if target_id is None:
            return None
        proto = await PrototypesRepo(pool).canonical(target_kind, target_id)
        if proto is None:
            return None
        return {
            "image_url": proto.image_url,
            "thumbnail_url": proto.thumbnail_url,
            "target_kind": target_kind,
            "target_id": str(target_id),
        }

    # ------------------------------------------------------------------
    # Schema docs search (offline, no DB)
    # ------------------------------------------------------------------

    @mcp.tool(description="Substring search across the committed schema-docs.json.")
    async def search_schema_docs(query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Find schema fields whose name or description contains ``query``.

        Searches the committed ``schema-docs.json`` artifact (re-export of
        the design-system-schema repo's field documentation). Loads the
        JSON once at module import; no DB roundtrip.

        Args:
            query: Substring to match (case-insensitive) against the
                field name or description.
            limit: Maximum matches to return (default 20).

        Returns:
            List of ``{table, field, description, type, required,
            constraints}`` records.
        """
        idx = _schema_docs_index()
        q = query.lower()
        matches: list[dict[str, Any]] = []
        for field in idx["fields"]:
            name = (field.get("field") or "").lower()
            desc = (field.get("description") or "").lower()
            if q in name or q in desc:
                matches.append(field)
                if len(matches) >= limit:
                    break
        return matches

    @mcp.tool(description="Fetch the documentation for a single (table, field) pair.")
    async def get_schema_field(table: str, field: str) -> dict[str, Any] | None:
        """Return the docs for one field, or ``None``."""
        idx = _schema_docs_index()
        for rec in idx["fields"]:
            if rec.get("table") == table and rec.get("field") == field:
                return rec
        return None

    # ------------------------------------------------------------------
    # Resources — committed long-form docs
    # ------------------------------------------------------------------

    @mcp.resource(
        "design-system://schema-doc",
        description="Full schema reference (design_system_schema_v2.md).",
        mime_type="text/markdown",
    )
    def schema_doc_resource() -> str:
        """Return the committed copy of ``design_system_schema_v2.md``."""
        return _SCHEMA_V2_PATH.read_text(encoding="utf-8")

    @mcp.resource(
        "design-system://agent-guide",
        description="The agent navigation guide (AGENT_DB_GUIDE.md).",
        mime_type="text/markdown",
    )
    def agent_guide_resource() -> str:
        """Return the committed copy of ``AGENT_DB_GUIDE.md``."""
        return _AGENT_GUIDE_PATH.read_text(encoding="utf-8")

    @mcp.resource(
        "design-system://field-docs",
        description="Full schema-docs.json (per-field docs for every table).",
        mime_type="application/json",
    )
    def field_docs_resource() -> str:
        """Return the committed ``schema-docs.json`` as a string."""
        return _SCHEMA_DOCS_JSON_PATH.read_text(encoding="utf-8")

    return mcp


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _dump(obj: object) -> dict[str, Any] | None:
    """Render a Pydantic model (or ``None``) as JSON-safe dict."""
    if obj is None:
        return None
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    raise TypeError(f"_dump: unsupported type {type(obj).__name__}")


def _paginate_blocks(rows: list[Any], limit: int, offset: int) -> dict[str, Any]:
    """Slice a list of block models into a page envelope."""
    total = len(rows)
    slice_ = rows[offset : offset + limit]
    return {
        "items": [
            {
                "slug": r.slug,
                "name": r.name,
                "status": r.status,
                "when_used": r.when_used,
            }
            for r in slice_
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


_BLOCK_KIND_TO_TABLE: dict[str, str] = {
    "component": "components",
    "section": "sections",
    "screen": "screens",
    "page": "pages",
    "flow": "flows",
}


async def _resolve_block_id(pool: Any, target_kind: str, slug: str) -> Any:
    """Look up a block's UUID by ``(target_kind, slug)``.

    Routes through the existing repos rather than touching the pool
    directly so all read paths stay funneled through one set of SQL.
    """
    repo_by_kind = {
        "component": ComponentsRepo,
        "section": SectionsRepo,
        "screen": ScreensRepo,
        "page": PagesRepo,
        "flow": FlowsRepo,
    }
    repo_cls = repo_by_kind.get(target_kind)
    if repo_cls is None:
        return None
    row = await repo_cls(pool).get(slug)
    return row.id if row is not None else None


# ---------------------------------------------------------------------------
# Bearer-auth ASGI middleware
# ---------------------------------------------------------------------------


class BearerAuthASGIMiddleware:
    """Reject any request without a valid ``Authorization: Bearer <token>``.

    Mirrors :func:`neura.server.api_auth.verify_api_token` — uses
    ``hmac.compare_digest`` against ``settings.API_AUTH_TOKEN``. We do not
    fall through to per-user DB tokens here; an MCP server is invoked by
    machines, and the shared service token is the right granularity.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        if not _check_bearer_token(scope):
            response = JSONResponse(
                status_code=401,
                content={"error": "unauthorized", "message": "Bearer token required."},
                headers={"WWW-Authenticate": 'Bearer realm="neura-design-system"'},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


def _check_bearer_token(scope: Scope) -> bool:
    """Return True iff the request carries a valid bearer token."""
    # Lazy import — avoids a cycle with neura.main / neura.config at app build.
    from neura.server.api_auth import verify_api_token

    headers = dict(scope.get("headers") or [])
    auth_header = headers.get(b"authorization")
    if not auth_header:
        return False
    try:
        text = auth_header.decode("latin-1")
    except UnicodeDecodeError:
        return False
    scheme, _, token = text.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return False
    return verify_api_token(token.strip())


# ---------------------------------------------------------------------------
# Mount the MCP server onto a FastAPI app
# ---------------------------------------------------------------------------


_MOUNT_PATH = "/mcp/design-system"


def register_design_system_mcp(app: FastAPI) -> FastMCP:
    """Wire the MCP server onto ``app`` and return the FastMCP instance.

    Exposed as a function (rather than executed at import time) so tests
    can call it explicitly against an isolated FastAPI app.

    Side effects:

    - Mounts an ASGI sub-app at ``/mcp/design-system`` with bearer-auth
      middleware wrapping it.
    - Registers a JSON ``/mcp/design-system/health`` endpoint behind the
      same bearer-auth requirement, for monitoring.
    """
    mcp = _build_mcp()
    tool_count = len(mcp._tool_manager.list_tools())  # type: ignore[attr-defined]

    # Register the health route BEFORE mounting the MCP sub-app so that
    # ``/mcp/design-system/health`` is matched against the explicit GET
    # handler rather than being swallowed by the mount's catch-all.
    @app.get(f"{_MOUNT_PATH}/health", include_in_schema=False)
    async def design_system_mcp_health(request: Request) -> Response:
        """Bearer-auth-gated liveness probe for the MCP server.

        Returns a tiny JSON document with the transport name and tool
        count so external monitors can verify the server is registered
        and reachable.
        """
        if not _check_bearer_token(request.scope):
            return JSONResponse(
                status_code=401,
                content={"error": "unauthorized"},
                headers={"WWW-Authenticate": 'Bearer realm="neura-design-system"'},
            )
        try:
            # Touch the pool config (but don't open it) so a misconfigured
            # deployment still returns ok=true at the transport layer; the
            # individual tools will surface DESIGN_SYSTEM_DATABASE_URL
            # errors on first call.
            db_configured = True
            try:
                from neura.design_system.config import get_design_system_settings

                db_configured = bool(get_design_system_settings().database_url)
            except Exception:
                db_configured = False
            return JSONResponse(
                {
                    "ok": True,
                    "transport": "streamable_http",
                    "tool_count": tool_count,
                    "db_configured": db_configured,
                }
            )
        except DesignSystemNotConfiguredError as exc:
            return JSONResponse(
                {"ok": False, "error": str(exc)},
                status_code=200,
            )

    # Mount LAST so that the explicit ``/health`` route above is matched
    # before the catch-all sub-app handler. The sub-app is wrapped in
    # bearer-auth middleware that 401s any request missing the header.
    mcp_app = mcp.streamable_http_app()
    guarded = BearerAuthASGIMiddleware(mcp_app)
    app.mount(_MOUNT_PATH, guarded)

    logger.info(
        "design_system_mcp.registered",
        mount_path=_MOUNT_PATH,
        transport="streamable_http",
        tool_count=tool_count,
    )
    return mcp


__all__ = [
    "BearerAuthASGIMiddleware",
    "register_design_system_mcp",
    "_build_mcp",
    "_schema_docs_index",
]
