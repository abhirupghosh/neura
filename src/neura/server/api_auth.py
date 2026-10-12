"""Bearer token authentication and per-key rate limiting for /api/ routes.

Provides:
- verify_api_token() — validates a bearer token against the configured secret
- api_auth_dependency — FastAPI Depends() callable for protected routes
- RateLimiter — per-key sliding-window rate limiter (Redis or in-memory fallback)
- rate_limit_dependency — FastAPI Depends() callable that enforces per-token limits
- employee_sessions_rate_limit_dependency — the same, on its own bucket for the
  employee native-session routes, plus per-route sub-limits for the costly v2
  upload calls (begin and complete)

Every 429 from these limiters carries ``Retry-After``: whole seconds until the
caller's sliding window frees a slot.
"""

from __future__ import annotations

import asyncio
import hmac
import math
import time
from collections import defaultdict
from datetime import UTC, datetime

import asyncpg
import structlog
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from neura.server.authz import ADMIN_ROLE

logger = structlog.get_logger(__name__)

_bearer_scheme = HTTPBearer(auto_error=False)


def _get_api_auth_token() -> str:
    """Return the configured API auth token (lazy import to avoid circular deps)."""
    from neura.config import get_settings

    return get_settings().API_AUTH_TOKEN


def verify_api_token(token: str) -> bool:
    """Check whether *token* matches the configured API_AUTH_TOKEN.

    Returns False when the setting is empty or does not match.
    """
    expected = _get_api_auth_token()
    if not expected:
        return False
    return hmac.compare_digest(token, expected)


def _get_db_pool(request: Request):
    """Extract the DatabasePool from app state, or None if unavailable."""
    ctx = getattr(request.app.state, "ctx", None)
    return getattr(ctx, "db_pool", None) if ctx else None


def _get_identity_signing_key() -> str:
    """Return the HMAC key the proxy uses to sign ``X-User-Id``.

    ``PROXY_IDENTITY_SIGNING_KEY`` when set, otherwise ``API_AUTH_TOKEN``.

    The fallback is what the deployment shipped with, and it makes the shared
    bearer token double as the identity-signing key — so *every* holder of
    ``API_AUTH_TOKEN`` (the dashboard proxy, but also every external agent
    wired to the hosted MCP servers, which authenticate reads with that same
    shared token, see ``neura.server.mcp_auth``) can mint a valid signature
    for any user id, including a stored admin's. Setting the dedicated key
    on the backend *and* the proxy separates "may call the API" from "may say
    who the caller is". Until it is set, the weaker property holds; the
    warning below is the only place that says so at runtime.
    """
    from neura.config import get_settings

    dedicated = getattr(get_settings(), "PROXY_IDENTITY_SIGNING_KEY", "")
    if dedicated:
        return dedicated
    return _get_api_auth_token()


_SHARED_SIGNING_KEY_WARNED = False


def _warn_once_if_signing_key_is_shared_token(key: str) -> None:
    """Warn the first time a request is verified with the shared bearer token.

    Once per process, not once per request: this is a deployment property, so
    repeating it on every call would only bury it.
    """
    global _SHARED_SIGNING_KEY_WARNED
    if _SHARED_SIGNING_KEY_WARNED or not key or key != _get_api_auth_token():
        return
    _SHARED_SIGNING_KEY_WARNED = True
    logger.warning(
        "api.identity_signing_key_is_shared_bearer_token",
        hint="set PROXY_IDENTITY_SIGNING_KEY on the backend and on the dashboard proxy",
    )


