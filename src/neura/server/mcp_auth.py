"""Shared bearer-auth + instrumentation primitives for hosted MCP servers.

Shared by the agent-workbench evidence/memory MCP servers, agent-orchestrator,
todo, docs, and any future hosted MCP surface so they share one auth gate,
one structured-error shape, and one tool-call observability layer.

Symbols
-------

- :class:`MCPToolError` — structured error raised by tool bodies and
  converted to a public JSON payload via :meth:`MCPToolError.to_response`.
- :func:`authorize_write_or_raise` — gate every write tool calls before
  any mutation. Rejects shared/service tokens; only per-user Better-Auth
  identities may write.
- :func:`classify_bearer` — middleware-internal helper that returns
  ``(outcome, ctx)`` for a request. Mutates ``scope`` on success.
- :class:`BearerAuthASGIMiddleware` — Starlette/ASGI middleware that
  401s any request missing a valid bearer token and stashes the resolved
  identity for downstream consumers.
- :func:`instrumented` — decorator that emits a structured JSON log line
  per tool call (duration, success, error category/code, correlation id,
  client id) and converts unexpected exceptions to ``server:internal_error``.
- :data:`current_scope_var` / :func:`current_scope` — contextvar lookup
  for the in-flight ASGI scope (set by the middleware, read by the
  instrumentation decorator).

The shape of the auth context dict stashed on ``scope`` and returned by
the gate is a small, stable contract:

.. code-block:: python

    {
        "kind": "shared" | "user",
        "client_id": "tok:<hash12>" | "user:<uuid>",
        # only present when kind == "user":
        "user_id": <uuid>,
        "email": <str>,
    }

The instrumentation decorator's log-event name is parameterised by the
``log_event`` argument so each MCP server emits under its own namespace
(``pr_evidence_mcp.tool``, ``agent_memory_mcp.tool``, …).
"""

from __future__ import annotations

import contextvars
import hashlib
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from functools import wraps
from typing import Any, Literal

import structlog
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = structlog.get_logger(__name__)

# mcp 2.0 Streamable HTTP defaults to 4 MiB and 413s before any tool
# runs. Workbench ``upload_evidence`` advertises 25 MB decoded (base64
# + JSON-RPC is larger); docs uploads are 5 MB. 50 MiB covers both.
MCP_MAX_REQUEST_BODY_SIZE = 50 * 1024 * 1024


def _resolve_logger(log: Any = None) -> Any:
    """Return the supplied logger, or fall back to the module default.

    Hosted MCP servers pass their own structlog logger so monkeypatching
    ``mcp_module.logger`` in unit tests captures every emitted event
    under that server's namespace. ``log`` can be either a logger
    instance or a zero-arg callable returning one — the callable form
    lets the middleware re-resolve the per-server logger lazily so a
    late monkeypatch of ``mcp_module.logger`` still affects subsequent
    log lines.
    """
    if log is None:
        return logger
    if callable(log):
        return log()
    return log


# ---------------------------------------------------------------------------
# Structured errors
# ---------------------------------------------------------------------------


ErrorCategory = Literal["client", "server", "external"]
"""Public taxonomy for tool-level errors. Mirrors the design-system audit."""


