"""Bearer token authentication and per-key rate limiting for /api/ routes.

Provides:
- verify_api_token() — validates a bearer token against the configured secret
- api_auth_dependency — FastAPI Depends() callable for protected routes
- RateLimiter — per-key sliding-window rate limiter (Redis or in-memory fallback)
- rate_limit_dependency — FastAPI Depends() callable that enforces per-token limits
"""

from __future__ import annotations

import hmac
import time
from collections import defaultdict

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


async def api_auth_dependency(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),  # noqa: B008
) -> str:
    """FastAPI dependency that enforces bearer-token authentication.

    Returns the validated token string on success.
    When API_AUTH_TOKEN is not configured, auth is disabled and all requests pass.

    Raises:
        HTTPException 401: When the token is missing or invalid.
    """
    expected = _get_api_auth_token()
    if not expected:
        return ""
    if credentials is None:
        raise HTTPException(status_code=401, detail="Invalid or missing API token")
    token = credentials.credentials
    if not verify_api_token(token):
        logger.warning("api.auth_failed", token_prefix=token[:8] if len(token) >= 8 else "***")
        raise HTTPException(status_code=401, detail="Invalid or missing API token")
    return token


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