def _verify_user_id_signature(request: Request) -> str | None:
    """Verify the X-User-Id header has a valid HMAC signature from the proxy.

    The Next.js proxy signs X-User-Id with HMAC-SHA256 using
    ``PROXY_IDENTITY_SIGNING_KEY`` (falling back to ``API_AUTH_TOKEN``) as the
    key.  Without a valid X-User-Id-Signature header, the user ID
    is rejected — preventing impersonation by direct API callers.

    Returns the verified user ID, or None if missing/invalid.
    """
    user_id = request.headers.get("x-user-id")
    if not user_id:
        return None

    signature = request.headers.get("x-user-id-signature")
    if not signature:
        logger.warning("api.user_id_without_signature", user_id=user_id[:8])
        return None

    # Use the same key the proxy uses. Without a configured key, proxy identity
    # headers cannot be trusted.
    key = _get_identity_signing_key()
    _warn_once_if_signing_key_is_shared_token(key)
    if not key:
        logger.warning("api.user_id_signature_without_configured_key", user_id=user_id[:8])
        return None
    expected = hmac.new(key.encode(), user_id.encode(), "sha256").hexdigest()

    if not hmac.compare_digest(expected, signature):
        logger.warning("api.user_id_signature_mismatch", user_id=user_id[:8])
        return None

    return user_id


def _proxy_user_is_active(request: Request) -> bool:
    """Return the Better Auth active flag forwarded by the trusted proxy."""
    raw = request.headers.get("x-user-is-active")
    if raw is None:
        return True
    return raw.strip().lower() not in {"0", "false", "no"}


def _user_value(user: object, key: str) -> object | None:
    if isinstance(user, dict):
        return user.get(key)
    return getattr(user, key, None)


def _raise_if_inactive_user(user: object) -> None:
    is_active = _user_value(user, "is_active")
    if is_active is None:
        is_active = _user_value(user, "isActive")
    if is_active is False:
        raise HTTPException(status_code=403, detail="Account is inactive")


def _warn_on_role_header_mismatch(request: Request, user: object | None) -> None:
    """Log when ``X-User-Role`` claims admin but the stored role disagrees.

    The header is never authority (see :func:`_populate_user_from_proxy`), but
    a request that *claims* admin while the ``users`` row says otherwise is
    either a stale Better Auth session or someone probing the gate with the
    shared token. Either is worth a warning; neither changes the outcome.

    ``user`` is ``None`` on the no-DB fallback path, where the effective role
    is always ``viewer``.
    """
    header_role = request.headers.get("x-user-role")
    if header_role != "admin":
        return
    stored_role = _user_value(user, "role") if user is not None else "viewer"
    if stored_role == "admin":
        return
    raw_user_id = request.headers.get("x-user-id") or ""
    logger.warning(
        "api.role_header_claimed_admin_but_stored_role_differs",
        user_id=raw_user_id[:8],
        stored_role=stored_role,
    )


def _drop_admin_on_unverified_email_link(existing, *, signed_user_id: str):
    """Strip admin from a row that an *unsigned* header picked.

    The email-match branch of :func:`_populate_user_from_proxy` runs only when
    the *signed* ``X-User-Id`` is absent from ``users``, so the row it adopts
    is chosen by ``X-User-Email`` — which carries no signature of its own.
    Keeping the stored role there (the whole point of the surrounding change)
    would hand that row's admin privilege to whoever asserts the address:

    * a shared-token holder signs an unused id and names an admin's email; or
    * the auth server does not verify addresses at sign-up — it enforces only
      the ``@abhirupghosh.com`` suffix — so registering an address that a legacy
      admin row already claims but Better Auth has not yet seen does the same
      with no shared token at all.

    So the link is honoured (the caller is very likely the same human, with a
    Better Auth primary key that differs from the legacy ``users.id``) but it
    is never privileged: an unverified link grants ``viewer``, in memory only,
    exactly like ``X-User-Is-Active: false`` can only reduce. Promotion needs
    a deliberate operator statement — record the Better Auth id in
    ``users.auth_user_id`` (the signed id must then match it exactly), point
    ``users.id`` at the Better Auth id, or grant admin on the row that already
    carries it.

    Note this reduces *privilege*, not *reachability*: an unverified email
    still binds the request to the matched row's data, for admin and
    non-admin rows alike. That is a property of email-keyed adoption itself
    and is tracked as a follow-up, not something the role fix can close.
    """
    if _user_value(existing, "role") != ADMIN_ROLE:
        return existing
    if _user_value(existing, "id") == signed_user_id:
        return existing
    linked = _user_value(existing, "auth_user_id")
    if isinstance(linked, str) and linked and linked == signed_user_id:
        # An operator recorded this Better Auth id on the row
        # (``users.auth_user_id``): the link is verified, not asserted.
        return existing
    logger.warning(
        "api.admin_dropped_for_unverified_email_link",
        signed_user_id=signed_user_id[:8],
        stored_user_id=str(_user_value(existing, "id"))[:8],
    )
    if isinstance(existing, dict):
        existing["role"] = "viewer"
    else:
        existing.role = "viewer"
    return existing


