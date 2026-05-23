"""Read-only MCP surface over the design_system DB. No writes, no cross-domain tools.

Mounted on the Neura FastAPI app at ``/mcp/design-system`` over the
**Streamable HTTP** transport (the current MCP spec; SSE is legacy). The
server wraps the existing read-only repositories in
:mod:`neura.design_system.repositories` — never re-implementing SQL — and
exposes them as MCP tools, plus three resources backed by committed docs.

Design rules followed (per the MCP best-practices guide):

- **Single responsibility:** every tool is a read over the design_system
  Postgres or a search over the committed schema-docs artifact. No
  writes, no admin operations, no cross-domain reach (Linear, GitHub,
  filesystem, etc.).
- **Defense in depth:** ASGI bearer-auth middleware, Pydantic argument
  validation with hard caps on ``limit`` / ``offset`` / ``query`` length,
  output sanitization (every tool body is wrapped — internal exceptions
  are converted to a structured ``MCPToolError`` before they reach the
  client; full tracebacks are logged server-side with a correlation ID).
- **Fail-safe:** a closed asyncpg pool triggers a ``db_unavailable``
  response with ``retry_after_s``; a broken ``schema_docs.json`` at
  import time degrades the two offline tools to empty results rather
  than crashing them.
- **Observability:** each tool is wrapped in an ``@instrumented``
  decorator that emits a structured JSON log line per call
  (``tool``, ``duration_ms``, ``success``, ``error_category``,
  ``error_code``, ``client_id``) using the existing structlog setup.
- **Capabilities:** every tool carries a ``capabilities`` tag in its
  MCP metadata (today all ``read:design_system``) so a richer authz
  model can attach later without re-shaping the public surface.

Authentication is bearer-token via ``Authorization: Bearer <API_AUTH_TOKEN>``,
matching the gate on ``/api/design-system/*``. The check is enforced by a
tiny ASGI middleware that wraps the mounted app; without a valid header
every request — including the sibling ``/health`` endpoint — gets 401.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

import asyncpg
import structlog
from fastapi import FastAPI, Request
from mcp.server.fastmcp import FastMCP
from pydantic import Field
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.types import Scope

from neura.design_system.deleters import (
    BlockDeleter,
    FlowPageRemover,
    ScreenSectionRemover,
    SectionComponentRemover,
    SequenceStepRemover,
    TokenDeleter,
)
from neura.design_system.doc_registry import (
    DOC_BY_SLUG,
    DOC_REGISTRY,
    DocEntry,
)
from neura.design_system.inputs import (
    ALL_CREATE_INPUTS,
    ActionCreate,
    BlockCodeWriteInput,
    ComponentCreate,
    FlowCreate,
    FlowFlowAdd,
    FlowPageAdd,
    PageCreate,
    PromotePrototypeToCanonical,
    PrototypeFeedbackInput,
    ScreenCreate,
    ScreenSectionAdd,
    SectionComponentAdd,
    SectionCreate,
    SeedBlockGraph,
    SequenceCreate,
    SequenceStepAdd,
    SetChildrenInput,
    ShotgunLaunchInput,
    SubmitForReview,
    TokenCreate,
    TokenUpdate,
)
from neura.design_system.pool import (
    DesignSystemNotConfiguredError,
    get_pool,
    pool_status,
)
from neura.design_system.repositories import (
    ActionsRepo,
    BlockCodeRepo,
    ComponentsRepo,
    FlowsRepo,
    PagesRepo,
    PrototypeFeedbackRepo,
    PrototypeRunsRepo,
    PrototypesRepo,
    ScreensRepo,
    SectionsRepo,
    SequencesRepo,
    TokensRepo,
)
from neura.design_system.writers import (
    ActionsWriter,
    BlockCodeWriter,
    ComponentsWriter,
    FlowFlowWriter,
    FlowPageWriter,
    FlowsWriter,
    PagesWriter,
    PrototypeFeedbackWriter,
    PrototypeWriter,
    ScreenSectionWriter,
    ScreensWriter,
    SectionComponentWriter,
    SectionsWriter,
    SeedBlockGraphWriter,
    SequenceStepWriter,
    SequencesWriter,
    SetChildrenWriter,
    SubmitForReviewWriter,
    TokensWriter,
    UpdateTokenWriter,
    WriterError,
)

# Shared auth + instrumentation (promoted to ``neura.server.mcp_auth`` so
# the agent-workbench MCP servers can share the same gate). Underscore-
# prefixed aliases keep the historical mcp_module._symbol contract tests
# rely on.
from neura.server.mcp_auth import (
    AuthOutcome as _AuthOutcome,
)
from neura.server.mcp_auth import (
    BearerAuthASGIMiddleware as _BearerAuthASGIMiddleware,
)
from neura.server.mcp_auth import (
    ErrorCategory,  # noqa: F401 — re-export
    MCPToolError,
)
from neura.server.mcp_auth import (
    check_bearer_token as _check_bearer_token_shared,
)
from neura.server.mcp_auth import (
    classify_bearer as _classify_bearer_shared,
)
from neura.server.mcp_auth import (
    client_id_from_scope as _client_id_from_scope,  # noqa: F401 — public for tests
)
from neura.server.mcp_auth import (
    client_ip as _client_ip,  # noqa: F401 — public for tests
)
from neura.server.mcp_auth import (
    current_scope as _current_scope,
)
from neura.server.mcp_auth import (
    current_scope_var as _request_scope_var,  # noqa: F401 — public for tests
)
from neura.server.mcp_auth import (
    default_lookup_user_by_token as _default_lookup_user_by_token,
)
from neura.server.mcp_auth import (
    instrumented as _instrumented_shared,
)
from neura.server.mcp_auth import (
    new_correlation_id as _new_correlation_id,  # noqa: F401 — public for tests
)
from neura.server.mcp_auth import (
    now_iso as _now_iso,
)
from neura.server.mcp_auth import (
    scope_key_auth as _scope_key_auth,
)
from neura.server.mcp_auth import (
    unauthorized_response as _unauthorized_response_shared,
)

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Per-server log namespace + auth shims over the shared module
# ---------------------------------------------------------------------------

_LOG_EVENT = "design_system_mcp"
_LOG_TOOL_EVENT = "design_system_mcp.tool"
_AUTH_REALM = "neura-design-system"


def _module_logger() -> Any:
    """Re-resolve this module's ``logger`` attribute lazily.

    Lets tests monkeypatch ``mcp_module.logger`` and have the override
    flow through to log lines emitted by the shared mcp_auth helpers.
    """
    import sys

    return sys.modules[__name__].logger


async def _lookup_user_by_token(scope: Scope, token: str) -> Any | None:
    """Per-user token lookup. Kept local so tests can monkeypatch it.

    Delegates to :func:`neura.server.mcp_auth.default_lookup_user_by_token`
    with this module's logger so events land in the ``design_system_mcp``
    namespace.
    """
    return await _default_lookup_user_by_token(
        scope, token, log_event=_LOG_EVENT, log=_module_logger
    )


async def _classify_bearer(scope: Scope) -> tuple[_AuthOutcome, dict[str, Any] | None]:
    """Design-system-flavoured bearer classification (own log namespace).

    Routes the per-user token lookup through this module's
    :func:`_lookup_user_by_token` so test monkeypatches take effect.
    """
    return await _classify_bearer_shared(
        scope,
        log_event=_LOG_EVENT,
        log=_module_logger,
        lookup_user_by_token=_lookup_user_by_token,
    )


async def _check_bearer_token(scope: Scope) -> bool:
    """Return True iff the request carries a valid bearer token."""
    return await _check_bearer_token_shared(
        scope,
        log_event=_LOG_EVENT,
        log=_module_logger,
        lookup_user_by_token=_lookup_user_by_token,
    )


class BearerAuthASGIMiddleware(_BearerAuthASGIMiddleware):
    """Design-system-flavoured bearer middleware (log namespace + realm)."""

    def __init__(self, app: Any) -> None:
        super().__init__(
            app,
            log_event=_LOG_EVENT,
            realm=_AUTH_REALM,
            log=_module_logger,
            lookup_user_by_token=_lookup_user_by_token,
        )


def _instrumented(tool_name: str) -> Any:
    """Design-system instrumentation decorator (own log namespace)."""
    return _instrumented_shared(tool_name, log_event=_LOG_TOOL_EVENT, log=_module_logger)


def _authorize_write_or_raise() -> dict[str, Any]:
    """Gate every ``create_*`` / ``add_*`` write tool.

    A thin wrapper over :func:`neura.server.mcp_auth.authorize_write_or_raise`
    that reads the scope through this module's :func:`_current_scope` alias —
    so monkeypatching ``mcp_module._current_scope`` in unit tests still
    overrides the auth context the gate sees.

    Three rejection branches, each raising :class:`MCPToolError`:

    - No auth context at all — treat as shared-token equivalent →
      ``write_requires_user_token``.
    - Shared-token auth — rejected with ``write_requires_user_token``.
    - Per-user auth missing ``email`` — ``write_requires_user_token``.
    """
    scope = _current_scope()
    ctx = scope.get(_scope_key_auth()) if isinstance(scope, dict) else None
    if not isinstance(ctx, dict):
        raise MCPToolError(
            category="client",
            code="write_requires_user_token",
            message=(
                "Writes require an authenticated per-user token. "
                "Mint one at /settings/api-keys and send it as the bearer."
            ),
        )
    if ctx.get("kind") != "user":
        raise MCPToolError(
            category="client",
            code="write_requires_user_token",
            message=(
                "Writes are not allowed via the shared service token. "
                "Use a per-user token from /settings/api-keys."
            ),
        )
    email = ctx.get("email")
    if not isinstance(email, str) or not email:
        raise MCPToolError(
            category="client",
            code="write_requires_user_token",
            message=("Authenticated per-user token is missing an email — cannot stamp created_by."),
        )
    return ctx


# ---------------------------------------------------------------------------
# Public capability tags (all ``read:*`` today; structure ready for ``write:*``)
# ---------------------------------------------------------------------------

CAP_READ_DESIGN_SYSTEM = "read:design_system"
"""Capability tag attached to every read-only tool.

The shared ``API_AUTH_TOKEN`` and per-user tokens both grant this
capability. A future per-token authz layer can attach more granular
capabilities (``read:components``, ``read:tokens``, …) without changing
the tool surface — today every read carries this single tag."""

CAP_WRITE_DESIGN_SYSTEM = "write:design_system"
"""Capability tag attached to every create_* / add_* tool.

Per the runtime gate (:func:`_authorize_write_or_raise`), this capability
is granted ONLY to per-user tokens. The shared ``API_AUTH_TOKEN`` cannot
exercise these tools even though the bearer-auth middleware accepts it
for reads. The tag is purely advertising at the tool-meta layer; the
enforcement is the runtime auth check."""

CAP_REFRESH_DESIGN_SYSTEM = "refresh:design_system"
"""Capability tag attached to the ``refresh_views`` operations tool.

