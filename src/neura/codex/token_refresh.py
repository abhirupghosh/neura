"""Redis-backed token refresh broker for Codex chatgptAuthTokens flow.

When the Codex app-server receives a 401 from OpenAI, it emits an
``account/chatgptAuthTokens/refresh`` notification.  The CodexProvider
calls ``request_refresh`` which publishes a request and waits (up to 10s)
for the frontend to supply fresh JWTs via ``supply_tokens``.
"""

from __future__ import annotations

import json

import structlog

from neura.errors import CodexTokenRefreshTimeoutError
from neura.redis_keys import codex_token_refresh_response

logger = structlog.get_logger(__name__)

_REFRESH_TIMEOUT_SECONDS = 10


class TokenRefreshBroker:
    """Mediates token refresh between Codex app-server and the user's browser."""

    def __init__(self, redis_url: str) -> None:
        self._redis_url = redis_url

    async def request_refresh(self, user_id: str) -> tuple[str, str]:
        """Wait up to 10s for the frontend to supply fresh ChatGPT tokens.

        Returns:
            (id_token, access_token) plaintext.

        Raises:
            CodexTokenRefreshTimeoutError: If no tokens arrive within the deadline.
        """
        from redis.asyncio import Redis

        redis = Redis.from_url(self._redis_url)
        try:
            key = codex_token_refresh_response(user_id)
            result = await redis.blpop(key, timeout=_REFRESH_TIMEOUT_SECONDS)
            if result is None:
                raise CodexTokenRefreshTimeoutError(
                    f"Token refresh timed out after {_REFRESH_TIMEOUT_SECONDS}s for user {user_id}"
                )
            _, raw = result
            payload = json.loads(raw)
            logger.info("codex.token_refresh_received", user_id=user_id)
            return payload["id_token"], payload["access_token"]
        finally:
            await redis.aclose()

    async def supply_tokens(
        self, user_id: str, id_token: str, access_token: str
    ) -> None:
        """Called by the API endpoint when the frontend supplies fresh tokens.

        Pushes tokens to the Redis list so the waiting ``request_refresh``
        call unblocks.
        """
        from redis.asyncio import Redis

        redis = Redis.from_url(self._redis_url)
        try:
            key = codex_token_refresh_response(user_id)
            payload = json.dumps({"id_token": id_token, "access_token": access_token})
            await redis.rpush(key, payload)
            # Expire the key after 30s in case no one is waiting
            await redis.expire(key, 30)
            logger.info("codex.token_refresh_supplied", user_id=user_id)
        finally:
            await redis.aclose()