def require_verified_identity(request: Request) -> None:
    """403 when the caller's row was adopted by the unsigned ``X-User-Email``.

    Such a request may read as that row, but must not create durable
    credentials or identity mappings for it (API tokens, OAuth identity links,
    stored Codex credentials): those later authenticate or resolve as the row
    itself, with its stored role, bypassing the email-link demotion. An
    operator verifies the link by setting ``users.auth_user_id``.
    """
    if getattr(request.state, "identity_link_unverified", False):
        raise HTTPException(
            status_code=403,
            detail="This action requires a verified account link; ask an admin",
        )


async def _populate_user_from_proxy(request: Request, user_id: str) -> None:
    """Set request.state.user from a proxy-forwarded Better Auth user ID.

    Tries the Neura ``users`` table first (backward compat). If the ID is not
    found there, tries the forwarded email before falling back to creating a
    local ``users`` row for the Better Auth identity. This keeps foreign-keyed
    tables like ``user_linear_tokens`` writable.
    """
    db_pool = _get_db_pool(request)
    email = request.headers.get("x-user-email", "")
    name = request.headers.get("x-user-name", "") or email or "Unknown User"
    is_active = _proxy_user_is_active(request)

    def apply_proxy_user_fields(user):
        """Apply the proxy headers that are *allowed* to affect this request.

        Only ``X-User-Id`` is HMAC-signed (key: ``API_AUTH_TOKEN``). Every
        other proxy header is attacker-controlled for anyone holding that
        shared token, so the only one honoured here is the one that can
        *reduce* privilege: ``X-User-Is-Active: false`` deactivates.

        ``user.role`` is deliberately left alone — it is whatever the
        ``users`` row says. Signing ``X-User-Role`` would not help: the
        signing key *is* the shared token, so a caller who can sign a user
        id can sign any role. Authority for role is the stored column.
        """
        _warn_on_role_header_mismatch(request, user)
        if not is_active:
            user.is_active = False
        return user

    if db_pool:
        from neura.db.models.user import User
        from neura.db.repositories.user_repo import UserRepository

        user_repo = UserRepository(db=db_pool)
        user = await user_repo.get_by_id(user_id)
        if user:
            request.state.user = apply_proxy_user_fields(user)
            return

        # An operator-recorded link (``users.auth_user_id``) binds this signed
        # Better Auth id to a legacy row. Checked before the email fallback so
        # a verified identity never depends on the unsigned X-User-Email.
        linked = await user_repo.get_by_auth_user_id(user_id)
        if isinstance(linked, User):
            request.state.user = apply_proxy_user_fields(linked)
            return

        # Better Auth may use a different primary key from the legacy users
        # table. Reuse the existing row for this email when present so
        # downstream FK writes continue to target the canonical user ID.
        if email:
            existing = await user_repo.get_by_email_any_status(email)
            if existing:
                existing = _drop_admin_on_unverified_email_link(existing, signed_user_id=user_id)
                # The row was chosen by an unsigned header. Mark it so
                # credential-minting routes (/api/me/api-tokens) refuse: a
                # token minted here would later authenticate as the stored
                # row directly, with its stored role, bypassing the demotion.
                request.state.identity_link_unverified = True
                # Adopted as stored, and never written to. An inactive row
                # stays inactive: ``is_active`` is local state that only an
                # operator clears, and letting a proxy header flip it back
                # would make deactivation a suggestion rather than the
                # revocation lever docs/encyclopedia/db/users.md promises.
                request.state.user = apply_proxy_user_fields(existing)
                return

            password_hash = await asyncio.to_thread(User.hash_password, User.generate_id())

            try:
                created = await user_repo.create(
                    User(
                        id=user_id,
                        email=email,
                        name=name,
                        password_hash=password_hash,
                        api_token=None,
                        # NOT ``role`` — a first-login row is always a viewer.
                        # ``role`` here comes from the unsigned ``X-User-Role``
                        # header, and this INSERT is the only place it could
                        # become *persisted* state now that the email-match
                        # branch above adopts the stored row without writing to
                        # it. Every admin gate in the app now reads the role
                        # off this row via ``neura.server.authz`` — the purge
                        # routes, the automations org scope, and the telemetry
                        # read scopes (``api_telemetry._is_org_admin``). If the
                        # INSERT took the header, anyone who can sign an unseen
                        # user id would defeat all of them at once: first
                        # request mints an admin row, every later request reads
                        # it straight back. Promotion to admin is an explicit
                        # grant on the row, never a header.
                        role="viewer",
                        agent_slot=None,
                        is_active=is_active,
                        created_at=datetime.now(UTC),
                        updated_at=datetime.now(UTC),
                    )
                )
                request.state.user = created
                _schedule_notion_auto_link(request, user_id=user_id, email=email)
                return
            except Exception as exc:
                if not _is_integrity_error(exc):
                    raise
                # Another concurrent request won the first-login race. Reuse
                # the canonical row instead of surfacing a 500.
                existing = await user_repo.get_by_id(user_id)
                if not existing:
                    existing = await user_repo.get_by_email_any_status(email)
                    if existing:
                        # Same guard as the non-race path above.
                        existing = _drop_admin_on_unverified_email_link(
                            existing, signed_user_id=user_id
                        )
                        request.state.identity_link_unverified = True
                if existing:
                    request.state.user = apply_proxy_user_fields(existing)
                    return
                raise

    # Better Auth user — proxy forwards identity headers alongside X-User-Id.
    # Build a minimal user dict so downstream code (e.g. _get_user_id) works.
    #
    # ``role`` is hard-coded to ``viewer``: with no db_pool there is no stored
    # row to read authority from, and the only other candidate is the unsigned
    # ``X-User-Role`` header. Fail closed rather than let a header decide.
    _warn_on_role_header_mismatch(request, None)
    request.state.user = {
        "id": user_id,
        "email": email,
        "name": name,
        "role": "viewer",
        "is_active": is_active,
    }


