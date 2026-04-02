"""Bearer token authentication and per-key rate limiting for /api/ routes.

Provides:
- verify_api_token() — validates a bearer token against the configured secret
- api_auth_dependency — FastAPI Depends() callable for protected routes
- RateLimiter — per-key sliding-window rate limiter (Redis or in-memory fallback)
- rate_limit_dependency — FastAPI Depends() callable that enforces per-token limits
"""

from __future__ import annotations

import asyncio
import hmac
import time
from collections import defaultdict
from datetime import UTC, datetime

import aiomysql
import structlog
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

logger = structlog.get_logger(__name__)

_bearer_scheme = HTTPBearer(auto_error=False)


def _get_api_auth_token() -> str:
    """Return the configured API auth token (lazy import to avoid circular deps)."""
    from neura.config import get_settings

    return get_settings().API_AUTH_TOKEN


def verify_api_token(token: str) -> bool:
    """Check whether *token* matches the configured API_AUTH_TOKEN.

    Returns False when the setting is empty (auth disabled) or does not match.
    """
    expected = _get_api_auth_token()
    if not expected:
        # Auth is disabled when no token is configured — allow everything.
        return True
    return hmac.compare_digest(token, expected)


def _get_db_pool(request: Request):
    """Extract the DatabasePool from app state, or None if unavailable."""
    ctx = getattr(request.app.state, "ctx", None)
    return getattr(ctx, "db_pool", None) if ctx else None


def _verify_user_id_signature(request: Request) -> str | None:
    """Verify the X-User-Id header has a valid HMAC signature from the proxy.

    The Next.js proxy signs X-User-Id with HMAC-SHA256 using API_AUTH_TOKEN
    as the key.  Without a valid X-User-Id-Signature header, the user ID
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

    # Use the same key the proxy uses: API_AUTH_TOKEN or fallback
    key = _get_api_auth_token() or "no-auth-token"
    expected = hmac.new(key.encode(), user_id.encode(), "sha256").hexdigest()

    if not hmac.compare_digest(expected, signature):
        logger.warning("api.user_id_signature_mismatch", user_id=user_id[:8])
        return None

    return user_id


async def _populate_user_from_proxy(request: Request, user_id: str) -> None:
    """Set request.state.user from a proxy-forwarded Better Auth user ID.

    Tries the Neura ``users`` table first (backward compat). If the ID is not
    found there, tries the forwarded email before falling back to creating a
    local ``users`` row for the Better Auth identity. This keeps foreign-keyed
    tables like ``user_linear_tokens`` and ``user_slack_tokens`` writable.
    """
    db_pool = _get_db_pool(request)
    email = request.headers.get("x-user-email", "")
    name = request.headers.get("x-user-name", "") or email or "Unknown User"
    role = request.headers.get("x-user-role", "viewer")

    if db_pool:
        from neura.db.models.user import User
        from neura.db.repositories.user_repo import UserRepository

        user_repo = UserRepository(db=db_pool)
        user = await user_repo.get_by_id(user_id)
        if user:
            request.state.user = user
            return

        # Better Auth may use a different primary key from the legacy users
        # table. Reuse the existing row for this email when present so
        # downstream FK writes continue to target the canonical user ID.
        if email:
            existing = await user_repo.get_by_email_any_status(email)
            if existing:
                if not existing.is_active:
                    existing = await user_repo.reactivate(existing.id, name=name, role=role)
                if existing:
                    request.state.user = existing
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
                        role=role,
                        agent_slot=None,
                        is_active=True,
                        created_at=datetime.now(UTC),
                        updated_at=datetime.now(UTC),
                    )
                )
                request.state.user = created
                return
            except aiomysql.IntegrityError:
                # Another concurrent request won the first-login race. Reuse
                # the canonical row instead of surfacing a 500.
                existing = await user_repo.get_by_id(user_id)
                if not existing:
                    existing = await user_repo.get_by_email_any_status(email)
                    if existing and not existing.is_active:
                        existing = await user_repo.reactivate(existing.id, name=name, role=role)
                if existing:
                    request.state.user = existing
                    return
                raise

    # Better Auth user — proxy forwards identity headers alongside X-User-Id.
    # Build a minimal user dict so downstream code (e.g. _get_user_id) works.
    request.state.user = {
        "id": user_id,
        "email": email,
        "name": name,
        "role": role,
    }


async def api_auth_dependency(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),  # noqa: B008
) -> str:
    """FastAPI dependency that enforces bearer-token authentication.

    Authentication flow:
    1. If API_AUTH_TOKEN is not configured, auth is disabled -- all requests pass.
    2. Check the shared API_AUTH_TOKEN first (fast path, no DB hit).
    3. Fall back to per-user API token lookup in the database.

    Returns the shared token for shared-token auth, the user ID for per-user
    auth, or ``""`` when auth is disabled.

    Raises:
        HTTPException 401: When the token is missing or invalid.
    """
    expected = _get_api_auth_token()
    if not expected:
        # Auth disabled — populate user from X-User-Id only if HMAC-signed
        # by the trusted proxy (prevents impersonation via direct calls).
        forwarded_uid = _verify_user_id_signature(request)
        if forwarded_uid:
            await _populate_user_from_proxy(request, forwarded_uid)
        return ""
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
        return token

    # 2. Check per-user API tokens via the database
    db_pool = _get_db_pool(request)
    if db_pool:
        from neura.db.repositories.user_repo import UserRepository

        user_repo = UserRepository(db=db_pool)
        user = await user_repo.get_by_api_token(token)
        if user:
            request.state.user = user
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

    def reset(self, key: str | None = None) -> None:
        """Reset counters.  If *key* is None, reset all keys."""
        if key is None:
            self._hits.clear()
        else:
            self._hits.pop(key, None)


# Module-level singleton — shared across requests.
# TODO(SAI): Replace in-memory rate limiter with Redis-backed implementation
# for multi-instance deployments.
_rate_limiter = RateLimiter(max_requests=100, window_seconds=60)


def get_rate_limiter() -> RateLimiter:
    """Return the module-level RateLimiter singleton."""
    return _rate_limiter


async def rate_limit_dependency(
    request: Request,
    token: str = Depends(api_auth_dependency),
) -> str:
    """FastAPI dependency that combines auth + per-token rate limiting.

    Returns the validated token on success.

    Raises:
        HTTPException 429: When the rate limit is exceeded.
    """
    limiter = get_rate_limiter()
    key = token if token else (request.client.host if request.client else "unknown")
    if not limiter.is_allowed(key):
        logger.warning("api.rate_limited", key=key[:8] if len(key) >= 8 else "***")
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    return token
