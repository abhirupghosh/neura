"""Shared LLM usage accounting helpers."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if hasattr(value, "model_dump"):
        return _plain(value.model_dump())
    if hasattr(value, "__dict__"):
        return {
            key: _plain(item)
            for key, item in vars(value).items()
            if not key.startswith("_")
        }
    return value


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class LLMUsage(BaseModel):
    """Normalized token and cost counters from an LLM provider response."""

    provider: str = "openrouter"
    model: str | None = None
    provider_request_id: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    total_tokens: int = 0
    cost_credits: float | None = None

    @classmethod
    def from_openrouter_response(cls, response: Any) -> LLMUsage | None:
        """Extract normalized usage from an OpenRouter response or stream chunk."""
        body = _plain(response)
        if not isinstance(body, dict):
            return None

        raw_usage = body.get("usage")
        if not isinstance(raw_usage, dict) or not raw_usage:
            return None

        prompt_details = raw_usage.get("prompt_tokens_details")
        if not isinstance(prompt_details, dict):
            prompt_details = {}
        completion_details = raw_usage.get("completion_tokens_details")
        if not isinstance(completion_details, dict):
            completion_details = {}

        prompt_tokens = _int(raw_usage.get("prompt_tokens", raw_usage.get("input_tokens")))
        completion_tokens = _int(
            raw_usage.get("completion_tokens", raw_usage.get("output_tokens"))
        )
        reasoning_tokens = _int(
            raw_usage.get("reasoning_tokens", completion_details.get("reasoning_tokens"))
        )
        cached_tokens = _int(
            raw_usage.get(
                "cached_tokens",
                prompt_details.get("cached_tokens", raw_usage.get("cache_read_input_tokens")),
            )
        )
        cache_write_tokens = _int(
            raw_usage.get(
                "cache_write_tokens",
                prompt_details.get(
                    "cache_write_tokens",
                    raw_usage.get("cache_creation_input_tokens"),
                ),
            )
        )
        total_tokens = _int(raw_usage.get("total_tokens")) or prompt_tokens + completion_tokens

        return cls(
            model=str(body["model"]) if body.get("model") else None,
            provider_request_id=str(body["id"]) if body.get("id") else None,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            reasoning_tokens=reasoning_tokens,
            cached_tokens=cached_tokens,
            cache_write_tokens=cache_write_tokens,
            total_tokens=total_tokens,
            cost_credits=_float_or_none(raw_usage.get("cost")),
        )