def _is_integrity_error(exc: Exception) -> bool:
    return (
        isinstance(exc, asyncpg.UniqueViolationError) or getattr(exc, "sqlstate", None) == "23505"
    )


def _schedule_notion_auto_link(request: Request, *, user_id: str, email: str | None) -> None:
    """Fire-and-forget the Notion identity auto-link for a freshly-created user.

    Called from the user-creation branch of :func:`_populate_user_from_proxy`
    after the new ``users`` row commits. Must NEVER block sign-in or
    raise — the entire body is guarded and the actual lookup runs in a
    background task. If Notion is misconfigured, unreachable, or the
    user isn't in the workspace, we log a warning and move on.

    The link is expected to land within a few hundred ms of first
    sign-in; downstream code that reads ``user_identity_links`` (e.g.
    the Phase 4b fan-out resolver) tolerates the gap by no-opping
    when the row is absent.
    """
    try:
        ctx = getattr(request.app.state, "ctx", None)
        identity_repo = getattr(ctx, "user_identity_link_repo", None) if ctx else None
        if identity_repo is None:
            return

        from neura.config import get_settings
        from neura.notion.identity_auto_linker import auto_link_notion_identity

        notion_token = get_settings().NOTION_TOKEN
        if not notion_token:
            return

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        task = loop.create_task(
            auto_link_notion_identity(
                user_id=user_id,
                email=email,
                identity_repo=identity_repo,
                notion_token=notion_token,
            )
        )
        # Keep a strong reference so the GC doesn't drop the task mid-flight
        # (see https://docs.python.org/3/library/asyncio-task.html#asyncio.create_task).
        _BACKGROUND_AUTO_LINK_TASKS.add(task)
        task.add_done_callback(_BACKGROUND_AUTO_LINK_TASKS.discard)
    except Exception:
        logger.warning("auth.notion_auto_link_schedule_failed", user_id=user_id, exc_info=True)