class MCPToolError(Exception):
    """Structured error raised inside a tool and converted to a JSON shape.

    Categories:

    - ``client``: 4xx-equivalent. The caller did something we can name
      (``not_found``, ``invalid_input``, ``payload_too_large``, …).
    - ``server``: 5xx-equivalent. Unexpected exception; traceback is
      logged with a correlation id, a generic message reaches the client.
    - ``external``: dependency unavailable (DB pool down, etc.). Pair
      with ``retry_after_s`` so callers can back off.
    """

    def __init__(
        self,
        *,
        category: ErrorCategory,
        code: str,
        message: str,
        retry_after_s: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.category: ErrorCategory = category
        self.code = code
        self.message = message
        self.retry_after_s = retry_after_s
        # ``details`` carries code-specific structured data (e.g. an
        # inbound-FK references list). Kept as a free-form dict so we
        # can add per-code shapes without widening the constructor.
        self.details = details
        super().__init__(f"[{category}:{code}] {message}")

    def to_response(self, correlation_id: str | None = None) -> dict[str, Any]:
        """Render this error as the public JSON payload returned to clients."""
        payload: dict[str, Any] = {
            "error": {
                "category": self.category,
                "code": self.code,
                "message": self.message,
            }
        }
        if self.retry_after_s is not None:
            payload["error"]["retry_after_s"] = self.retry_after_s
        if correlation_id is not None:
            payload["error"]["correlation_id"] = correlation_id
        if self.details is not None:
            # Splat details directly onto the error envelope so callers
            # can read e.g. ``error.references`` without digging through
            # a nested ``details`` field.
            for k, v in self.details.items():
                payload["error"][k] = v
        return payload


# ---------------------------------------------------------------------------
# Time/id helpers used by the instrumentation decorator
# ---------------------------------------------------------------------------


def now_iso() -> str:
    """ISO 8601 UTC timestamp used in logs and health JSON."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def new_correlation_id() -> str:
    """Short, log-friendly correlation id."""
    return uuid.uuid4().hex[:16]


# ---------------------------------------------------------------------------
# In-flight scope lookup (contextvar set by the middleware)
# ---------------------------------------------------------------------------


SCOPE_KEY_AUTH = "neura.mcp.auth"
"""Single key for the scope-stashed auth context.

Centralised so the middleware, the instrumentation decorator, tests, and
every register_*_mcp body agree on it.
"""

SCOPE_KEY_CTX = "neura.mcp.bootstrap_ctx"
"""Bootstrap ``app.state.ctx`` snapshot.

Starlette's inner MCP app overwrites ``scope["app"]`` after this
middleware authenticates. Tools that need ``db_pool`` / ``s3_storage`` /
``telemetry_event_repo`` must read this key, not ``scope["app"]``.
"""


current_scope_var: contextvars.ContextVar[Scope | None] = contextvars.ContextVar(
    "neura_mcp_request_scope", default=None
)


def current_scope() -> Scope | None:
    """Return the in-flight ASGI scope, or ``None`` outside a request."""
    return current_scope_var.get()


def bootstrap_ctx(scope: Scope | None = None) -> Any | None:
    """Return the Neura bootstrap context for the in-flight MCP request.

    Prefers the snapshot the auth middleware stashed under
    :data:`SCOPE_KEY_CTX` (survives the inner MCP app replacing
    ``scope["app"]``). Falls back to ``scope["app"].state.ctx`` for
    unit tests that install a fake app on the scope directly.
    """
    if scope is None:
        scope = current_scope()
    if not isinstance(scope, dict):
        return None
    if SCOPE_KEY_CTX in scope:
        return scope[SCOPE_KEY_CTX]
    app = scope.get("app")
    state = getattr(app, "state", None)
    return getattr(state, "ctx", None) if state is not None else None


def scope_key_auth() -> str:
    """Public accessor for :data:`SCOPE_KEY_AUTH`. Compatible with tests."""
    return SCOPE_KEY_AUTH


# ---------------------------------------------------------------------------
# Write-tool authorisation gate
# ---------------------------------------------------------------------------


def authorize_write_or_raise() -> dict[str, Any]:
    """Gate every ``create_*`` / ``add_*`` / ``upload_*`` / ``delete_*`` write tool.

    Reads the auth context the middleware stashed under
    ``scope[SCOPE_KEY_AUTH]`` via the :data:`current_scope_var` contextvar.
    Returns the context dict on success — writers stamp ``created_by``
    from ``ctx["email"]``.

    Three rejection branches, each raising :class:`MCPToolError`:

    - No auth context at all (e.g. a unit test that built the FastMCP
      instance directly and never went through the middleware): treat as
      shared-token equivalent → ``write_requires_user_token``. We never
      want a write to slip past the gate just because the harness skipped
      the middleware.
    - Shared-token auth (``kind="shared"``): rejected with
      ``write_requires_user_token``.
    - Per-user auth but missing ``email`` field: ``write_requires_user_token``
      with a different message — defensive against a future widening.
    """
    scope = current_scope()
    ctx = scope.get(SCOPE_KEY_AUTH) if isinstance(scope, dict) else None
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
# Bearer classification
# ---------------------------------------------------------------------------


AuthOutcome = Literal["ok_shared", "ok_user", "missing", "invalid", "malformed"]
"""Result of bearer classification. ``ok_*`` are accept states; the rest reject."""


def client_id_from_scope(scope: Scope | None) -> str:
    """Stable, log-safe identifier for the calling client.

    Resolution order:

    1. If the auth middleware accepted the request, it stashed an auth
       context under ``scope[SCOPE_KEY_AUTH]`` with a ready-made
       ``client_id`` field: ``user:<uuid>`` for per-user tokens, or
       ``tok:<hash12>`` for the shared service token. That value wins.
    2. Otherwise we re-derive a token hash from the header (e.g. for
       requests that never went through the middleware).
    3. Anything else → ``"anonymous"`` / ``"unparseable"``.
    """
    if not scope:
        return "anonymous"
    auth_ctx = scope.get(SCOPE_KEY_AUTH) if isinstance(scope, dict) else None
    if isinstance(auth_ctx, dict):
        cid = auth_ctx.get("client_id")
        if isinstance(cid, str) and cid:
            return cid
    headers = dict(scope.get("headers") or [])
    auth = headers.get(b"authorization")
    if not auth:
        return "anonymous"
    try:
        text = auth.decode("latin-1")
    except UnicodeDecodeError:
        return "unparseable"
    _, _, token = text.partition(" ")
    token = token.strip()
    if not token:
        return "anonymous"
    return "tok:" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]


def client_ip(scope: Scope) -> str | None:
    """Best-effort client IP for audit logs."""
    client = scope.get("client")
    if isinstance(client, tuple) and client:
        return str(client[0])
    return None


def _scope_db_pool(scope: Scope) -> Any | None:
    """Pull the bootstrap DB pool off ``scope["app"].state.ctx``.

    Returns ``None`` when the app has no bootstrap context (e.g. unit
    tests that mount the MCP server on a bare FastAPI app).
    """
    app = scope.get("app")
    state = getattr(app, "state", None)
    ctx = getattr(state, "ctx", None) if state is not None else None
    return getattr(ctx, "db_pool", None) if ctx is not None else None


async def default_lookup_user_by_token(
    scope: Scope, token: str, *, log_event: str = "neura_mcp", log: Any = None
) -> Any | None:
    """Async DB lookup for a per-user API token. Returns ``None`` on miss.

    Default lookup used by :func:`classify_bearer` when the caller does
    not supply its own ``lookup_user_by_token`` callable. Tolerates a
    missing DB pool (returns ``None``) so a misconfigured app cannot
    crash the auth path. Swallows lookup exceptions for the same reason —
    we'd rather fall through to ``invalid`` than 5xx.
    """
    sink = _resolve_logger(log)
    db_pool = _scope_db_pool(scope)
    if db_pool is None:
        return None
    try:
        from neura.db.repositories.user_repo import UserRepository

        return await UserRepository(db=db_pool).get_by_api_token(token)
    except Exception as exc:  # noqa: BLE001 — surfaced via log only
        sink.warning(
            f"{log_event}.user_lookup_failed",
            ts=now_iso(),
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return None


async def classify_bearer(
    scope: Scope,
    *,
    log_event: str = "neura_mcp",
    log: Any = None,
    lookup_user_by_token: Callable[[Scope, str], Any] | None = None,
) -> tuple[AuthOutcome, dict[str, Any] | None]:
    """Classify the request's auth state. Mutates ``scope`` on success.

    Authentication order (mirrors :func:`neura.server.api_auth.api_auth_dependency`):

    1. **Shared token** — ``hmac.compare_digest`` against ``API_AUTH_TOKEN``.
       Fast path; no DB hit.
    2. **Per-user token** — async lookup via
       :class:`neura.db.repositories.user_repo.UserRepository.get_by_api_token`
       (hashed ``user_api_tokens`` first; a matching hash is terminal even
       when revoked. Only an unknown hash falls back to ``users.api_token``).
       Only accepted when the user exists AND ``is_active=True``.

    Returns ``(outcome, auth_context)``. On success the context is also
    stashed under ``scope[SCOPE_KEY_AUTH]`` so downstream consumers can
    read the resolved identity without re-parsing the header.
    """
    sink = _resolve_logger(log)
    # Lazy import — avoids a cycle with neura.main / neura.config at app build.
    from neura.server.api_auth import verify_api_token

    headers = dict(scope.get("headers") or [])
    auth_header = headers.get(b"authorization")
    if not auth_header:
        return "missing", None
    try:
        text = auth_header.decode("latin-1")
    except UnicodeDecodeError:
        return "malformed", None
    scheme, _, raw = text.partition(" ")
    token = raw.strip()
    if scheme.lower() != "bearer" or not token:
        return "malformed", None

    # 1. Shared token fast path.
    if verify_api_token(token):
        ctx = {
            "kind": "shared",
            "client_id": "tok:" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:12],
        }
        scope[SCOPE_KEY_AUTH] = ctx
        return "ok_shared", ctx

    # 2. Per-user token via DB. Callers can inject their own lookup so
    # tests can monkeypatch it on each MCP server module independently.
    if lookup_user_by_token is None:
        user = await default_lookup_user_by_token(scope, token, log_event=log_event, log=sink)
    else:
        user = await lookup_user_by_token(scope, token)
    if user is None:
        return "invalid", None

    if not getattr(user, "is_active", False):
        # Defensive — repo already filters by is_active=TRUE.
        sink.warning(
            f"{log_event}.auth",
            ts=now_iso(),
            method="auth",
            result="denied",
            reason="inactive_user",
            auth_method="user_token",
            user_id=getattr(user, "id", None),
            email=getattr(user, "email", None),
            client_ip=client_ip(scope),
            path=scope.get("path"),
        )
        return "invalid", None

    ctx = {
        "kind": "user",
        "client_id": f"user:{user.id}",
        "user_id": user.id,
        "email": user.email,
    }
    scope[SCOPE_KEY_AUTH] = ctx
    return "ok_user", ctx


async def check_bearer_token(
    scope: Scope,
    *,
    log_event: str = "neura_mcp",
    log: Any = None,
    lookup_user_by_token: Callable[[Scope, str], Any] | None = None,
) -> bool:
    """Return True iff the request carries a valid bearer token."""
    outcome, _ = await classify_bearer(
        scope,
        log_event=log_event,
        log=log,
        lookup_user_by_token=lookup_user_by_token,
    )
    return outcome.startswith("ok_")


# ---------------------------------------------------------------------------
# ASGI middleware
# ---------------------------------------------------------------------------


class BearerAuthASGIMiddleware:
    """Reject any request without a valid ``Authorization: Bearer <token>``.

    Mirrors :func:`neura.server.api_auth.verify_api_token` for the shared
    token path and falls through to a per-user DB lookup for Better-Auth
    identities. On success, stashes the request scope into a contextvar so
    the :func:`instrumented` decorator can derive a stable ``client_id``
    for the tool log.

    The ``log_event`` and ``realm`` arguments parameterise the structured
    log namespace and the ``WWW-Authenticate`` realm so each hosted MCP
    server emits under its own identity.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        log_event: str = "neura_mcp",
        realm: str = "neura-mcp",
        log: Any = None,
        lookup_user_by_token: Callable[[Scope, str], Any] | None = None,
    ) -> None:
        self.app = app
        self._log_event = log_event
        self._realm = realm
        self._log = log
        self._lookup = lookup_user_by_token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        sink = _resolve_logger(self._log)
        outcome, ctx = await classify_bearer(
            scope,
            log_event=self._log_event,
            log=sink,
            lookup_user_by_token=self._lookup,
        )
        if not outcome.startswith("ok_"):
            sink.warning(
                f"{self._log_event}.auth",
                ts=now_iso(),
                method="auth",
                result="denied",
                reason=outcome,
                client_ip=client_ip(scope),
                path=scope.get("path"),
            )
            response = JSONResponse(
                status_code=401,
                content={
                    "error": {
                        "category": "client",
                        "code": "unauthorized",
                        "message": "Bearer token required.",
                    }
                },
                headers={"WWW-Authenticate": f'Bearer realm="{self._realm}"'},
            )
            await response(scope, receive, send)
            return

        # Log a per-user accept exactly once. Shared-token volume is
        # high and uninteresting; per-user is operator-relevant.
        if outcome == "ok_user" and ctx is not None:
            sink.info(
                f"{self._log_event}.auth",
                ts=now_iso(),
                method="auth",
                result="accepted",
                auth_method="user_token",
                user_id=ctx.get("user_id"),
                email=ctx.get("email"),
                client_ip=client_ip(scope),
                path=scope.get("path"),
            )

        if SCOPE_KEY_CTX not in scope:
            app = scope.get("app")
            state = getattr(app, "state", None)
            boot = getattr(state, "ctx", None) if state is not None else None
            if boot is not None:
                scope[SCOPE_KEY_CTX] = boot

        token_var = current_scope_var.set(scope)
        try:
            await self.app(scope, receive, send)
        finally:
            current_scope_var.reset(token_var)


