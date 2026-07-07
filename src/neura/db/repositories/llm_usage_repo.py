"""Repository for durable LLM usage accounting."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from neura.db.repositories.base import BaseRepository
from neura.llm_usage import LLMUsage

UsageGroupBy = Literal["day", "model", "provider", "source"]


class LLMUsageRepository(BaseRepository):
    """Persist and aggregate per-user LLM usage events."""

    TABLE = "llm_usage_events"

    async def record_event(
        self,
        *,
        user_id: str,
        provider: str,
        source: str,
        model: str | None,
        usage: LLMUsage,
        project_id: str | None = None,
        conversation_id: int | None = None,
        message_id: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        """Insert a single usage event and return its id."""
        effective_model = model or usage.model
        return await self._execute_insert(
            f"INSERT INTO {self.TABLE} "
            "(user_id, project_id, conversation_id, message_id, provider, source, model, "
            "provider_request_id, prompt_tokens, completion_tokens, reasoning_tokens, "
            "cached_tokens, cache_write_tokens, total_tokens, cost_credits, metadata) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                user_id,
                project_id,
                conversation_id,
                message_id,
                provider,
                source,
                effective_model,
                usage.provider_request_id,
                usage.prompt_tokens,
                usage.completion_tokens,
                usage.reasoning_tokens,
                usage.cached_tokens,
                usage.cache_write_tokens,
                usage.total_tokens,
                usage.cost_credits,
                json.dumps(metadata) if metadata is not None else None,
            ),
        )

    async def summarize_for_user(
        self,
        user_id: str,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        group_by: UsageGroupBy = "day",
    ) -> list[dict[str, Any]]:
        """Return usage totals for one user, grouped by a supported dimension."""
        group_sql = {
            "day": "DATE(created_at)",
            "model": "model",
            "provider": "provider",
            "source": "source",
        }[group_by]
        return await self._execute(
            f"SELECT {group_sql} AS bucket, "
            "SUM(prompt_tokens) AS prompt_tokens, "
            "SUM(completion_tokens) AS completion_tokens, "
            "SUM(reasoning_tokens) AS reasoning_tokens, "
            "SUM(cached_tokens) AS cached_tokens, "
            "SUM(cache_write_tokens) AS cache_write_tokens, "
            "SUM(total_tokens) AS total_tokens, "
            "SUM(cost_credits) AS cost_credits "
            f"FROM {self.TABLE} "
            "WHERE user_id = %s "
            "AND (%s IS NULL OR created_at >= %s) "
            "AND (%s IS NULL OR created_at < %s) "
            f"GROUP BY {group_sql} "
            "ORDER BY bucket DESC",
            (user_id, start, start, end, end),
        )

    async def summarize_for_conversation(
        self,
        conversation_id: int,
    ) -> dict[str, Any]:
        """Return total usage for a conversation."""
        rows = await self._execute(
            "SELECT SUM(prompt_tokens) AS prompt_tokens, "
            "SUM(completion_tokens) AS completion_tokens, "
            "SUM(reasoning_tokens) AS reasoning_tokens, "
            "SUM(cached_tokens) AS cached_tokens, "
            "SUM(cache_write_tokens) AS cache_write_tokens, "
            "SUM(total_tokens) AS total_tokens, "
            "SUM(cost_credits) AS cost_credits "
            f"FROM {self.TABLE} WHERE conversation_id = %s",
            (conversation_id,),
        )
        return rows[0] if rows else {}

    async def list_recent_for_user(
        self,
        user_id: str,
        *,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Return recent owner-scoped usage metadata without provider details."""
        bounded_limit = max(1, min(int(limit), 50))
        return await self._execute(
            "SELECT id, source, reasoning_tokens, total_tokens, created_at "
            f"FROM {self.TABLE} "
            "WHERE user_id = %s "
            "ORDER BY created_at DESC, id DESC "
            "LIMIT %s",
            (user_id, bounded_limit),
        )