Refresh is a write-adjacent action (mutates the materialized view
snapshot, not the base tables) and is gated through the same per-user
token check as create/add writes. It is split into its own capability
so clients can advertise "I can refresh" separately from "I can write" —
useful when a future role wants to refresh on a cron without holding
broader write authority."""

# ---------------------------------------------------------------------------
# Input limits (audit item #2 / #5 — hard caps on every tool)
# ---------------------------------------------------------------------------

_MAX_LIMIT = 200
"""Hard upper bound on any ``limit`` parameter. The Pydantic
``Field(le=_MAX_LIMIT)`` validator enforces this before the body runs."""

_MAX_QUERY_LEN = 500
"""Hard upper bound on free-text ``query`` parameters."""

LimitInt = Annotated[int, Field(default=20, ge=1, le=_MAX_LIMIT)]
"""20 by default; 1..200 inclusive."""

ListLimitInt = Annotated[int, Field(default=50, ge=1, le=_MAX_LIMIT)]
"""50 by default for paginated list tools; 1..200 inclusive."""

OffsetInt = Annotated[int, Field(default=0, ge=0)]
"""Non-negative offset."""

QueryStr = Annotated[str, Field(min_length=1, max_length=_MAX_QUERY_LEN)]
"""Non-empty free-text search query, max 500 chars."""

# Where the committed copies of the schema docs live. They ship with the
# Neura wheel so the MCP server can serve them as resources without
# touching the developer's filesystem.
_DOCS_DIR = Path(__file__).resolve().parent / "docs"
_SCHEMA_V2_PATH = _DOCS_DIR / "schema_v2.md"
_AGENT_GUIDE_PATH = _DOCS_DIR / "agent_guide.md"
_SCHEMA_DOCS_JSON_PATH = _DOCS_DIR / "schema_docs.json"
_CLIENT_SETUP_PATH = _DOCS_DIR / "MCP_CLIENT_SETUP.md"


def _load_public_setup_md() -> tuple[str | None, str | None]:
    """Load the public MCP client-setup markdown at import time.

    Returns ``(content, error_reason)``. The body is served unauthenticated
    at ``GET /mcp/design-system/setup`` so remote agents can discover how
    to configure the MCP server (including where to mint a bearer token)
    without already holding credentials.

    A missing or unreadable file degrades the public route to a 503 with
    a plain-text body — it never crashes module import.
    """
    try:
        body = _CLIENT_SETUP_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        reason = f"{type(exc).__name__}: {exc}"
        logger.warning(
            "design_system_mcp.public_setup.load_failed",
            path=str(_CLIENT_SETUP_PATH),
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return None, reason
    if not body.strip():
        logger.warning(
            "design_system_mcp.public_setup.empty",
            path=str(_CLIENT_SETUP_PATH),
        )
        return None, "file is empty"
    return body, None


_PUBLIC_SETUP_MD, _PUBLIC_SETUP_ERROR = _load_public_setup_md()
"""Module-level cached copy of ``MCP_CLIENT_SETUP.md``. ``None`` when the
file failed to load — the public route falls back to a 503 in that case.
"""


# ---------------------------------------------------------------------------
# Schema-docs index (loaded once at module import time)
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _schema_docs_index() -> dict[str, Any]:
    """Read the committed schema-docs.json and flatten it into a search index.

    Returns a dict with three keys:

    - ``raw``: the full parsed JSON, for the ``design-system://field-docs``
      resource. ``None`` when load failed.
    - ``fields``: a flat list of ``{table, field, description, type,
      required, constraints}`` records to support
      :func:`search_schema_docs` and :func:`get_schema_field`. Empty
      list when load failed.
    - ``loaded``: ``True`` iff the file parsed cleanly; ``False`` when
      it was missing or malformed (in which case the dependent tools
      degrade to empty results rather than crashing).

    Cached for the lifetime of the process; the file is committed to the
    repo and only changes via a deploy.
    """
    try:
        raw = json.loads(_SCHEMA_DOCS_JSON_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        # Audit item #3: fail-safe. A broken schema-docs.json should
        # NOT crash the module import. Log loudly so the gap is
        # noticed in startup logs, and return an empty index so
        # search_schema_docs / get_schema_field return [] / None.
        logger.warning(
            "design_system_mcp.schema_docs.load_failed",
            path=str(_SCHEMA_DOCS_JSON_PATH),
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return {"raw": None, "fields": [], "loaded": False}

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
    return {"raw": raw, "fields": fields, "loaded": True}


@lru_cache(maxsize=256)
def _cached_schema_field(table: str, field: str) -> dict[str, Any] | None:
    """Memoized field lookup. The JSON is immutable per process, so
    repeated ``get_schema_field`` calls hit this cache instead of
    re-scanning the flattened index.
    """
    idx = _schema_docs_index()
    for rec in idx["fields"]:
        if rec.get("table") == table and rec.get("field") == field:
            return rec
    return None


# Trigger an early load on import so a broken file is surfaced at app
# startup, not on the first agent request. The helper above never raises,
# so a broken file degrades the offline tools rather than crashing the
# whole MCP server.
_schema_docs_index()


async def _check_pool_breaker() -> None:
    """Circuit-breaker guard before any DB-touching tool runs.

    Returns silently when the pool is healthy. Raises
    :class:`MCPToolError` (category=external, code=db_unavailable) when
    the pool is unconfigured or already closing — so tools never end up
    blocking on a dead connection or surfacing a generic 5xx.
    """
    try:
        pool = await get_pool()
    except DesignSystemNotConfiguredError as exc:
        raise MCPToolError(
            category="external",
            code="db_not_configured",
            message=("DESIGN_SYSTEM_DATABASE_URL is not configured on the Neura deployment."),
            retry_after_s=60,
        ) from exc

    is_closing = getattr(pool, "is_closing", None)
    if callable(is_closing) and is_closing():
        raise MCPToolError(
            category="external",
            code="db_unavailable",
            message="The design-system database pool is closing.",
            retry_after_s=5,
        )


def _writer_error_to_tool_error(exc: WriterError) -> MCPToolError:
    """Lift a :class:`WriterError` into the public :class:`MCPToolError`.

    The two share the same ``(category, code, message)`` triple shape,
    so this is essentially a typed re-wrap. We keep the two error types
    distinct because writers shouldn't have to import from the MCP
    server module (avoids a cycle), and the tool layer is the only
    place that needs to construct an ``MCPToolError`` for write paths.

    The category passthrough preserves "client" vs "server" semantics
    so the tool's instrumented logger can attribute the failure
    correctly.
    """
    # mypy can't narrow ``str`` → ``ErrorCategory`` here; the caller
    # below knows writers only ever emit "client" or "server".
    category: ErrorCategory = exc.category if exc.category in ("client", "server") else "server"  # type: ignore[assignment]
    # Deleters stamp a ``references`` attribute on the WriterError when
    # a hard delete hits an inbound FK; surface it onto the public
    # response so the caller knows which remove_* tool to run.
    details: dict[str, Any] | None = None
    refs = getattr(exc, "references", None)
    if refs is not None:
        details = {"references": refs}
    return MCPToolError(category=category, code=exc.code, message=exc.message, details=details)


# ---------------------------------------------------------------------------
# FastMCP instance + tool registration
# ---------------------------------------------------------------------------


_DEFAULT_STATUS = "approved"
"""Per AGENT_DB_GUIDE.md: 'an agent doing UI composition should ONLY trust
rows with status='approved'.' We default to that and let callers override
when they explicitly want drafts."""


_INCLUDE_DRAFTS_STATUSES: list[str] = ["approved", "draft"]
"""The widened status set when a tool is called with ``include_drafts=True``.

Deliberately NOT ``proposed`` / ``rejected`` / ``deprecated`` — those carry
distinct workflow meaning (under-review, blocked, retired) and should not
leak through the drafts opt-in. Callers that genuinely want one of those
states pass an explicit ``status=...`` instead, which always wins."""


def _resolve_status_filter(
    status: str | None,
    include_drafts: bool,
) -> str | list[str] | None:
    """Compute the repo-level ``status`` filter for a tool invocation.

    Resolution rules:

    1. If ``status`` is anything other than the safe default
       (``"approved"``), the explicit value wins — power users can still
       narrow to a single status (or ``None`` to see everything) without
       the flag interfering.
    2. Otherwise, if ``include_drafts=True``, widen to
       ``["approved", "draft"]``.
    3. Otherwise, keep the safe default (``"approved"``).

    This keeps ``include_drafts`` a pure opt-in that never overrides an
    explicit caller-supplied status.
    """
    if status != _DEFAULT_STATUS:
        return status
    if include_drafts:
        return _INCLUDE_DRAFTS_STATUSES
    return _DEFAULT_STATUS


_CAPS_META = {"capabilities": [CAP_READ_DESIGN_SYSTEM]}
"""Default tool metadata for every read tool."""

_CAPS_WRITE_META = {"capabilities": [CAP_WRITE_DESIGN_SYSTEM]}
"""Tool metadata for every write tool (create_* / add_*).

Carries only the write capability; reads through the same connection
authority happen via separate tools. Splitting the meta lets clients
filter the tool list by capability (``tool.meta["capabilities"]``) and
hide writes from agents that only hold a shared token."""

_CAPS_REFRESH_META = {"capabilities": [CAP_REFRESH_DESIGN_SYSTEM]}
"""Tool metadata for the ``refresh_views`` tool.