# ---------------------------------------------------------------------------
# Per-tool observability decorator
# ---------------------------------------------------------------------------


def instrumented(
    tool_name: str,
    *,
    log_event: str = "neura_mcp.tool",
    log: Any = None,
) -> Callable[..., Any]:
    """Decorator: log structured JSON about every tool call.

    Emits one record per invocation with:

    - ``tool`` — the registered tool name
    - ``duration_ms`` — wall time the tool body took
    - ``success`` — bool
    - ``error_category`` / ``error_code`` — when ``success=False``
    - ``correlation_id`` — used to grep server-side logs on user reports
    - ``client_id`` — stable hash of the calling bearer (best-effort)
    - ``ts`` — ISO 8601

    Wraps the body in a single try/except that:

    1. Lets :class:`MCPToolError` through, attaching the correlation id
       to its public payload.
    2. Catches every other exception, logs the traceback with the
       correlation id, and converts to a generic
       ``server:internal_error`` payload so raw asyncpg / SQL details
       never leak to the client.
    """

    def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            sink = _resolve_logger(log)
            corr_id = new_correlation_id()
            cid = client_id_from_scope(current_scope())
            t0 = time.perf_counter()
            try:
                result = await fn(*args, **kwargs)
            except MCPToolError as exc:
                duration_ms = int((time.perf_counter() - t0) * 1000)
                sink.info(
                    log_event,
                    ts=now_iso(),
                    tool=tool_name,
                    duration_ms=duration_ms,
                    success=False,
                    error_category=exc.category,
                    error_code=exc.code,
                    correlation_id=corr_id,
                    client_id=cid,
                )
                return exc.to_response(correlation_id=corr_id)
            except Exception:
                duration_ms = int((time.perf_counter() - t0) * 1000)
                sink.exception(
                    log_event,
                    ts=now_iso(),
                    tool=tool_name,
                    duration_ms=duration_ms,
                    success=False,
                    error_category="server",
                    error_code="internal_error",
                    correlation_id=corr_id,
                    client_id=cid,
                )
                fallback = MCPToolError(
                    category="server",
                    code="internal_error",
                    message=(
                        f"Internal error in tool '{tool_name}'. "
                        f"Reference correlation_id={corr_id} in server logs."
                    ),
                )
                return fallback.to_response(correlation_id=corr_id)
            duration_ms = int((time.perf_counter() - t0) * 1000)
            sink.info(
                log_event,
                ts=now_iso(),
                tool=tool_name,
                duration_ms=duration_ms,
                success=True,
                correlation_id=corr_id,
                client_id=cid,
            )
            return result

        return wrapper

    return decorate


