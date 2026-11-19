"""Bearer auth for ``/mcp/reviews`` (LIVE-CONTRACT A6.3, "Host and auth").

Only a personal Neura API token (``user_api_tokens.kind = 'user'``, minted at
``/settings/api-keys``) is accepted. Refused before any lookup: a missing or malformed header,
the shared service token (``API_AUTH_TOKEN``) and anything shaped like a review-bot or launcher
token (``srb_...``). A ``review_bot`` row has no user, so even an unrecognised one cannot resolve
to a caller.

Scopes: a token whose ``scopes`` list is empty is a full personal token (every token minted
today) and holds ``reviews:read`` and ``reviews:act``. A token with a non-empty list holds
exactly what it lists, so a read-only token (``{reviews:read}``) cannot call an action tool.
The legacy ``users.api_token`` column, still accepted by the rest of Neura, counts as a full
personal token with no token id.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import structlog
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from neura.server.api_auth import RateLimiter, verify_api_token
from neura.server.mcp_auth import SCOPE_KEY_AUTH, SCOPE_KEY_CTX, current_scope_var
from neura.server.review_bot_auth import TOKEN_PREFIX as REVIEW_BOT_PREFIX

log = structlog.get_logger(__name__)

SCOPE_READ = "reviews:read"
SCOPE_ACT = "reviews:act"
FULL_SCOPES = frozenset({SCOPE_READ, SCOPE_ACT})
MCP_RATE_LIMIT_PER_MINUTE = 120

KEYS_URL = "https://neura.abhirupghosh.com/settings/api-keys"
MISSING_TOKEN_MESSAGE = (
    "Missing Authorization header. /mcp/reviews requires "
    f"Authorization: Bearer <personal API token>. Create one at {KEYS_URL}."
)
MALFORMED_TOKEN_MESSAGE = "Authorization header must be 'Bearer <personal API token>'."
SERVICE_TOKEN_MESSAGE = (
    "The shared service token is not accepted on /mcp/reviews. Send a personal API token "
    f"({KEYS_URL}); this server acts as the calling user."
)
BOT_TOKEN_MESSAGE = (
    "Review-bot and launcher tokens are not accepted on /mcp/reviews. Send a personal API token."
)
INVALID_TOKEN_MESSAGE = (
    "That bearer token is not a valid personal API token. It may be revoked or mistyped. "
    f"Create a new one at {KEYS_URL}."
)
RATE_LIMIT_MESSAGE = "Too many /mcp/reviews requests for this user. Try again shortly."


@dataclass(frozen=True)
class ReviewsCaller:
    """The person a personal token resolved to, and what that token may do."""

    user_id: str
    email: str
    role: str = ""
    name: str | None = None
    token_id: str | None = None
    scopes: frozenset[str] = FULL_SCOPES

    def has(self, scope: str) -> bool:
        return scope in self.scopes

    def auth_context(self) -> dict[str, Any]:
        return {
            "kind": "user",
            "client_id": f"user:{self.user_id}",
            "user_id": self.user_id,
            "email": self.email,
            "role": self.role,
            "is_active": True,
            "name": self.name,
            "token_id": self.token_id,
            "scopes": sorted(self.scopes),
        }

    @classmethod
    def from_auth_context(cls, ctx: dict[str, Any]) -> ReviewsCaller:
        return cls(
            user_id=str(ctx["user_id"]),
            email=str(ctx.get("email") or ""),
            role=str(ctx.get("role") or ""),
            name=ctx.get("name") if isinstance(ctx.get("name"), str) else None,
            token_id=ctx.get("token_id") if isinstance(ctx.get("token_id"), str) else None,
            scopes=frozenset(ctx.get("scopes") or ()),
        )


def effective_scopes(stored: Any) -> frozenset[str]:
    """A token's review scopes: empty means a full personal token."""
    listed = frozenset(str(s) for s in (stored or ()) if s)
    return FULL_SCOPES if not listed else listed & FULL_SCOPES


TokenLookup = Callable[[Scope, str], Awaitable[ReviewsCaller | None]]


def _db_pool(scope: Scope) -> Any | None:
    ctx = scope.get(SCOPE_KEY_CTX)
    if ctx is None:
        app = scope.get("app")
        state = getattr(app, "state", None)
        ctx = getattr(state, "ctx", None) if state is not None else None
    return getattr(ctx, "db_pool", None) if ctx is not None else None