_BACKGROUND_AUTO_LINK_TASKS: set[asyncio.Task[object | None]] = set()


async def api_auth_dependency(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),  # noqa: B008
) -> str:
    """FastAPI dependency that enforces bearer-token authentication.

    Authentication flow:
    1. Check the shared API_AUTH_TOKEN first (fast path, no DB hit).
    2. Fall back to per-user API token lookup in the database.

    Returns the shared token for shared-token auth, the user ID for per-user
    auth.

    Raises:
        HTTPException 401: When the token is missing or invalid.
    """
    if credentials is None:
        raise HTTPException(status_code=401, detail="Invalid or missing API token")
    token = credentials.credentials

    # 1. Check shared token first (fast path, no DB hit)
    if verify_api_token(token):
        # The proxy forwards the authenticated user's ID via X-User-Id
        # with an HMAC signature to prevent impersonation.
        forwarded_uid = _verify_user_id_signature(request)
        if forwarded_uid:
            await _populate_user_from_proxy(request, forwarded_uid)
            _raise_if_inactive_user(getattr(request.state, "user", None))
        return token

    # 2. Check per-user API tokens via the database
    db_pool = _get_db_pool(request)
    if db_pool:
        from neura.db.repositories.user_repo import UserRepository

        user_repo = UserRepository(db=db_pool)
        user = await user_repo.get_by_api_token(token)
        if user:
            request.state.user = user
            _raise_if_inactive_user(user)
            return user.id

    logger.warning("api.auth_failed", token_prefix=token[:8] if len(token) >= 8 else "***")
    raise HTTPException(status_code=401, detail="Invalid or missing API token")


