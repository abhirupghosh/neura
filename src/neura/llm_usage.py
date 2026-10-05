"""Shared LLM usage accounting helpers."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

from neura.llm.gateway import PROVIDER_NAME
from neura.llm.models import estimate_cost_usd

type CostSource = Literal["gateway", "estimated"]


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
        return {key: _plain(item) for key, item in vars(value).items() if not key.startswith("_")}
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


def _gateway_cost(body: dict[str, Any], raw_usage: dict[str, Any]) -> float | None:
    """Return the USD cost the gateway reported for this response, if any.

    Checked in order: ``usage.cost``, ``usage.market_cost``, then the gateway's
    ``providerMetadata.gateway.cost`` (camel- or snake-case container).
    """
    for key in ("cost", "market_cost"):
        cost = _float_or_none(raw_usage.get(key))
        if cost is not None:
            return cost
    for container_key in ("providerMetadata", "provider_metadata"):
        container = body.get(container_key)
        if not isinstance(container, dict):
            continue
        gateway = container.get("gateway")
        if isinstance(gateway, dict):
            for key in ("cost", "marketCost", "market_cost"):
                cost = _float_or_none(gateway.get(key))
                if cost is not None:
                    return cost
    return None


class LLMUsage(BaseModel):
    """Normalized token and cost counters from a gateway response.

    ``cost_credits`` is USD. ``cost_source`` says whether the gateway reported it
    (``"gateway"``) or Neura computed it from token counts and the catalog list
    price (``"estimated"``); ``None`` means no cost is known.
    """

    provider: str = PROVIDER_NAME
    model: str | None = None
    provider_request_id: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    total_tokens: int = 0
    cost_credits: float | None = None
    cost_source: CostSource | None = None

    @classmethod
    def from_response(
        cls,
        response: Any,
        *,
        requested_model: str | None = None,
    ) -> LLMUsage | None:
        """Extract normalized usage from a gateway response or stream chunk.

        Returns ``None`` when the payload carries no ``usage`` (every stream chunk
        but the last). ``requested_model`` prices the estimate when the gateway
        reports no cost; it wins over the response's ``model`` because the catalog
        is keyed by the ids Neura requests.
        """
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
        completion_tokens = _int(raw_usage.get("completion_tokens", raw_usage.get("output_tokens")))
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
        response_model = str(body["model"]) if body.get("model") else None

        cost = _gateway_cost(body, raw_usage)
        cost_source: CostSource | None = "gateway" if cost is not None else None
        if cost is None:
            cost = estimate_cost_usd(
                requested_model or response_model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cached_tokens=cached_tokens,
                cache_write_tokens=cache_write_tokens,
            )
            if cost is None and requested_model and response_model:
                cost = estimate_cost_usd(
                    response_model,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    cached_tokens=cached_tokens,
                    cache_write_tokens=cache_write_tokens,
                )
            cost_source = "estimated" if cost is not None else None

        return cls(
            model=response_model,
            provider_request_id=str(body["id"]) if body.get("id") else None,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            reasoning_tokens=reasoning_tokens,
            cached_tokens=cached_tokens,
            cache_write_tokens=cache_write_tokens,
            total_tokens=total_tokens,
            cost_credits=cost,
            cost_source=cost_source,
        )