# ---------------------------------------------------------------------------
# 401 helper used by /health and /ready routes
# ---------------------------------------------------------------------------


async def unauthorized_response(
    scope: Scope | None = None,
    *,
    log_event: str = "neura_mcp",
    realm: str = "neura-mcp",
    log: Any = None,
    lookup_user_by_token: Callable[[Scope, str], Any] | None = None,
) -> JSONResponse:
    """Standard 401 payload for the health/ready endpoints.

    Re-runs :func:`classify_bearer` to pull the failure reason for the
    log line so monitoring sees a consistent stream of auth-denied
    events regardless of which entry path (mount vs FastAPI route) the
    request hit.
    """
    sink = _resolve_logger(log)
    if scope is not None:
        reason, _ = await classify_bearer(
            scope,
            log_event=log_event,
            log=sink,
            lookup_user_by_token=lookup_user_by_token,
        )
        sink.warning(
            f"{log_event}.auth",
            ts=now_iso(),
            method="auth",
            result="denied",
            reason=reason,
            client_ip=client_ip(scope),
            path=scope.get("path"),
        )
    return JSONResponse(
        status_code=401,
        content={
            "error": {
                "category": "client",
                "code": "unauthorized",
                "message": "Bearer token required.",
            }
        },
        headers={"WWW-Authenticate": f'Bearer realm="{realm}"'},
    )


__all__ = [
    "AuthOutcome",
    "BearerAuthASGIMiddleware",
    "ErrorCategory",
    "MCPToolError",
    "SCOPE_KEY_AUTH",
    "SCOPE_KEY_CTX",
    "authorize_write_or_raise",
    "bootstrap_ctx",
    "check_bearer_token",
    "classify_bearer",
    "client_id_from_scope",
    "client_ip",
    "current_scope",
    "current_scope_var",
    "default_lookup_user_by_token",
    "instrumented",
    "new_correlation_id",
    "now_iso",
    "scope_key_auth",
    "unauthorized_response",
]