class RateLimiter:
    """Sliding-window rate limiter keyed by token.

    Works entirely in-memory.  A future enhancement can swap in Redis
    without changing the public interface.

    Args:
        max_requests: Maximum number of requests allowed per window.
        window_seconds: Length of the sliding window in seconds.
    """

    def __init__(self, max_requests: int = 100, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, list[float]] = defaultdict(list)

    def is_allowed(self, key: str) -> bool:
        """Return True if *key* has not exceeded the rate limit."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        # Prune expired timestamps
        self._hits[key] = [t for t in self._hits[key] if t > cutoff]
        if len(self._hits[key]) >= self.max_requests:
            return False
        self._hits[key].append(now)
        return True

    def retry_after(self, key: str) -> int:
        """Whole seconds until *key* may make another request (0 when it may now).

        Read-only: the oldest hit that has to leave the window for a slot to free
        decides it, rounded up so a client that waits exactly this long is allowed.
        """
        hits = self._hits.get(key)
        if not hits or len(hits) < self.max_requests:
            return 0
        frees_at = hits[len(hits) - self.max_requests] + self.window_seconds
        return max(1, math.ceil(frees_at - time.monotonic()))

    def reset(self, key: str | None = None) -> None:
        """Reset counters.  If *key* is None, reset all keys."""
        if key is None:
            self._hits.clear()
        else:
            self._hits.pop(key, None)


# Module-level singletons — shared across requests.
# TODO(SAI): Replace in-memory rate limiter with Redis-backed implementation
# for multi-instance deployments.
#
# Two buckets keep write traffic strict while letting interactive dashboards
# burst (NEURA-654). The strict limiter applies to the legacy
# ``rate_limit_dependency`` and protects write endpoints; the relaxed limiter
# is consumed by ``read_rate_limit_dependency`` and protects telemetry read
# routes that fan out into 20+ SWR hooks per dashboard interaction. The two
# limiters track independent sliding windows per key.
_rate_limiter = RateLimiter(max_requests=100, window_seconds=60)
_telemetry_read_rate_limiter = RateLimiter(max_requests=500, window_seconds=60)
# Safari issues many Range GETs while seeking a 100 MB recording. Keep
# that burst off the dashboard write bucket (100/60s).
_media_rate_limiter = RateLimiter(max_requests=2000, window_seconds=60)


# The employee native-session routes (/api/employee/sessions/*, v1 and v2) get their
# own per-employee bucket, sized by Settings.EMPLOYEE_SESSIONS_RATE_LIMIT_PER_MINUTE
# and built on first use. One object-transport upload is 2N + 3 calls or more, so a
# backfill emptied the shared 100/60s bucket that the same personal token also
# spends on telemetry uploads.
_employee_sessions_rate_limiter: RateLimiter | None = None
# Per-employee sub-limits inside that bucket, keyed by the route (endpoint) name, each
# sized by its Settings value and built on first use. Every request still spends the
# main session bucket first.
_EMPLOYEE_SESSIONS_ROUTE_LIMITS = {
    "begin_object_upload": "EMPLOYEE_SESSIONS_BEGIN_RATE_LIMIT_PER_MINUTE",
    "complete_object_upload": "EMPLOYEE_SESSIONS_COMPLETE_RATE_LIMIT_PER_MINUTE",
    "check_existing_uploads": "EMPLOYEE_SESSIONS_EXISTS_RATE_LIMIT_PER_MINUTE",
}
_employee_sessions_route_limiters: dict[str, RateLimiter] = {}


def get_rate_limiter() -> RateLimiter:
    """Return the module-level strict RateLimiter singleton (100/60s)."""
    return _rate_limiter


def get_read_rate_limiter() -> RateLimiter:
    """Return the relaxed read RateLimiter singleton (500/60s, NEURA-654)."""
    return _telemetry_read_rate_limiter


def get_media_rate_limiter() -> RateLimiter:
    """Return the evidence-media RateLimiter singleton (2000/60s)."""
    return _media_rate_limiter


def get_employee_sessions_rate_limiter() -> RateLimiter:
    """Return the employee native-session RateLimiter singleton (Settings-sized, per 60s)."""
    global _employee_sessions_rate_limiter
    if _employee_sessions_rate_limiter is None:
        from neura.config import get_settings

        _employee_sessions_rate_limiter = RateLimiter(
            max_requests=get_settings().EMPLOYEE_SESSIONS_RATE_LIMIT_PER_MINUTE,
            window_seconds=60,
        )
    return _employee_sessions_rate_limiter


def get_employee_sessions_route_limiter(route_name: str) -> RateLimiter | None:
    """The sub-limiter of one employee native-session route, None if it has none."""
    setting = _EMPLOYEE_SESSIONS_ROUTE_LIMITS.get(route_name)
    if setting is None:
        return None
    limiter = _employee_sessions_route_limiters.get(route_name)
    if limiter is None:
        from neura.config import get_settings

        limiter = RateLimiter(max_requests=getattr(get_settings(), setting), window_seconds=60)
        _employee_sessions_route_limiters[route_name] = limiter
    return limiter


def _rate_limit_key(request: Request, token: str) -> str:
    """Return the limiter bucket for an authenticated request.

    Browser traffic reaches FastAPI through the Next.js proxy with the shared
    ``API_AUTH_TOKEN`` plus a signed per-user identity header.  Auth has already
    verified that signature and populated ``request.state.user`` before this
    helper runs, so prefer the user ID when present.  Direct shared-token calls
    and per-user API-token calls keep the existing token/user-id bucket.
    """
    user = getattr(request.state, "user", None)
    user_id = _user_value(user, "id") if user is not None else None
    if isinstance(user_id, str) and user_id:
        return f"user:{user_id}"
    return token if token else (request.client.host if request.client else "unknown")


def _enforce(
    limiter: RateLimiter,
    key: str,
    event: str,
    *,
    detail: str | dict[str, str] = "Rate limit exceeded",
) -> None:
    """Admit one request for *key* or raise 429 with ``Retry-After`` (whole seconds)."""
    if not limiter.is_allowed(key):
        logger.warning(event, key=key[:8] if len(key) >= 8 else "***")
        raise HTTPException(
            status_code=429,
            detail=detail,
            headers={"Retry-After": str(max(1, limiter.retry_after(key)))},
        )


async def rate_limit_dependency(
    request: Request,
    token: str = Depends(api_auth_dependency),
) -> str:
    """FastAPI dependency that combines auth + per-token rate limiting.

    Returns the validated token on success.

    Raises:
        HTTPException 429: When the rate limit is exceeded.
    """
    _enforce(get_rate_limiter(), _rate_limit_key(request, token), "api.rate_limited")
    return token


async def read_rate_limit_dependency(
    request: Request,
    token: str = Depends(api_auth_dependency),
) -> str:
    """FastAPI dependency for read-heavy routes with a relaxed limit (NEURA-654).

    Telemetry dashboards mount 3-7 SWR hooks per preset and each preset switch
    bursts 20-30 requests in a few seconds. The strict 100/60s window trips
    on normal interactive use; this 500/60s limiter is reserved for the
    read-only ``/api/telemetry/*`` GET endpoints. Write endpoints (POSTs)
    continue to use ``rate_limit_dependency``.

    Returns the validated token on success.

    Raises:
        HTTPException 429: When the relaxed limit is exceeded.
    """
    _enforce(get_read_rate_limiter(), _rate_limit_key(request, token), "api.read_rate_limited")
    return token


async def media_rate_limit_dependency(
    request: Request,
    token: str = Depends(api_auth_dependency),
) -> str:
    """Auth + a high Range-GET budget for ``GET /api/evidence/{id}/media``."""
    _enforce(get_media_rate_limiter(), _rate_limit_key(request, token), "api.media_rate_limited")
    return token


async def employee_sessions_rate_limit_dependency(
    request: Request,
    token: str = Depends(api_auth_dependency),
) -> str:
    """Auth + the employee native-session bucket, separate from the shared limiter.

    Authentication is exactly ``api_auth_dependency`` (the routes still require a
    verified personal employee token in their own ``_actor`` dependency). The 429
    carries a constant ``detail.code`` (``rate_limited``) so a client can tell it from
    the route's own 429 ``upload_quota_exceeded``, plus ``Retry-After``.
    """
    key = _rate_limit_key(request, token)
    detail = {"code": "rate_limited", "message": "Rate limit exceeded"}
    _enforce(
        get_employee_sessions_rate_limiter(),
        key,
        "api.employee_sessions_rate_limited",
        detail=detail,
    )
    # Costly v2 upload calls also spend their own, smaller per-employee bucket (same
    # 429 shape, so the CLI waits it out like any other throttling).
    scope = getattr(request, "scope", None)
    route = scope.get("route") if isinstance(scope, dict) else None
    route_limiter = get_employee_sessions_route_limiter(getattr(route, "name", None) or "")
    if route_limiter is not None:
        _enforce(route_limiter, key, "api.employee_sessions_route_rate_limited", detail=detail)
    return token