async def default_token_lookup(scope: Scope, token: str) -> ReviewsCaller | None:
    """Resolve a personal token: hashed ``user_api_tokens`` first, then the legacy column.

    A hash match is terminal: revoked, inactive, or not ``kind='user'`` is a deny and the legacy
    column is not consulted (the same rule as ``UserRepository.get_by_api_token``).
    """
    from neura.db.models.user_api_token import hash_api_token

    db = _db_pool(scope)
    if db is None or getattr(db, "pool", None) is None:
        return None
    try:
        async with db.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT t.id AS token_id, t.kind, t.scopes, t.revoked_at, u.id AS user_id, "
                "u.email, u.role, u.name, u.is_active FROM user_api_tokens t "
                "JOIN users u ON u.id = t.user_id WHERE t.token_hash = $1",
                hash_api_token(token),
            )
            if row is not None:
                if row["revoked_at"] is not None or not row["is_active"] or row["kind"] != "user":
                    return None
                await conn.execute(
                    "UPDATE user_api_tokens SET last_used_at = now() WHERE id = $1 "
                    "AND (last_used_at IS NULL OR last_used_at < now() - interval '5 minutes')",
                    row["token_id"],
                )
                return ReviewsCaller(
                    user_id=str(row["user_id"]),
                    email=str(row["email"] or ""),
                    role=str(row["role"] or ""),
                    name=row["name"] if isinstance(row["name"], str) else None,
                    token_id=str(row["token_id"]),
                    scopes=effective_scopes(row["scopes"]),
                )
            legacy = await conn.fetchrow(
                "SELECT id, email, role, name FROM users WHERE api_token = $1 AND is_active",
                token,
            )
    except Exception as exc:  # noqa: BLE001 - a lookup failure is a deny, never a 5xx
        log.warning("reviews_mcp.token_lookup_failed", error_type=type(exc).__name__)
        return None
    if legacy is None:
        return None
    return ReviewsCaller(
        user_id=str(legacy["id"]),
        email=str(legacy["email"] or ""),
        role=str(legacy["role"] or ""),
        name=legacy["name"] if isinstance(legacy["name"], str) else None,
    )


_rate_limiter = RateLimiter(max_requests=MCP_RATE_LIMIT_PER_MINUTE, window_seconds=60)


def _deny(status: int, code: str, message: str, retry_after: int | None = None) -> JSONResponse:
    headers = {"WWW-Authenticate": 'Bearer realm="neura-reviews"'}
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(
        status_code=status,
        content={"error": {"category": "client", "code": code, "message": message}},
        headers=headers,
    )


def _bearer(scope: Scope) -> tuple[str, str | None]:
    raw = dict(scope.get("headers") or []).get(b"authorization")
    if not raw:
        return "missing", None
    try:
        text = raw.decode("latin-1")
    except UnicodeDecodeError:
        return "malformed", None
    scheme, _, token = text.partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        return "malformed", None
    return "ok", token


async def authenticate(
    scope: Scope,
    *,
    lookup: TokenLookup | None = None,
    limiter: RateLimiter | None = None,
    spend_rate_limit: bool = True,
) -> tuple[ReviewsCaller | None, JSONResponse | None]:
    """The caller, or the denial to send. On success the caller is stashed on ``scope``."""
    outcome, token = _bearer(scope)
    if outcome == "missing":
        return None, _deny(401, "missing_token", MISSING_TOKEN_MESSAGE)
    if outcome == "malformed" or token is None:
        return None, _deny(401, "malformed_token", MALFORMED_TOKEN_MESSAGE)
    if verify_api_token(token):
        return None, _deny(401, "service_token_rejected", SERVICE_TOKEN_MESSAGE)
    if token.startswith(REVIEW_BOT_PREFIX):
        return None, _deny(401, "bot_token_rejected", BOT_TOKEN_MESSAGE)
    caller = await (lookup or default_token_lookup)(scope, token)
    if caller is None:
        return None, _deny(401, "invalid_token", INVALID_TOKEN_MESSAGE)
    bucket = limiter if limiter is not None else _rate_limiter
    key = f"user:{caller.user_id}"
    if spend_rate_limit and not bucket.is_allowed(key):
        return None, _deny(429, "rate_limited", RATE_LIMIT_MESSAGE, max(1, bucket.retry_after(key)))
    scope[SCOPE_KEY_AUTH] = caller.auth_context()
    if SCOPE_KEY_CTX not in scope:
        app = scope.get("app")
        state = getattr(app, "state", None)
        boot = getattr(state, "ctx", None) if state is not None else None
        if boot is not None:
            scope[SCOPE_KEY_CTX] = boot
    return caller, None


class ReviewsAuthASGIMiddleware:
    """Let through only a personal token of an active user."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        lookup: TokenLookup | None = None,
        limiter: RateLimiter | None = None,
    ) -> None:
        self.app = app
        self._lookup = lookup
        self._limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        _caller, denied = await authenticate(scope, lookup=self._lookup, limiter=self._limiter)
        if denied is not None:
            await denied(scope, receive, send)
            return
        token = current_scope_var.set(scope)
        try:
            await self.app(scope, receive, send)
        finally:
            current_scope_var.reset(token)
