"""Token usage tracking for agent sessions (NEURA-295).

Records prompt / completion token counts per session and provides
helpers for extracting usage from Vercel AI Gateway (OpenAI-compatible) responses.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

import structlog

from neura.redis_keys import token_usage_key

log = structlog.get_logger()

# Default TTL for token usage keys: 24 hours.
_TOKEN_USAGE_TTL = 86_400


@dataclass
class TokenUsage:
    """Token usage counters for a single request or session total."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
        )


class TokenTracker:
    """Track token usage per session, persisted to Redis.

    When *redis* is ``None`` the tracker operates in memory-only mode
    (useful for testing or single-process deployments).
    """

    def __init__(self, redis: Any | None = None) -> None:
        self._redis = redis
        # In-memory fallback keyed by session_id.
        self._local: dict[str, TokenUsage] = {}

    async def record(self, session_id: str, usage: TokenUsage) -> None:
        """Accumulate *usage* into the running total for *session_id*.

        Args:
            session_id: Session identifier.
            usage: Token counts to add.
        """
        if self._redis is not None:
            key = token_usage_key(session_id)
            existing_raw = await self._redis.get(key)
            if existing_raw:
                existing = TokenUsage(**json.loads(existing_raw))
                merged = existing + usage
            else:
                merged = usage
            await self._redis.set(key, json.dumps(asdict(merged)), ex=_TOKEN_USAGE_TTL)
        else:
            current = self._local.get(session_id, TokenUsage())
            self._local[session_id] = current + usage

        log.debug(
            "token_usage_recorded",
            session_id=session_id,
            prompt=usage.prompt_tokens,
            completion=usage.completion_tokens,
        )

    async def get_session_total(self, session_id: str) -> TokenUsage:
        """Return the accumulated token usage for *session_id*.

        Args:
            session_id: Session identifier.

        Returns:
            Accumulated TokenUsage (zeros if nothing recorded).
        """
        if self._redis is not None:
            key = token_usage_key(session_id)
            raw = await self._redis.get(key)
            if raw:
                return TokenUsage(**json.loads(raw))
            return TokenUsage()
        return self._local.get(session_id, TokenUsage())

    @staticmethod
    def extract_usage(response: dict[str, Any]) -> TokenUsage:
        """Parse token usage from a gateway Chat Completions response.

        The gateway returns OpenAI-shaped usage in ``response["usage"]`` with keys
        ``prompt_tokens``, ``completion_tokens``, and ``total_tokens``.

        Args:
            response: The parsed JSON response body from the gateway.

        Returns:
            Extracted TokenUsage.
        """
        usage = response.get("usage", {})
        prompt = int(usage.get("prompt_tokens", 0))
        completion = int(usage.get("completion_tokens", 0))
        total = int(usage.get("total_tokens", prompt + completion))
        return TokenUsage(
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=total,
        )