Distinct from ``_CAPS_WRITE_META`` so a client UI can hide refresh
from "writer" agents and show it only to "operator" agents — even
though today the runtime gate is identical to the write gate."""

# ---------------------------------------------------------------------------
# Materialized-view registry for refresh_views
# ---------------------------------------------------------------------------

ViewKind = Literal["component", "section", "screen", "page", "flow"]
"""The five materialized views ``refresh_views`` knows about. Mirrors the
``*_full`` views queried by ``list_<kind>`` / ``search_*`` read tools."""

_REFRESHABLE_VIEWS: dict[str, str] = {
    "component": "component_full",
    "section": "section_full",
    "screen": "screen_full",
    "page": "page_full",
    "flow": "flow_full",
}
"""Mapping from public ``kind`` to the SQL view name. Public kind names
match the singular block kinds (the same shape ``list_block_schemas``
returns) rather than the ``_full`` suffix so callers don't need to know
the schema-side naming."""

_MAX_REFRESH_KINDS = 5
"""Defensive cap on how many distinct kinds a single ``refresh_views``
call may request. We only have 5 views today, so anything beyond is a
caller bug (duplicate values, accidental list-of-lists, etc.)."""


def _build_mcp() -> FastMCP:
    """Build the FastMCP instance with every tool and resource registered.

    Factored out so tests can build a fresh server without import-time
    side effects.
    """
    from mcp.server.transport_security import TransportSecuritySettings

    from neura.design_system.config import get_design_system_settings

    # FastMCP defaults to DNS-rebinding protection that only accepts
    # 127.0.0.1 / localhost / [::1] as Host. In production the request
    # arrives with Host: api.neura.abhirupghosh.com (or the Railway-generated
    # alias), so we widen the allow-list via env-driven settings.
    allowed_hosts = list(get_design_system_settings().mcp_allowed_hosts)
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        # Don't restrict Origin — MCP clients are CLIs without an
        # Origin header; relying on bearer auth instead.
        allowed_origins=[],
    )

    mcp = FastMCP(
        name="neura-design-system",
        instructions=(
            "Read-only access to the Neura design-system Postgres. "
            "Default status filter is 'approved' — pass include_drafts=true "
            "to also see AI-authored 'draft' rows that haven't been "
            "human-reviewed yet (today every block is status='draft' "
            "during bootstrap, so most agents will want this flag set). "
            "Pass status=None explicitly to ignore the status gate "
            "entirely. Slugs are kebab-case and stable; use them as your "
            "primary handle. Tool errors are returned as structured "
            "{error: {category, code, message, retry_after_s?, correlation_id?}} "
            "objects; check for an 'error' key on every response."
        ),
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
    )

    # ------------------------------------------------------------------
    # Block tools (component / section / screen / page / flow)
    # ------------------------------------------------------------------

    @mcp.tool(
        description="Lexical ILIKE search over a component's prose fields.",
        meta=_CAPS_META,
    )
    @_instrumented("search_components")
    async def search_components(
        query: QueryStr,
        category: str | None = None,
        status: str | None = _DEFAULT_STATUS,
        include_drafts: bool = False,
        limit: LimitInt = 20,
    ) -> list[dict[str, Any]]:
        """Search components by capability using lexical ILIKE matching.

        Matches against ``when_used``, ``how_behaves``, and ``information``
        — the agent-facing prose fields. Use this as the lexical fallback
        until embeddings are populated.

        Args:
            query: Free-text capability description, e.g. ``"date picker"``.
                1..500 characters.
            category: Optional ``component_category`` filter (one of
                ``form``, ``navigation``, ``feedback``, ``data_display``,
                ``layout``, ``overlay``, ``utility``, ``typography``,
                ``media``, ``disclosure``, ``action``).
            status: Defaults to ``"approved"`` (the only rows an agent
                should trust). Pass ``None`` to ignore the status gate.
            include_drafts: When ``True``, returns rows whose ``status``
                is either ``approved`` or ``draft`` (AI-authored prose
                that hasn't been human-reviewed yet). Default ``False``
                returns only ``approved`` rows. An explicit
                ``status=...`` always wins over this flag.
            limit: Maximum rows to return (1..200, default 20).

        Returns:
            List of ``{slug, name, category, status, when_used}`` summaries.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        effective_status = _resolve_status_filter(status, include_drafts)
        rows = await ComponentsRepo(pool).list(
            status=effective_status, category=category, search=query
        )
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

    @mcp.tool(
        description="Fetch the denormalized component_full row by slug.",
        meta=_CAPS_META,
    )
    @_instrumented("get_component")
    async def get_component(slug: str) -> dict[str, Any]:
        """Return the full component row (component_full materialized view).

        Includes the four prose fields, the canonical screenshot URL, all
        prototypes, declared states, and revisions.

        Args:
            slug: Kebab-case component slug.

        Returns:
            The component_full record. Raises a structured
            ``client:not_found`` error when no row matches.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        row = await ComponentsRepo(pool).full(slug)
        if row is None:
            raise _not_found("component", slug)
        return _dump(row)  # type: ignore[return-value]

    @mcp.tool(description="Paginated list of components.", meta=_CAPS_META)
    @_instrumented("list_components")
    async def list_components(
        category: str | None = None,
        status: str | None = _DEFAULT_STATUS,
        include_drafts: bool = False,
        limit: ListLimitInt = 50,
        offset: OffsetInt = 0,
    ) -> dict[str, Any]:
        """Return a page of component summaries.

        Pagination: the next call uses ``offset=<next_offset>`` from the
        previous response's envelope. ``next_offset`` is ``null`` when
        there are no more pages.

        Args:
            category: Optional ``component_category`` filter.
            status: Defaults to ``"approved"``.
            include_drafts: When ``True``, returns rows whose ``status``
                is either ``approved`` or ``draft`` (AI-authored prose
                that hasn't been human-reviewed yet). Default ``False``
                returns only ``approved`` rows. An explicit
                ``status=...`` always wins over this flag.
            limit: Page size (1..200, default 50).
            offset: Page offset (>=0, default 0).

        Returns:
            ``{items, total, next_offset, limit, offset}`` envelope.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        effective_status = _resolve_status_filter(status, include_drafts)
        rows = await ComponentsRepo(pool).list(status=effective_status, category=category)
        return _paginate(
            rows,
            limit=limit,
            offset=offset,
            shape=lambda r: {
                "slug": r.slug,
                "name": r.name,
                "category": r.category,
                "status": r.status,
                "when_used": r.when_used,
            },
        )

    @mcp.tool(
        description="Fetch the section_full row (with nested components) by slug.",
        meta=_CAPS_META,
    )
    @_instrumented("get_section")
    async def get_section(slug: str) -> dict[str, Any]:
        """Return the section_full row with its nested components (slot + position).

        Args:
            slug: Section slug.

        Returns:
            The ``section_full`` record. ``client:not_found`` on miss.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        row = await SectionsRepo(pool).full(slug)
        if row is None:
            raise _not_found("section", slug)
        return _dump(row)  # type: ignore[return-value]

    @mcp.tool(description="Paginated list of sections.", meta=_CAPS_META)
    @_instrumented("list_sections")
    async def list_sections(
        status: str | None = _DEFAULT_STATUS,
        include_drafts: bool = False,
        limit: ListLimitInt = 50,
        offset: OffsetInt = 0,
    ) -> dict[str, Any]:
        """Return a page of section summaries. See ``list_components`` for pagination.

        Args:
            status: Defaults to ``"approved"``.
            include_drafts: When ``True``, returns rows whose ``status``
                is either ``approved`` or ``draft``. Default ``False``
                returns only ``approved`` rows. An explicit ``status=...``
                always wins over this flag.
            limit: Page size (1..200, default 50).
            offset: Page offset (>=0, default 0).
        """
        await _check_pool_breaker()
        pool = await get_pool()
        effective_status = _resolve_status_filter(status, include_drafts)
        rows = await SectionsRepo(pool).list(status=effective_status)
        return _paginate_blocks(rows, limit, offset)

    @mcp.tool(description="Fetch the screen_full row by slug.", meta=_CAPS_META)
    @_instrumented("get_screen")
    async def get_screen(slug: str) -> dict[str, Any]:
        """Return the screen_full row including its sections in order.

        Raises ``client:not_found`` on miss.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        row = await ScreensRepo(pool).full(slug)
        if row is None:
            raise _not_found("screen", slug)
        return _dump(row)  # type: ignore[return-value]

    @mcp.tool(description="Paginated list of screens.", meta=_CAPS_META)
    @_instrumented("list_screens")
    async def list_screens(
        status: str | None = _DEFAULT_STATUS,
        include_drafts: bool = False,
        limit: ListLimitInt = 50,
        offset: OffsetInt = 0,
    ) -> dict[str, Any]:
        """Return a page of screen summaries. See ``list_components`` for pagination.

        Args:
            status: Defaults to ``"approved"``.
            include_drafts: When ``True``, returns rows whose ``status``
                is either ``approved`` or ``draft``. Default ``False``
                returns only ``approved`` rows. An explicit ``status=...``
                always wins over this flag.
            limit: Page size (1..200, default 50).
            offset: Page offset (>=0, default 0).
        """
        await _check_pool_breaker()
        pool = await get_pool()
        effective_status = _resolve_status_filter(status, include_drafts)
        rows = await ScreensRepo(pool).list(status=effective_status)
        return _paginate_blocks(rows, limit, offset)

    @mcp.tool(description="Fetch the page_full row by slug.", meta=_CAPS_META)
    @_instrumented("get_page")
    async def get_page(slug: str) -> dict[str, Any]:
        """Return the page_full row including its screens (default first).

        Raises ``client:not_found`` on miss.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        row = await PagesRepo(pool).full(slug)
        if row is None:
            raise _not_found("page", slug)
        return _dump(row)  # type: ignore[return-value]

    @mcp.tool(description="Paginated list of pages.", meta=_CAPS_META)
    @_instrumented("list_pages")
    async def list_pages(
        status: str | None = _DEFAULT_STATUS,
        include_drafts: bool = False,
        limit: ListLimitInt = 50,
        offset: OffsetInt = 0,
    ) -> dict[str, Any]:
        """Return a page of page summaries. See ``list_components`` for pagination.

        Args:
            status: Defaults to ``"approved"``.
            include_drafts: When ``True``, returns rows whose ``status``
                is either ``approved`` or ``draft``. Default ``False``
                returns only ``approved`` rows. An explicit ``status=...``
                always wins over this flag.
            limit: Page size (1..200, default 50).
            offset: Page offset (>=0, default 0).
        """
        await _check_pool_breaker()
        pool = await get_pool()
        effective_status = _resolve_status_filter(status, include_drafts)
        rows = await PagesRepo(pool).list(status=effective_status)
        return _paginate_blocks(rows, limit, offset)

    @mcp.tool(description="Fetch the flow_full row by slug.", meta=_CAPS_META)
    @_instrumented("get_flow")
    async def get_flow(slug: str) -> dict[str, Any]:
        """Return the flow_full row including its pages in journey order.

        Raises ``client:not_found`` on miss.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        row = await FlowsRepo(pool).full(slug)
        if row is None:
            raise _not_found("flow", slug)
        return _dump(row)  # type: ignore[return-value]

    @mcp.tool(description="Paginated list of flows.", meta=_CAPS_META)
    @_instrumented("list_flows")
    async def list_flows(
        status: str | None = _DEFAULT_STATUS,
        include_drafts: bool = False,
        limit: ListLimitInt = 50,
        offset: OffsetInt = 0,
    ) -> dict[str, Any]:
        """Return a page of flow summaries. See ``list_components`` for pagination.

        Args:
            status: Defaults to ``"approved"``.
            include_drafts: When ``True``, returns rows whose ``status``
                is either ``approved`` or ``draft``. Default ``False``
                returns only ``approved`` rows. An explicit ``status=...``
                always wins over this flag.
            limit: Page size (1..200, default 50).
            offset: Page offset (>=0, default 0).
        """
        await _check_pool_breaker()
        pool = await get_pool()
        effective_status = _resolve_status_filter(status, include_drafts)
        rows = await FlowsRepo(pool).list(status=effective_status)
        return _paginate_flows(rows, limit, offset)

    # ------------------------------------------------------------------
    # Tokens
    # ------------------------------------------------------------------

    @mcp.tool(
        description="List design tokens, optionally filtered by family.",
        meta=_CAPS_META,
    )
    @_instrumented("list_tokens")
    async def list_tokens(
        family: str | None = None,
        status: str | None = _DEFAULT_STATUS,  # noqa: ARG001 — kept for API stability
    ) -> list[dict[str, Any]]:
        """Return design tokens. The table is currently empty — expect ``[]``.

        Args:
            family: Optional ``token_family`` filter (one of ``color``,
                ``spacing``, ``typography``, ``radius``, ``shadow``,
                ``motion``, ``opacity``, ``z_index``, ``breakpoint``,
                ``icon``).
            status: Accepted for API symmetry with the other ``list_*``
                tools but silently ignored — the production
                ``design_tokens`` table has no ``status`` column (tokens
                are an append-only registry).

        Returns:
            List of token records, or ``[]`` when no tokens are seeded.
        """
        await _check_pool_breaker()
        if family is None:
            return []
        pool = await get_pool()
        rows = await TokensRepo(pool).list_by_family(family)
        return [_dump(r) for r in rows if _dump(r) is not None]

    @mcp.tool(
        description="Fetch a single design token by family + name.",
        meta=_CAPS_META,
    )
    @_instrumented("get_token")
    async def get_token(family: str, name: str) -> dict[str, Any]:
        """Return a single token row.

        Raises a structured ``client:not_found`` error when no row matches,
        for consistency with every other ``get_*`` tool. (Previously this
        tool returned ``None`` on miss, which the FastMCP serializer
        wrapped as ``{"result": null}`` while errors from elsewhere
        surfaced as a flat ``{"error": ...}`` envelope — clients had to
        special-case ``get_token``. The behaviour is now uniform.)
        """
        await _check_pool_breaker()
        pool = await get_pool()
        row = await TokensRepo(pool).get(family, name)
        if row is None:
            raise _not_found("token", f"{family}/{name}")
        return _dump(row)  # type: ignore[return-value]

    @mcp.tool(
        description="List token families present in the database.",
        meta=_CAPS_META,
    )
    @_instrumented("list_token_families")
    async def list_token_families() -> list[str]:
        """Return the distinct token families that currently have rows.

        Today this returns ``[]`` because no tokens are seeded.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        return await TokensRepo(pool).list_families()

    # ------------------------------------------------------------------
    # Sequences
    # ------------------------------------------------------------------

    @mcp.tool(description="List action sequences.", meta=_CAPS_META)
    @_instrumented("list_sequences")
    async def list_sequences(
        status: str | None = _DEFAULT_STATUS,
        include_drafts: bool = False,
    ) -> list[dict[str, Any]]:
        """Return action_sequences summaries.

        Args:
            status: Defaults to ``"approved"``.
            include_drafts: When ``True``, returns rows whose ``status``
                is either ``approved`` or ``draft``. Default ``False``
                returns only ``approved`` rows. An explicit ``status=...``
                always wins over this flag.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        effective_status = _resolve_status_filter(status, include_drafts)
        rows = await SequencesRepo(pool).list(status=effective_status)
        return [_dump(r) for r in rows if _dump(r) is not None]

    @mcp.tool(description="Fetch an action sequence and its step tree.", meta=_CAPS_META)
    @_instrumented("get_sequence")
    async def get_sequence(slug: str) -> dict[str, Any]:
        """Return the action sequence row plus its ordered ``sequence_steps``.

        Steps are returned as a flat list ordered by (parent_step_id,
        position). Walk the tree by grouping on ``parent_step_id``.
        Raises ``client:not_found`` on miss.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        repo = SequencesRepo(pool)
        seq = await repo.get(slug)
        if seq is None:
            raise _not_found("sequence", slug)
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
        meta=_CAPS_META,
    )
    @_instrumented("get_canonical_image")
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
            A null result here is a soft miss — agents commonly probe
            slugs before composing UI, so this stays non-fatal.
        """
        await _check_pool_breaker()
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
    # Block code (migration 007)
    # ------------------------------------------------------------------

    @mcp.tool(
        description=(
            "Fetch the current source code for a (block, language) pair. "
            "Returns the is_current=true row or null. Use list_block_code "
            "to discover which languages exist for a block."
        ),
        meta=_CAPS_META,
    )
    @_instrumented("get_block_code")
    async def get_block_code(
        target_kind: str,
        slug: str,
        language: str,
    ) -> dict[str, Any] | None:
        """Resolve the current code row for a (block, language).

        Args:
            target_kind: One of component/section/screen/page/flow.
            slug: Slug of the block.
            language: One of react_tsx, html, css, tailwind.

        Returns:
            The BlockCode row as a JSON-safe dict, or None when the block
            is unknown / has no code in that language.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        target_id = await _resolve_block_id(pool, target_kind, slug)
        if target_id is None:
            return None
        row = await BlockCodeRepo(pool).current(target_kind, target_id, language)
        return _dump(row)

    @mcp.tool(
        description=(
            "List the current code rows (one per language) for a block. "
            "Drives the inspector 'Code tab' — returns all is_current rows "
            "for the block, sorted by language."
        ),
        meta=_CAPS_META,
    )
    @_instrumented("list_block_code")
    async def list_block_code(
        target_kind: str,
        slug: str,
    ) -> list[dict[str, Any]]:
        """All current-version code rows for a block, one per language."""
        await _check_pool_breaker()
        pool = await get_pool()
        target_id = await _resolve_block_id(pool, target_kind, slug)
        if target_id is None:
            return []
        rows = await BlockCodeRepo(pool).list_current_for_block(target_kind, target_id)
        return [_dump(r) for r in rows if _dump(r) is not None]

    @mcp.tool(
        description=(
            "Full version history (across all languages, or one if scoped). "
            "Newest first. Use to power diff / restore UI in the inspector."
        ),
        meta=_CAPS_META,
    )
    @_instrumented("list_block_code_history")
    async def list_block_code_history(
        target_kind: str,
        slug: str,
        language: str | None = None,
    ) -> list[dict[str, Any]]:
        """Every version for the block; optionally scoped to one language."""
        await _check_pool_breaker()
        pool = await get_pool()
        target_id = await _resolve_block_id(pool, target_kind, slug)
        if target_id is None:
            return []
        rows = await BlockCodeRepo(pool).list_for(target_kind, target_id, language)
        return [_dump(r) for r in rows if _dump(r) is not None]

    # NOTE: `get_block_code_by_id` was removed in PR-XXX after both the Codex
    # and Opus 4.7 audits flagged it as dead surface (Necessity 4/10): callers
    # already have `get_block_code(target_kind, slug, language)` for the current
    # row and `list_block_code_history(...)` for historical rows. The REST
    # endpoint `/api/design-system/code/{code_id}` is still available for the
    # frontend inspector. If a future scenario genuinely needs UUID-keyed access
    # over MCP, restore it deliberately rather than for symmetry.

    @mcp.tool(
        description=(
            "Upsert a new current version of (block, language) code. "
            "Per-user token required. The prior current row is flipped "
            "to is_current=false; the new row lands with parent_id set "
            "to the prior version. status defaults to 'draft'."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("set_block_code")
    async def set_block_code(
        target_kind: str,
        slug: str,
        language: str,
        source: str,
        status: str = "draft",
    ) -> dict[str, Any]:
        """Insert a new current-version code row.

        Args:
            target_kind: One of component/section/screen/page/flow.
            slug: Slug of the block.
            language: One of react_tsx, html, css, tailwind.
            source: Raw source code; non-empty, <= 200_000 chars.
            status: BlockStatus lifecycle state; defaults to ``"draft"``.

        Raises:
            client/write_requires_user_token: shared-token caller.
            client/not_found: block slug unknown.
            client/invalid_input: language outside the allowed set or
                source/status validation fails.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        target_id = await _resolve_block_id(pool, target_kind, slug)
        if target_id is None:
            raise _not_found(target_kind, slug)
        # Validate language up front so the writer doesn't have to translate
        # a raw PG CHECK violation into a friendly error.
        if language not in ("react_tsx", "html", "css", "tailwind"):
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=(
                    f"Unsupported language {language!r}. Allowed: react_tsx, html, css, tailwind."
                ),
            )
        try:
            payload = BlockCodeWriteInput(source=source, status=status)  # type: ignore[arg-type]
        except Exception as exc:  # noqa: BLE001 — surface pydantic error cleanly
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=str(exc),
            ) from exc
        async with pool.acquire() as conn:
            try:
                row = await BlockCodeWriter(conn).upsert_from_input(
                    target_kind=target_kind,
                    target_id=target_id,
                    language=language,
                    payload=payload,
                    created_by=ctx["email"],
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    # ------------------------------------------------------------------
    # Prototype shotgun (migration 008)
    # ------------------------------------------------------------------

    @mcp.tool(
        description=(
            "Launch a shotgun run that generates N image variants of a "
            "block. Per-user token required. Returns the pending run row "
            "immediately; the engine generates images in the background. "
            "Poll get_shotgun_run for status."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("trigger_shotgun")
    async def trigger_shotgun(
        target_kind: str,
        slug: str,
        count: int = 5,
        focus_prompt: str | None = None,
        parent_run_id: str | None = None,
        image_size: str | None = None,
    ) -> dict[str, Any]:
        """Schedule a shotgun batch for the named block.

        Args:
            target_kind: One of component/section/screen/page/flow.
            slug: Slug of the block to shotgun.
            count: Variants to generate (1..12, default 5).
            focus_prompt: Optional designer note steering the model.
            parent_run_id: Optional prior run id when this batch is an
                iteration of a previous shotgun (the engine threads it
                so lineage stays queryable).
            image_size: Optional override. One of 1024x1024,
                1024x1536, 1536x1024.

        Returns:
            The freshly-inserted PrototypeRun row (status=pending).
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        try:
            payload = ShotgunLaunchInput(
                count=count,
                focus_prompt=focus_prompt,
                parent_run_id=uuid.UUID(parent_run_id) if parent_run_id else None,
                image_size=image_size,
            )
        except Exception as exc:  # noqa: BLE001 — pydantic-or-value
            raise MCPToolError(category="client", code="invalid_input", message=str(exc)) from exc

        pool = await get_pool()
        engine = _build_shotgun_engine_or_raise(pool)
        try:
            row = await engine.launch(
                target_kind=target_kind,  # type: ignore[arg-type]
                slug=slug,
                count=payload.count,
                focus_prompt=payload.focus_prompt,
                parent_run_id=payload.parent_run_id,
                created_by=ctx["email"],
                image_size=payload.image_size,
            )
        except LookupError as exc:
            raise _not_found(target_kind, slug) from exc
        except ValueError as exc:
            raise MCPToolError(category="client", code="invalid_input", message=str(exc)) from exc

        # MCP tools have no FastAPI BackgroundTasks handle — schedule
        # the worker as a bare asyncio task. The engine catches all
        # failures and records them on the run row, so a fire-and-
        # forget here cannot leak an unhandled exception.
        run_id = row["id"]
        asyncio.create_task(engine.execute(run_id))  # noqa: RUF006 — fire-and-forget
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Fetch one shotgun run plus its image variants and reviewer "
            "feedback. Read access for any authenticated bearer."
        ),
        meta=_CAPS_META,
    )
    @_instrumented("get_shotgun_run")
    async def get_shotgun_run(run_id: str) -> dict[str, Any] | None:
        """Return the full denormalised run shape (run + variants + feedback)."""
        await _check_pool_breaker()
        pool = await get_pool()
        try:
            uid = uuid.UUID(run_id)
        except (TypeError, ValueError):
            return None
        row = await PrototypeRunsRepo(pool).get_with_variants(uid)
        return _dump(row)

    @mcp.tool(
        description="List all shotgun runs that targeted a block, newest first.",
        meta=_CAPS_META,
    )
    @_instrumented("list_shotgun_runs")
    async def list_shotgun_runs(target_kind: str, slug: str) -> list[dict[str, Any]]:
        """Every run for ``(target_kind, slug)``, newest first."""
        await _check_pool_breaker()
        pool = await get_pool()
        target_id = await _resolve_block_id(pool, target_kind, slug)
        if target_id is None:
            return []
        rows = await PrototypeRunsRepo(pool).list_for_block(target_kind, target_id)
        return [_dump(r) for r in rows if _dump(r) is not None]

    @mcp.tool(
        description=(
            "Upsert the caller's verdict on one prototype variant. "
            "Per-user token required — the row stamps user_id from the bearer. "
            "Vote may be 'thumbs_up', 'thumbs_down', or null."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("submit_prototype_feedback")
    async def submit_prototype_feedback(
        prototype_id: str,
        vote: str | None = None,
        rank: int | None = None,
        comment: str | None = None,
    ) -> dict[str, Any]:
        """Insert-or-update the caller's verdict for one variant."""
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        try:
            payload = PrototypeFeedbackInput(vote=vote, rank=rank, comment=comment)
        except Exception as exc:  # noqa: BLE001
            raise MCPToolError(category="client", code="invalid_input", message=str(exc)) from exc
        try:
            proto_uuid = uuid.UUID(prototype_id)
        except (TypeError, ValueError) as exc:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=f"prototype_id is not a valid UUID: {prototype_id!r}",
            ) from exc
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await PrototypeFeedbackWriter(conn).upsert(
                    prototype_id=proto_uuid,
                    user_id=ctx["email"],
                    vote=payload.vote,
                    rank=payload.rank,
                    comment=payload.comment,
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description="List every reviewer's verdict on one prototype variant.",
        meta=_CAPS_META,
    )
    @_instrumented("list_prototype_feedback")
    async def list_prototype_feedback(prototype_id: str) -> list[dict[str, Any]]:
        """Read all feedback rows for one variant, oldest first."""
        await _check_pool_breaker()
        pool = await get_pool()
        try:
            proto_uuid = uuid.UUID(prototype_id)
        except (TypeError, ValueError):
            return []
        rows = await PrototypeFeedbackRepo(pool).get_for_prototype(proto_uuid)
        return [_dump(r) for r in rows if _dump(r) is not None]

    # ------------------------------------------------------------------
    # Schema docs search (offline, no DB) — degrade-not-die when JSON missing
    # ------------------------------------------------------------------

    @mcp.tool(
        description="Substring search across the committed schema-docs.json.",
        meta=_CAPS_META,
    )
    @_instrumented("search_schema_docs")
    async def search_schema_docs(query: QueryStr, limit: LimitInt = 20) -> list[dict[str, Any]]:
        """Find schema fields whose name or description contains ``query``.

        Searches the committed ``schema-docs.json`` artifact. Loads the
        JSON once at module import; no DB roundtrip. If the JSON failed
        to load at startup this tool returns ``[]`` (see startup log for
        the underlying error).

        Args:
            query: Substring to match (case-insensitive) against the
                field name or description. 1..500 characters.
            limit: Maximum matches to return (1..200, default 20).

        Returns:
            List of ``{table, field, description, type, required,
            constraints}`` records.
        """
        idx = _schema_docs_index()
        if not idx.get("loaded"):
            return []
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

    @mcp.tool(
        description="Fetch the documentation for a single (table, field) pair.",
        meta=_CAPS_META,
    )
    @_instrumented("get_schema_field")
    async def get_schema_field(table: str, field: str) -> dict[str, Any] | None:
        """Return the docs for one field, or ``None``.

        Memoized via ``functools.lru_cache(maxsize=256)`` since the
        underlying JSON is immutable per process.
        """
        idx = _schema_docs_index()
        if not idx.get("loaded"):
            return None
        return _cached_schema_field(table, field)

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
        return _read_doc_safe(_SCHEMA_V2_PATH)

    @mcp.resource(
        "design-system://agent-guide",
        description="The agent navigation guide (AGENT_DB_GUIDE.md).",
        mime_type="text/markdown",
    )
    def agent_guide_resource() -> str:
        """Return the committed copy of ``AGENT_DB_GUIDE.md``."""
        return _read_doc_safe(_AGENT_GUIDE_PATH)

    @mcp.resource(
        "design-system://field-docs",
        description="Full schema-docs.json (per-field docs for every table).",
        mime_type="application/json",
    )
    def field_docs_resource() -> str:
        """Return the committed ``schema-docs.json`` as a string.

        Falls back to ``"{}"`` if the file failed to load at startup.
        """
        return _read_doc_safe(_SCHEMA_DOCS_JSON_PATH, fallback="{}")

    # ------------------------------------------------------------------
    # Doc bundle + schema introspection (offline, no DB)
    # ------------------------------------------------------------------

    @mcp.tool(
        description=(
            "Return the index of bundled docs (no slug) or the body of "
            "one doc (with slug). Six docs ship today: schema_overview, "
            "agent_db_guide, field_docs, mcp_client_setup, "
            "sequence_proposal, seed_first_sequence."
        ),
        meta=_CAPS_META,
    )
    @_instrumented("fetch_docs")
    async def fetch_docs(slug: str | None = None) -> dict[str, Any]:
        """Fetch the doc bundle index or a single doc body.

        Without ``slug``: returns ``{docs: [{slug, title, summary,
        length_chars}, ...]}`` so an agent can discover what's available.

        With ``slug``: returns ``{slug, title, content, content_type,
        source_path}`` where ``content`` is the raw markdown body (or
        the stringified JSON for ``field_docs``). ``content_type`` is
        either ``text/markdown`` or ``application/json`` so clients can
        branch on rendering.

        Unknown slug raises ``client:not_found``.
        """
        if slug is None or slug == "":
            return {"docs": [_doc_index_entry(entry) for entry in DOC_REGISTRY]}
        entry = DOC_BY_SLUG.get(slug)
        if entry is None:
            raise MCPToolError(
                category="client",
                code="not_found",
                message=(
                    f"No doc found for slug={slug!r}. "
                    f"Call fetch_docs() (no args) to list available slugs."
                ),
            )
        # Empty fallback for JSON is "{}" so consumers can json.loads() it
        # even when the source file failed to load. Markdown falls back to
        # "" — _read_doc_safe logs a warning in either case.
        fallback = "{}" if entry.content_type == "application/json" else ""
        body = _read_doc_safe(entry.source_path, fallback=fallback)
        return {
            "slug": entry.slug,
            "title": entry.title,
            "content": body,
            "content_type": entry.content_type,
            "source_path": entry.source_path.name,
        }

    @mcp.tool(
        description=(
            "Return the JSON Schema for one or every create-input kind. "
            "Use this BEFORE calling create_* / add_* to know which fields "
            "are required."
        ),
        meta=_CAPS_META,
    )
    @_instrumented("list_block_schemas")
    async def list_block_schemas(kind: str | None = None) -> dict[str, Any]:
        """Return JSON Schema for create-input kinds.

        Without ``kind``: returns ``{schemas: {kind: schema, ...}}`` for
        every supported kind — seven block creates (component / section /
        screen / page / flow / sequence / token) plus four link-table
        creates (section_component / screen_section / flow_page /
        sequence_step).

        With ``kind``: returns ``{kind, schema}`` for that one kind.
        Unknown kind raises ``client:not_found``.

        The returned JSON Schema reflects the **input** contract — fields
        the writer accepts, with their types, required flags, and string
        constraints. It deliberately does NOT include the ``status``
        field (writes are always ``draft``) or the ``created_by`` field
        (the writer stamps that from the authenticated user).
        """
        if kind is None or kind == "":
            return {
                "schemas": {
                    name: model.model_json_schema() for name, model in ALL_CREATE_INPUTS.items()
                }
            }
        model = ALL_CREATE_INPUTS.get(kind)
        if model is None:
            raise MCPToolError(
                category="client",
                code="not_found",
                message=(
                    f"No schema found for kind={kind!r}. "
                    f"Valid kinds: {sorted(ALL_CREATE_INPUTS.keys())}."
                ),
            )
        return {"kind": kind, "schema": model.model_json_schema()}

    # ------------------------------------------------------------------
    # Write tools — blocks
    # ------------------------------------------------------------------
    #
    # Every write tool follows the same arc:
    #
    #   1. _authorize_write_or_raise() — reject shared tokens.
    #   2. await _check_pool_breaker() — guard against a closed pool.
    #   3. acquire a connection from the pool.
    #   4. hand it to the writer; writer runs the INSERT + revisions
    #      inside one transaction.
    #   5. translate any WriterError into an MCPToolError; return the
    #      created row's dict.
    #
    # ``status`` is forced to draft inside the writer; the input model
    # has no ``status`` field, so a caller cannot supply one. Approvals
    # are a human UI action and never go through MCP.

    @mcp.tool(
        description=(
            "Create a draft component. Per-user token required; status is "
            "always 'draft'. Materialized views may lag a few minutes; "
            "use get_component(slug) for an immediate read-back."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("create_component")
    async def create_component(payload: ComponentCreate) -> dict[str, Any]:
        """Insert a new component row.

        Args:
            payload: Required ``slug``, ``name``, four prose fields;
                optional category / tags / storybook / paths / props.

        Returns:
            The created row in the shape of ``get_component`` (minus the
            ``component_full`` satellites, which require a separate
            ``REFRESH MATERIALIZED VIEW`` pass).

        Raises:
            client/write_requires_user_token: shared-token caller.
            client/slug_already_exists: duplicate slug.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await ComponentsWriter(conn).create(payload, created_by=ctx["email"])
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Create a draft section. Per-user token required. "
            "``parent_section_slug`` resolves to a section UUID; pass NULL for top-level."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("create_section")
    async def create_section(payload: SectionCreate) -> dict[str, Any]:
        """Insert a new section row.

        Raises:
            client/foreign_key_not_found: ``parent_section_slug`` unknown.
            client/slug_already_exists: duplicate slug.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await SectionsWriter(conn).create(payload, created_by=ctx["email"])
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Create a draft screen. Per-user token required. "
            "``page_slug`` resolves to a page UUID; pass NULL for an orphan screen."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("create_screen")
    async def create_screen(payload: ScreenCreate) -> dict[str, Any]:
        """Insert a new screen row.

        Raises:
            client/foreign_key_not_found: ``page_slug`` unknown.
            client/slug_already_exists: duplicate slug.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await ScreensWriter(conn).create(payload, created_by=ctx["email"])
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description="Create a draft page. Per-user token required.",
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("create_page")
    async def create_page(payload: PageCreate) -> dict[str, Any]:
        """Insert a new page row.

        Raises:
            client/slug_already_exists: duplicate slug.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await PagesWriter(conn).create(payload, created_by=ctx["email"])
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Create a draft flow. Per-user token required. Flows lack "
            "the four prose fields; supply persona / surface / criteria instead."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("create_flow")
    async def create_flow(payload: FlowCreate) -> dict[str, Any]:
        """Insert a new flow row.

        Raises:
            client/slug_already_exists: duplicate slug.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await FlowsWriter(conn).create(payload, created_by=ctx["email"])
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Create a draft action sequence. Per-user token required. "
            "(kind, slug) endpoint pairs resolve to UUIDs; both halves "
            "must be set together or both omitted."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("create_sequence")
    async def create_sequence(payload: SequenceCreate) -> dict[str, Any]:
        """Insert a new action_sequences row.

        Raises:
            client/foreign_key_not_found: ``starts_on_slug`` / ``ends_on_slug`` unknown.
            client/invalid_endpoint: one half of a (kind, slug) pair is missing.
            client/slug_already_exists: duplicate slug.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await SequencesWriter(conn).create(payload, created_by=ctx["email"])
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Create a design token. Per-user token required. Tokens are "
            "an append-only registry — they have NO status/version (unlike blocks). "
            "Uniqueness is on (family, name)."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("create_token")
    async def create_token(payload: TokenCreate) -> dict[str, Any]:
        """Insert a new design_tokens row.

        Raises:
            client/token_already_exists: duplicate (family, name).
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await TokensWriter(conn).create(payload, created_by=ctx["email"])
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Patch a design token by natural key (family, name). Per-user "
            "token required. Supports the same fields as the REST PATCH: "
            "value / description / usage_notes. Empty patch raises "
            "``empty_patch``; unknown (family, name) raises ``not_found``. "
            "Mirrors REST ``PATCH /api/design-system/tokens/{token_id}`` but "
            "keeps the natural-key shape consistent with every other MCP "
            "write tool."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("update_token")
    async def update_token(payload: TokenUpdate) -> dict[str, Any]:
        """Apply a partial update to a design_tokens row.

        Raises:
            client/empty_patch: ``patch`` is empty.
            client/not_found: no token at (family, name).
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await UpdateTokenWriter(conn).update(payload, updated_by=ctx["email"])
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    # ------------------------------------------------------------------
    # Lifecycle (NEURA-559): draft → proposed
    # ------------------------------------------------------------------

    @mcp.tool(
        description=(
            "Move a block from status='draft' to status='proposed' (submitted "
            "for human review). Per-user token required. Approval past "
            "'proposed' (to 'approved' / 'rejected') stays a human UI action — "
            "MCP cannot promote a row that far. Supported target_kinds: "
            "component / section / screen / page / flow / sequence. Tokens "
            "are NOT supported (no status column — they're an append-only "
            "registry). Re-submitting a row that's already past 'draft' "
            "raises ``invalid_state`` with the current status named in the "
            "message."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("submit_for_review")
    async def submit_for_review(payload: SubmitForReview) -> dict[str, Any]:
        """Lift the named block's status from draft → proposed.

        Raises:
            client/not_found: no block at (target_kind, slug).
            client/invalid_state: current status is not 'draft'. The message
                names the actual status so the caller can branch on it.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await SubmitForReviewWriter(conn).submit(payload, updated_by=ctx["email"])
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    # ------------------------------------------------------------------
    # Prototype promotion (NEURA-560): wrapper over REST PATCH
    # ------------------------------------------------------------------

    @mcp.tool(
        description=(
            "Promote a prototype variant to is_live_rendition=TRUE for its "
            "block. Per-user token required. Inside one transaction: demote "
            "any existing canonical row for the same (target_kind, target_id) "
            "and flip the named row to canonical. Idempotent — re-promoting "
            "the same row is a no-op for the demote step. Unknown "
            "``prototype_id`` raises ``not_found``."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("promote_prototype_to_canonical")
    async def promote_prototype_to_canonical(
        payload: PromotePrototypeToCanonical,
    ) -> dict[str, Any]:
        """Flip is_live_rendition=TRUE on one row, demote the prior canonical.

        Raises:
            client/not_found: unknown prototype_id.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn, conn.transaction():
            try:
                row = await PrototypeWriter(conn).promote_to_canonical(
                    payload.prototype_id, ctx["email"]
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    # ------------------------------------------------------------------
    # Bulk seed (NEURA-561)
    # ------------------------------------------------------------------

    @mcp.tool(
        description=(
            "Bulk-seed a block tree in one transaction. Per-user token "
            "required. Tree shape: ``{tokens, components, sections, "
            "screens, pages, flows, sequences}`` — each entry carries "
            "the same fields its individual ``create_*`` tool accepts, "
            "plus per-kind ``components`` / ``sections`` / ``pages`` / "
            "``flows`` / ``steps`` arrays that drive junction reconciliation. "
            "Idempotency: every block matches on natural key (slug; or "
            "(family, name) for tokens). A match becomes an UPDATE; a miss "
            "becomes an INSERT stamped ``status='draft'``. Re-running with "
            "the same ``idempotency_key`` short-circuits via the ``seed_runs`` "
            "table. ``dry_run=True`` returns the plan without writing. "
            "Supersedes the pre-PR-157 'deferred' bulk-seed workaround."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("seed_block_graph")
    async def seed_block_graph(payload: SeedBlockGraph) -> dict[str, Any]:
        """Apply (or dry-run) a full block-graph seed.

        Raises:
            client/foreign_key_not_found: any junction child slug doesn't
                resolve. The error names the offending pair.
            server/write_failed: an unexpected DB error rolled back the
                whole transaction.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                result = await SeedBlockGraphWriter(conn).seed(payload, seeded_by=ctx["email"])
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(result)

    # ------------------------------------------------------------------
    # Write tools — link tables
    # ------------------------------------------------------------------
    #
    # Link-table writers enforce dense, 1..N positions per parent. A gap
    # surfaces as ``position_not_dense`` with a suggested ``position=N+1``
    # so the agent can self-correct without a fresh density probe.

    @mcp.tool(
        description=(
            "Wire a component into a section at a given position. Per-user "
            "token required. Positions are dense 1..N within the parent."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("add_section_component")
    async def add_section_component(payload: SectionComponentAdd) -> dict[str, Any]:
        """Insert into ``section_components``.

        Raises:
            client/foreign_key_not_found: section or component slug unknown.
            client/position_taken: another row already at that position.
            client/position_not_dense: position would leave a gap.
        """
        _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await SectionComponentWriter(conn).create(payload)
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Wire a section into a screen at a given position. Per-user "
            "token required. Positions are dense 1..N within the parent."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("add_screen_section")
    async def add_screen_section(payload: ScreenSectionAdd) -> dict[str, Any]:
        """Insert into ``screen_sections``."""
        _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await ScreenSectionWriter(conn).create(payload)
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Wire a page into a flow at a given position. Per-user token "
            "required. Positions are dense 1..N within the flow."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("add_flow_page")
    async def add_flow_page(payload: FlowPageAdd) -> dict[str, Any]:
        """Insert into ``flow_pages``.

        ``transition_kind`` + ``transition_params`` fold into a single
        ``transitions`` JSONB blob on the row.
        """
        _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await FlowPageWriter(conn).create(payload)
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Nest a child flow under a parent flow at a given position. "
            "Per-user token required. ``branch_label`` partitions parallel "
            "branches under the same parent — positions are dense 1..N "
            "within each (parent, branch_label) bucket. Requires v2.3 "
            "schema (``flow_flows`` junction)."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("add_flow_flow")
    async def add_flow_flow(payload: FlowFlowAdd) -> dict[str, Any]:
        """Insert into ``flow_flows``.

        Raises:
            client/foreign_key_not_found: parent or child slug unknown.
            client/position_taken: already a row at that (parent, branch, position).
            client/position_not_dense: position would leave a gap.
        """
        _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await FlowFlowWriter(conn).create(payload)
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Append a step to an action sequence at a given position. "
            "Per-user token required. Positions are dense 1..N within a "
            "step group (siblings sharing parent_step_id)."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("add_sequence_step")
    async def add_sequence_step(payload: SequenceStepAdd) -> dict[str, Any]:
        """Insert into ``sequence_steps``."""
        _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await SequenceStepWriter(conn).create(payload)
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Reconcile a parent block's child list to a desired state in "
            "one transaction. **The preferred composition write** — covers "
            "add + update + remove + reorder atomically. The caller "
            "describes the desired children, the server computes the diff. "
            "Per-user token required.\n\n"
            "Supported (parent_kind, child_kind) pairs:\n"
            "  - ('section', 'component') → section_components\n"
            "  - ('screen', 'section') → screen_sections\n"
            "  - ('flow', 'page') → flow_pages\n"
            "  - ('flow', 'flow') → flow_flows (one branch_label per call)\n\n"
            "Match key: child slug. New slug → INSERT; same slug → UPDATE "
            "(slot_name, props_override, etc.); existing slug missing from "
            "input → DELETE. Position rewrites 1..N from the input order. "
            "Empty children list deletes every existing link under the "
            "parent. Use ``dry_run=True`` to preview the diff."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("set_children")
    async def set_children(payload: SetChildrenInput) -> dict[str, Any]:
        """Batch reconcile a parent's children to a desired state.

        Args:
            payload: ``SetChildrenInput`` carrying ``parent_kind``,
                ``parent_slug``, ``child_kind``, ``children`` (the desired
                list, ordered), and ``dry_run`` (default False).

        Returns:
            ``{added, updated, removed, reordered, dry_run, parent}``
            where ``added`` and ``updated`` are lists of full junction
            rows, ``removed`` is a list of UUID strings for deleted
            junctions, ``reordered`` is True when any position changed
            (including positions implicitly shifted by inserts / deletes),
            and ``parent`` carries the parent block's id / slug / name /
            kind for caller convenience.

        Raises:
            client/write_requires_user_token: shared-token caller.
            client/foreign_key_not_found: parent slug or any child slug unknown.
            client/invalid_input: unsupported (parent_kind, child_kind) pair,
                duplicate child slug, or per-child shape failed Pydantic
                validation. Also raised when flow→flow children mix
                branch_label values.
        """
        _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                result = await SetChildrenWriter(conn).reconcile(payload)
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(result)

    # ------------------------------------------------------------------
    # Actions (read + write) — needed so sequence_steps can reference
    # actions by id without an external bootstrap.
    # ------------------------------------------------------------------

    @mcp.tool(
        description=(
            "List actions, optionally scoped to one owner block. Pass "
            "``owner_kind`` + ``owner_slug`` to scope; omit both for the "
            "full table. Returns up to ``limit`` rows."
        ),
        meta=_CAPS_META,
    )
    @_instrumented("list_actions")
    async def list_actions(
        owner_kind: str | None = None,
        owner_slug: str | None = None,
        limit: ListLimitInt = 50,
    ) -> list[dict[str, Any]]:
        """List actions.

        Args:
            owner_kind: Optional block kind (``component`` / ``section`` /
                ``screen`` / ``page`` / ``flow`` / ``sequence``).
            owner_slug: When ``owner_kind`` is set, the owner's slug. Both
                must be present or absent — passing one without the other
                raises ``client:invalid_input``.
            limit: 1..200, default 50.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        if (owner_kind is None) != (owner_slug is None):
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=("owner_kind and owner_slug must be set together (or both omitted)."),
            )
        owner_id = None
        if owner_kind is not None and owner_slug is not None:
            owner_id = await _resolve_block_id(pool, owner_kind, owner_slug)
            if owner_id is None:
                raise _not_found(owner_kind, owner_slug)
        rows = await ActionsRepo(pool).list(owner_kind=owner_kind, owner_id=owner_id)
        return [_dump(r) for r in rows[:limit] if _dump(r) is not None]

    @mcp.tool(
        description="Fetch an action by its UUID.",
        meta=_CAPS_META,
    )
    @_instrumented("get_action")
    async def get_action(action_id: str) -> dict[str, Any]:
        """Return a single action row.

        Args:
            action_id: UUID of the action row (returned by ``create_action``
                or ``list_actions``).

        Raises:
            client/not_found: no action with that id.
            client/invalid_input: ``action_id`` is not a valid UUID.
        """
        await _check_pool_breaker()
        pool = await get_pool()
        try:
            parsed = uuid.UUID(action_id)
        except ValueError as exc:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message=f"action_id is not a valid UUID: {action_id!r}",
            ) from exc
        action = await ActionsRepo(pool).get(parsed)
        if action is None:
            raise MCPToolError(
                category="client",
                code="not_found",
                message=f"No action found for id={action_id!r}.",
            )
        return _dump(action)  # type: ignore[return-value]

    @mcp.tool(
        description=(
            "Create a structured action (click / submit / change / "
            "navigate / shortcut). Per-user token required. Actions are "
            "the named event vocabulary referenced by sequence_steps and "
            "state_transitions. Uniqueness is on (owner_kind, owner_id, name)."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("create_action")
    async def create_action(payload: ActionCreate) -> dict[str, Any]:
        """Insert a new actions row.

        Raises:
            client/foreign_key_not_found: ``owner_slug`` /
                ``destination_*_slug`` unknown.
            client/action_already_exists: duplicate
                ``(owner_kind, owner_id, name)``.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await ActionsWriter(conn).create(payload, created_by=ctx["email"])
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    # ------------------------------------------------------------------
    # Delete tools — block deletes (soft/hard) + link-table removes
    # ------------------------------------------------------------------
    #
    # Every delete tool follows the same arc:
    #
    #   1. _authorize_write_or_raise() — reject shared tokens.
    #   2. await _check_pool_breaker() — guard against a closed pool.
    #   3. acquire a connection and hand it to the deleter.
    #   4. translate any WriterError into an MCPToolError.
    #
    # Deletes default to SOFT mode (status='deprecated'); hard mode
    # requires hard=True and surfaces inbound FK conflicts as
    # ``client/foreign_key_referenced`` so the caller can run the
    # matching remove_* tool first.

    @mcp.tool(
        description=(
            "Soft-delete (default) or hard-delete a component by slug. "
            "Per-user token required. Soft delete sets status='deprecated'; "
            "hard delete issues DELETE FROM and surfaces FK violations as "
            "structured errors. Approved rows require force=True."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("delete_component")
    async def delete_component(
        slug: str,
        hard: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        """Delete a component row.

        Args:
            slug: Component slug.
            hard: Hard delete via DELETE FROM. Default ``False`` →
                ``UPDATE SET status='deprecated'``.
            force: Required when the target's status is ``approved``;
                bypasses the un-approval gate.

        Returns:
            ``{deleted, was_present, was_already_deprecated?, kind, slug,
              mode?, references?}`` envelope.

        Raises:
            client/write_requires_user_token: shared-token caller.
            client/approved_row_requires_force: approved row without force.
            client/foreign_key_referenced: hard delete blocked by inbound FK.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await BlockDeleter(conn).delete(
                    kind="component",
                    slug=slug,
                    hard=hard,
                    force=force,
                    deleted_by=ctx["email"],
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Soft-delete (default) or hard-delete a section by slug. "
            "Per-user token required. Approved rows require force=True."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("delete_section")
    async def delete_section(
        slug: str,
        hard: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        """Delete a section row. See :func:`delete_component`."""
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await BlockDeleter(conn).delete(
                    kind="section",
                    slug=slug,
                    hard=hard,
                    force=force,
                    deleted_by=ctx["email"],
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Soft-delete (default) or hard-delete a screen by slug. "
            "Per-user token required. Approved rows require force=True."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("delete_screen")
    async def delete_screen(
        slug: str,
        hard: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        """Delete a screen row."""
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await BlockDeleter(conn).delete(
                    kind="screen",
                    slug=slug,
                    hard=hard,
                    force=force,
                    deleted_by=ctx["email"],
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Soft-delete (default) or hard-delete a page by slug. "
            "Per-user token required. Approved rows require force=True."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("delete_page")
    async def delete_page(
        slug: str,
        hard: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        """Delete a page row."""
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await BlockDeleter(conn).delete(
                    kind="page",
                    slug=slug,
                    hard=hard,
                    force=force,
                    deleted_by=ctx["email"],
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Soft-delete (default) or hard-delete a flow by slug. "
            "Per-user token required. Approved rows require force=True."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("delete_flow")
    async def delete_flow(
        slug: str,
        hard: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        """Delete a flow row."""
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await BlockDeleter(conn).delete(
                    kind="flow",
                    slug=slug,
                    hard=hard,
                    force=force,
                    deleted_by=ctx["email"],
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Soft-delete (default) or hard-delete an action sequence by slug. "
            "Per-user token required. Approved rows require force=True. "
            "Hard delete is blocked by any sequence_steps rows; remove the "
            "steps first via remove_sequence_step."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("delete_sequence")
    async def delete_sequence(
        slug: str,
        hard: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        """Delete an action_sequences row."""
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await BlockDeleter(conn).delete(
                    kind="sequence",
                    slug=slug,
                    hard=hard,
                    force=force,
                    deleted_by=ctx["email"],
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Delete a design token by (family, name). Per-user token required. "
            "Tokens have no status column (the design_tokens table is an "
            "append-only registry per AGENT_DB_GUIDE §14), so deletes are always "
            "physical DELETEs. There is no soft/hard distinction and no "
            "approval gate to override — the response simply confirms removal."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("delete_token")
    async def delete_token(
        family: str,
        name: str,
    ) -> dict[str, Any]:
        """Delete a design_tokens row.

        Args:
            family: Token family (color / typography / ...).
            name: Token name within the family.

        Notes:
            Prior versions of this signature accepted ``hard`` and ``force``
            parameters for symmetry with ``delete_<block>`` — both were no-ops
            because the table has no status column. Both audits (Codex +
            Opus 4.7) flagged this as ceremony; the signature is now the
            minimal one-call form.
        """
        ctx = _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                # `hard=True` is passed unconditionally so the revision row
                # records the actual mutation honestly (mode="hard"); there
                # is no soft path for tokens.
                row = await TokenDeleter(conn).delete(
                    family=family,
                    name=name,
                    hard=True,
                    deleted_by=ctx["email"],
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    # ------------------------------------------------------------------
    # Link-table remove tools — re-densify positions in same transaction
    # ------------------------------------------------------------------

    @mcp.tool(
        description=(
            "Remove the link between a section and a component. Per-user "
            "token required. Re-densifies sibling positions in the same "
            "transaction so the 1..N invariant survives. Idempotent: "
            "missing link returns removed=false, was_present=false."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("remove_section_component")
    async def remove_section_component(
        section_slug: str,
        component_slug: str,
    ) -> dict[str, Any]:
        """Remove a section_components row."""
        _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await SectionComponentRemover(conn).remove(
                    section_slug=section_slug,
                    component_slug=component_slug,
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Remove the link between a screen and a section. Per-user "
            "token required. Re-densifies sibling positions."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("remove_screen_section")
    async def remove_screen_section(
        screen_slug: str,
        section_slug: str,
    ) -> dict[str, Any]:
        """Remove a screen_sections row."""
        _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await ScreenSectionRemover(conn).remove(
                    screen_slug=screen_slug,
                    section_slug=section_slug,
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Remove the link between a flow and a page. Per-user "
            "token required. Re-densifies sibling positions."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("remove_flow_page")
    async def remove_flow_page(
        flow_slug: str,
        page_slug: str,
    ) -> dict[str, Any]:
        """Remove a flow_pages row."""
        _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await FlowPageRemover(conn).remove(
                    flow_slug=flow_slug,
                    page_slug=page_slug,
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    @mcp.tool(
        description=(
            "Remove a sequence step by its row UUID (steps don't carry "
            "unique slugs within a sequence — fetch the id via "
            "get_sequence). Per-user token required. Re-densifies sibling "
            "positions within the (sequence, parent_step_id) group."
        ),
        meta=_CAPS_WRITE_META,
    )
    @_instrumented("remove_sequence_step")
    async def remove_sequence_step(
        sequence_slug: str,
        step_id: uuid.UUID,
    ) -> dict[str, Any]:
        """Remove a sequence_steps row."""
        _authorize_write_or_raise()
        await _check_pool_breaker()
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                row = await SequenceStepRemover(conn).remove(
                    sequence_slug=sequence_slug,
                    step_id=step_id,
                )
            except WriterError as exc:
                raise _writer_error_to_tool_error(exc) from exc
        return _stringify_uuids(row)

    # ------------------------------------------------------------------
    # Refresh tool — operational
    # ------------------------------------------------------------------

    @mcp.tool(
        description=(
            "Refresh the materialized views that back the read/list/get "
            "tools so recent creates surface immediately. Per-user token "
            "required. Without arguments, refreshes all five "
            "(component_full, section_full, screen_full, page_full, "
            "flow_full). Pass ``kinds`` to refresh a subset."
        ),
        meta=_CAPS_REFRESH_META,
    )
    @_instrumented("refresh_views")
    async def refresh_views(
        kinds: list[ViewKind] | None = None,
    ) -> dict[str, Any]:
        """Refresh one or more design-system materialized views.

        Each view is refreshed in its own short-lived connection acquired
        from the pool. The tool tries ``REFRESH MATERIALIZED VIEW
        CONCURRENTLY`` first (no read-side lock — readers see the old
        snapshot until commit). When Postgres rejects the concurrent
        path because the view has no unique index covering all its
        rows, we fall back to the plain ``REFRESH MATERIALIZED VIEW``
        which takes a brief AccessExclusiveLock — the response records
        ``mode="non_concurrent"`` in that case so callers can correlate
        a momentary read stall.

        Per-view errors are non-fatal: a refresh that raises any other
        ``asyncpg`` error is recorded with ``status="error"`` and the
        next view is attempted, so a single broken view never blocks
        the others.

        Args:
            kinds: Optional subset of view kinds to refresh. ``None``
                refreshes all five. Duplicates are de-duplicated. More
                than ``_MAX_REFRESH_KINDS`` distinct kinds is rejected
                with ``client:invalid_input``.

        Returns:
            ``{refreshed: [{view, mode, status, duration_ms, error?}, ...],
              total_ms, refreshed_at}``.

            ``mode`` is ``"concurrent"`` or ``"non_concurrent"``.
            ``status`` is ``"ok"`` or ``"error"``. ``error`` is present
            only when ``status="error"`` and carries the asyncpg error
            class name plus message.

        Raises:
            MCPToolError: ``client:write_requires_user_token`` for
                shared-token callers; ``client:invalid_input`` for a
                malformed kinds list; ``external:db_unavailable`` for
                a closed pool.
        """
        _authorize_write_or_raise()
        await _check_pool_breaker()

        # Resolve the requested kinds → view-name list.
        if kinds is None:
            target_kinds: list[str] = list(_REFRESHABLE_VIEWS.keys())
        else:
            # De-duplicate while preserving order so logs are deterministic.
            seen: set[str] = set()
            target_kinds = []
            for k in kinds:
                if k in seen:
                    continue
                seen.add(k)
                target_kinds.append(k)
            if not target_kinds:
                raise MCPToolError(
                    category="client",
                    code="invalid_input",
                    message="`kinds` must be non-empty when provided.",
                )
            if len(target_kinds) > _MAX_REFRESH_KINDS:
                raise MCPToolError(
                    category="client",
                    code="invalid_input",
                    message=(
                        f"`kinds` exceeds the cap of {_MAX_REFRESH_KINDS} "
                        f"distinct values ({len(target_kinds)} given)."
                    ),
                )
            unknown = [k for k in target_kinds if k not in _REFRESHABLE_VIEWS]
            if unknown:
                raise MCPToolError(
                    category="client",
                    code="invalid_input",
                    message=(
                        f"Unknown kinds {unknown!r}; valid kinds: "
                        f"{sorted(_REFRESHABLE_VIEWS.keys())}."
                    ),
                )

        pool = await get_pool()
        results: list[dict[str, Any]] = []
        t_total = time.perf_counter()
        for kind in target_kinds:
            view_name = _REFRESHABLE_VIEWS[kind]
            results.append(await _refresh_one_view(pool, kind=kind, view=view_name))
        total_ms = int((time.perf_counter() - t_total) * 1000)
        return {
            "refreshed": results,
            "total_ms": total_ms,
            "refreshed_at": _now_iso(),
        }

    return mcp


async def _refresh_one_view(
    pool: Any,
    *,
    kind: str,
    view: str,
) -> dict[str, Any]:
    """Refresh a single materialized view, isolating any per-view error.

    Acquires its own connection (vs. sharing across all five) so a
    failure on one doesn't poison the txn state of the next. Tries
    ``REFRESH MATERIALIZED VIEW CONCURRENTLY`` first; falls back to the
    blocking form when Postgres rejects the concurrent path because the
    view lacks a unique index.

    Returns one of:

    - ``{kind, view, mode: "concurrent", status: "ok", duration_ms}``
    - ``{kind, view, mode: "non_concurrent", status: "ok", duration_ms}``
    - ``{kind, view, mode, status: "error", duration_ms, error: {...}}``

    The function never raises — per-view failures are surfaced as the
    ``status="error"`` row so the parent ``refresh_views`` tool can
    still attempt the remaining views.
    """
    # Postgres only rejects ``REFRESH MATERIALIZED VIEW CONCURRENTLY``
    # when the view has no unique index that covers every row. The
    # error class is ``FeatureNotSupportedError`` (SQLSTATE 0A000) with
    # a message that includes "CONCURRENTLY".
    t0 = time.perf_counter()
    mode = "concurrent"
    try:
        async with pool.acquire() as conn:
            try:
                # asyncpg requires bare statements for DDL — no params.
                await conn.execute(f'REFRESH MATERIALIZED VIEW CONCURRENTLY "{view}"')
            except asyncpg.exceptions.FeatureNotSupportedError as exc:
                # Fall back to a blocking refresh. New connection so we
                # don't reuse one that might be in a bad txn state.
                if "CONCURRENTLY" not in str(exc).upper():
                    raise
                logger.info(
                    "design_system_mcp.refresh.fallback_non_concurrent",
                    view=view,
                    kind=kind,
                    reason=str(exc),
                )
                mode = "non_concurrent"
                async with pool.acquire() as conn2:
                    await conn2.execute(f'REFRESH MATERIALIZED VIEW "{view}"')
    except Exception as exc:  # noqa: BLE001 — we record any failure
        duration_ms = int((time.perf_counter() - t0) * 1000)
        logger.warning(
            "design_system_mcp.refresh.error",
            view=view,
            kind=kind,
            mode=mode,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        return {
            "kind": kind,
            "view": view,
            "mode": mode,
            "status": "error",
            "duration_ms": duration_ms,
            "error": {
                "type": type(exc).__name__,
                "message": str(exc),
            },
        }
    duration_ms = int((time.perf_counter() - t0) * 1000)
    return {
        "kind": kind,
        "view": view,
        "mode": mode,
        "status": "ok",
        "duration_ms": duration_ms,
    }


def _stringify_uuids(row: dict[str, Any]) -> dict[str, Any]:
    """Coerce UUID + datetime values into JSON-safe strings.

    asyncpg returns ``uuid.UUID`` and ``datetime.datetime`` objects on a
    row dict, neither of which the FastMCP JSON serializer can handle by
    default. We do this stringification in-line on the way out rather
    than wiring a global JSON encoder so the conversion is explicit at
    the boundary (the writer returns native types; only the MCP layer
    cares about JSON safety).

    Mirrors the read-path convention where Pydantic models go through
    ``model_dump(mode="json")``. Recurses into nested dicts and lists so
    seed-style aggregate responses (``{"tokens": {"added": [...]}, ...}``)
    serialise cleanly.
    """
    return _coerce_json_safe(row)


def _coerce_json_safe(value: Any) -> Any:
    """Recursive JSON-safe coercion (UUID/datetime → str)."""
    if isinstance(value, uuid.UUID):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _coerce_json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_coerce_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_coerce_json_safe(item) for item in value]
    return value


def _not_found(kind: str, slug: str) -> MCPToolError:
    """Standard ``client:not_found`` error."""
    return MCPToolError(
        category="client",
        code="not_found",
        message=f"No {kind} found for slug={slug!r}.",
    )


def _doc_index_entry(entry: DocEntry) -> dict[str, Any]:
    """Render a :class:`DocEntry` as the index payload returned by ``fetch_docs``.

    Includes ``length_chars`` so clients can decide whether to pull the
    body up-front or lazily. Reading the file is best-effort — a missing
    file degrades the index entry to ``length_chars=0`` rather than
    failing the whole index call.
    """
    try:
        length = len(entry.source_path.read_text(encoding="utf-8"))
    except OSError:
        length = 0
    return {
        "slug": entry.slug,
        "title": entry.title,
        "summary": entry.summary,
        "length_chars": length,
        "content_type": entry.content_type,
    }


def _read_doc_safe(path: Path, *, fallback: str = "") -> str:
    """Read a committed doc file, degrading to ``fallback`` on error.

    The docs ship inside the wheel, so an OSError here means the wheel
    was packaged wrong — log it loudly so the deploy notice catches it.
    """
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning(
            "design_system_mcp.resource.read_failed",
            path=str(path),
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return fallback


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


def _paginate(
    rows: list[Any],
    *,
    limit: int,
    offset: int,
    shape: Callable[[Any], dict[str, Any]],
) -> dict[str, Any]:
    """Slice ``rows`` into a typed page envelope.

    Envelope shape (audit item #9):

    ``{ items, total, next_offset, limit, offset }``

    - ``items`` — page contents, shaped by the caller-supplied ``shape``.
    - ``total`` — total row count when cheaply known; we hold the full
      filtered list in memory at this scale so the count is free. If a
      future tool routes through a SQL ``LIMIT/OFFSET`` query with no
      cheap ``COUNT(*)``, this can be set to ``None``.
    - ``next_offset`` — offset to use for the next call, or ``None``
      when there are no more pages.
    """
    total = len(rows)
    slice_ = rows[offset : offset + limit]
    end = offset + len(slice_)
    next_offset: int | None = end if end < total else None
    return {
        "items": [shape(r) for r in slice_],
        "total": total,
        "next_offset": next_offset,
        "limit": limit,
        "offset": offset,
    }


def _paginate_blocks(rows: list[Any], limit: int, offset: int) -> dict[str, Any]:
    """``_paginate`` shape for block rows that carry the four prose fields.

    Use this for components / sections / screens / pages. Flows lack the
    prose fields in the production schema, so they route through
    :func:`_paginate_flows` instead.
    """
    return _paginate(
        rows,
        limit=limit,
        offset=offset,
        shape=lambda r: {
            "slug": r.slug,
            "name": r.name,
            "status": r.status,
            "when_used": r.when_used,
        },
    )


def _paginate_flows(rows: list[Any], limit: int, offset: int) -> dict[str, Any]:
    """``_paginate`` shape for flows — uses ``description`` in place of prose."""
    return _paginate(
        rows,
        limit=limit,
        offset=offset,
        shape=lambda r: {
            "slug": r.slug,
            "name": r.name,
            "status": r.status,
            "description": r.description,
        },
    )


_BLOCK_KIND_TO_TABLE: dict[str, str] = {
    "component": "components",
    "section": "sections",
    "screen": "screens",
    "page": "pages",
    "flow": "flows",
}


def _build_shotgun_engine_or_raise(pool: Any) -> Any:
    """Construct a shotgun engine or raise ``client:invalid_input``.

    Kept out of the tool body so it can be patched in tests. Imports
    are lazy because the engine module pulls httpx and OpenAI types
    that aren't worth dragging in at MCP-module load time.
    """
    from neura.config import get_settings
    from neura.design_system.shotgun import (
        LocalFilesystemImageStorage,
        OpenAIImageClient,
        ShotgunEngine,
    )

    settings = get_settings()
    if not settings.openai_api_key:
        raise MCPToolError(
            category="external",
            code="openai_api_key_missing",
            message=("OPENAI_API_KEY is not configured; the shotgun cannot generate images."),
            retry_after_s=60,
        )
    storage = LocalFilesystemImageStorage(
        root=settings.prototype_asset_dir,
        url_prefix=settings.prototype_asset_url_prefix,
    )
    client = OpenAIImageClient(api_key=settings.openai_api_key)
    return ShotgunEngine(storage=storage, client=client, pool=pool, settings=settings)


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

    # Register the readiness routes BEFORE mounting the MCP sub-app so
    # that the explicit paths win over the mount's catch-all.
    @app.get(f"{_MOUNT_PATH}/health", include_in_schema=False)
    async def design_system_mcp_health(request: Request) -> Response:
        """Bearer-auth-gated readiness probe for the MCP server.

        Returns a 200 with a status envelope:

        ``{ status, checks: { db_pool, schema_docs }, tool_count, checked_at }``

        - ``status: healthy`` — DB ping succeeded and schema docs loaded.
        - ``status: degraded`` — server process is up but one or more
          dependencies are unhealthy (DB unreachable, docs failed to
          load).
        - ``status: unhealthy`` — reserved for catastrophic state; we
          never emit this from this endpoint because reaching the
          handler at all proves the process is running.

        The body always returns HTTP 200 so monitors can read the JSON
        for granular state. Use ``/ready`` for an aggressive readiness
        gate that returns HTTP 503 on any degraded check.
        """
        if not await _check_bearer_token(request.scope):
            return await _unauthorized_response(request.scope)
        snapshot = await _build_health_snapshot(tool_count)
        return JSONResponse(snapshot)

    @app.get(f"{_MOUNT_PATH}/ready", include_in_schema=False)
    async def design_system_mcp_ready(request: Request) -> Response:
        """Strict readiness gate — HTTP 503 if any check fails.

        Use this for orchestrator readiness probes (Kubernetes,
        Railway's startup gate). ``/health`` stays at 200 with a
        granular body so external monitors can render a status page;
        ``/ready`` is the binary signal.
        """
        if not await _check_bearer_token(request.scope):
            return await _unauthorized_response(request.scope)
        snapshot = await _build_health_snapshot(tool_count)
        status_code = 200 if snapshot["status"] == "healthy" else 503
        return JSONResponse(snapshot, status_code=status_code)

    # Public unauthenticated setup guide. Registered BEFORE the mount so
    # the FastAPI route matcher matches it first — never goes through
    # :class:`BearerAuthASGIMiddleware`. Solves the chicken-and-egg of
    # "agent needs the guide to learn how to get a token, but the guide
    # itself requires a token to read."
    @app.get(
        f"{_MOUNT_PATH}/setup",
        response_class=PlainTextResponse,
        include_in_schema=False,
    )
    def design_system_mcp_public_setup() -> Response:
        return _public_setup_response()

    # Conventional well-known discovery alias. Agents that probe
    # ``/.well-known/mcp/design-system`` (the de-facto path for MCP
    # metadata) succeed even if they don't know the primary URL.
    @app.get(
        "/.well-known/mcp/design-system",
        response_class=PlainTextResponse,
        include_in_schema=False,
    )
    def design_system_mcp_public_setup_well_known() -> Response:
        return _public_setup_response()

    # Mount LAST so that the explicit ``/health`` route above is matched
    # before the catch-all sub-app handler. The sub-app is wrapped in
    # bearer-auth middleware that 401s any request missing the header.
    mcp_app = mcp.streamable_http_app()
    guarded = BearerAuthASGIMiddleware(mcp_app)
    app.mount(_MOUNT_PATH, guarded)

    # Forward the mounted MCP app's lifespan. FastAPI's ``app.mount(...)``
    # does NOT automatically run a sub-app's lifespan, but FastMCP's
    # Streamable HTTP transport needs ``session_manager.run()`` to be
    # active before any JSON-RPC request can be served — otherwise every
    # POST returns 500 with ``RuntimeError: Task group is not initialized``.
    # We enter the session-manager context on startup and exit on shutdown.
    # Register this server's session_manager with the shared lifespan in
    # main.py. We do NOT use on_event() here — entering session_manager.run()
    # in a startup handler and exiting in a shutdown handler runs them in
    # different asyncio tasks, which anyio's task-group cancel scope rejects
    # with "Attempted to exit cancel scope in a different task". The shared
    # AsyncExitStack-based lifespan in main.py enters/exits in one task.
    starters = getattr(app.state, "mcp_session_starters", [])
    starters.append(mcp.session_manager.run)
    app.state.mcp_session_starters = starters

    logger.info(
        "design_system_mcp.registered",
        mount_path=_MOUNT_PATH,
        transport="streamable_http",
        tool_count=tool_count,
    )
    return mcp


# ---------------------------------------------------------------------------
# Health-snapshot helpers
# ---------------------------------------------------------------------------


_DB_PING_TIMEOUT_S = 2.0
"""How long to wait for ``SELECT 1`` before declaring the DB unreachable."""


def _public_setup_response() -> Response:
    """Render the public MCP setup guide (or a 503 if the file failed to load).

    Served unauthenticated — anyone (including agents that don't yet have
    a bearer token) can fetch this URL to learn how to mint one and
    configure the MCP server. The body is essentially static (changes
    only on deploy), so a 5-minute browser/proxy cache is plenty.
    """
    if _PUBLIC_SETUP_MD is None:
        reason = _PUBLIC_SETUP_ERROR or "unknown error"
        return PlainTextResponse(
            f"setup guide unavailable: {reason}",
            status_code=503,
            media_type="text/plain; charset=utf-8",
        )
    return PlainTextResponse(
        _PUBLIC_SETUP_MD,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Robots-Tag": "noindex",
        },
    )


async def _unauthorized_response(scope: Scope | None = None) -> JSONResponse:
    """Design-system-flavoured 401 helper for the /health and /ready routes.

    Thin wrapper over :func:`neura.server.mcp_auth.unauthorized_response`
    that uses this server's log namespace, WWW-Authenticate realm, and
    re-resolves the logger lazily so test monkeypatches take effect.
    """
    return await _unauthorized_response_shared(
        scope, log_event=_LOG_EVENT, realm=_AUTH_REALM, log=_module_logger
    )


async def _build_health_snapshot(tool_count: int) -> dict[str, Any]:
    """Run the readiness checks and assemble the status envelope."""
    db_check = await _check_db_pool()
    docs_check = _check_schema_docs()
    overall = "healthy"
    if db_check["status"] != "healthy" or docs_check["status"] != "healthy":
        overall = "degraded"
    return {
        "status": overall,
        "checks": {
            "db_pool": db_check,
            "schema_docs": docs_check,
        },
        "transport": "streamable_http",
        "tool_count": tool_count,
        "checked_at": _now_iso(),
    }


async def _check_db_pool() -> dict[str, Any]:
    """Run ``SELECT 1`` with a 2s timeout and report latency."""
    try:
        pool = await get_pool()
    except DesignSystemNotConfiguredError as exc:
        return {
            "status": "degraded",
            "pool_status": pool_status(),
            "error": str(exc),
        }
    except Exception as exc:  # noqa: BLE001 — surfaced to caller
        return {
            "status": "degraded",
            "pool_status": pool_status(),
            "error": f"{type(exc).__name__}: {exc}",
        }

    is_closing = getattr(pool, "is_closing", None)
    if callable(is_closing) and is_closing():
        return {
            "status": "degraded",
            "pool_status": pool_status(),
            "error": "pool is closing",
        }

    t0 = time.perf_counter()
    try:
        await asyncio.wait_for(pool.fetchval("SELECT 1"), timeout=_DB_PING_TIMEOUT_S)
    except TimeoutError:
        return {
            "status": "degraded",
            "pool_status": pool_status(),
            "error": f"SELECT 1 exceeded {_DB_PING_TIMEOUT_S}s",
        }
    except Exception as exc:  # noqa: BLE001 — surfaced to caller
        return {
            "status": "degraded",
            "pool_status": pool_status(),
            "error": f"{type(exc).__name__}: {exc}",
        }
    latency_ms = int((time.perf_counter() - t0) * 1000)
    return {
        "status": "healthy",
        "pool_status": pool_status(),
        "latency_ms": latency_ms,
    }


def _check_schema_docs() -> dict[str, Any]:
    """Confirm the schema-docs index loaded cleanly at startup."""
    idx = _schema_docs_index()
    if not idx.get("loaded"):
        return {
            "status": "degraded",
            "field_count": 0,
            "error": "schema_docs.json failed to load at startup",
        }
    return {
        "status": "healthy",
        "field_count": len(idx["fields"]),
    }


__all__ = [
    "BearerAuthASGIMiddleware",
    "register_design_system_mcp",
    "_build_mcp",
    "_schema_docs_index",
    "_PUBLIC_SETUP_MD",
]
