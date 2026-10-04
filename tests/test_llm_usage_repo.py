"""Tests for durable LLM usage accounting."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import pytest

from neura.db.repositories.llm_usage_repo import LLMUsageRepository
from neura.llm_usage import LLMUsage


class RecordingUsageRepository(LLMUsageRepository):
    def __init__(self) -> None:
        self.queries: list[tuple[str, tuple[Any, ...]]] = []

    async def _execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.queries.append((query, args))
        if "ORDER BY created_at DESC, id DESC" in query:
            return [
                {
                    "id": 7,
                    "source": "chat",
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "reasoning_tokens": 2,
                    "total_tokens": 15,
                    "created_at": datetime(2026, 5, 3),
                }
            ]
        if "SUM(prompt_tokens)" in query:
            return [
                {
                    "bucket": "openai/gpt-6.1-sol",
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "reasoning_tokens": 2,
                    "cached_tokens": 3,
                    "cache_write_tokens": 1,
                    "total_tokens": 15,
                    "cost_credits": 0.002,
                }
            ]
        return []

    async def _execute_insert(self, query: str, args: tuple = ()) -> int:
        self.queries.append((query, args))
        return 42


def _gateway_body(**usage: Any) -> dict[str, Any]:
    """A non-streaming gateway response, shaped like the 2026-10-04 live smoke."""
    return {
        "id": "gen_01TEST",
        "object": "chat.completion",
        "model": "openai/gpt-6-luna",
        "choices": [],
        "usage": usage,
        "generationId": "gen_01TEST",
    }


def test_from_response_reads_gateway_usage_and_reported_cost() -> None:
    usage = LLMUsage.from_response(
        _gateway_body(
            prompt_tokens=100,
            completion_tokens=30,
            total_tokens=130,
            completion_tokens_details={"reasoning_tokens": 9},
            prompt_tokens_details={"cached_tokens": 20},
            cache_creation_input_tokens=5,
            cost=0.004,
            is_byok=False,
            market_cost=0.004,
            gateway_cost=0.004,
        ),
        requested_model="openai/gpt-6-luna",
    )

    assert usage is not None
    assert usage.provider == "vercel-ai-gateway"
    assert usage.provider_request_id == "gen_01TEST"
    assert usage.model == "openai/gpt-6-luna"
    assert usage.reasoning_tokens == 9
    assert usage.cached_tokens == 20
    assert usage.cache_write_tokens == 5
    assert usage.cost_credits == 0.004
    assert usage.cost_source == "gateway"


def test_from_response_reads_cost_from_provider_metadata_when_usage_lacks_it() -> None:
    body = _gateway_body(prompt_tokens=10, completion_tokens=2, total_tokens=12)
    body["providerMetadata"] = {"gateway": {"cost": "0.0000036"}}

    usage = LLMUsage.from_response(body)

    assert usage is not None
    assert usage.cost_credits == pytest.approx(0.0000036)
    assert usage.cost_source == "gateway"


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        # Sol: $2/M input, $10/M output, $0.10/M cache read.
        ("openai/gpt-6.1-sol", 800 * 0.000002 + 200 * 0.0000001 + 50 * 0.00001),
        # Luna: $0.10/M input, $0.50/M output, $0.01/M cache read.
        ("openai/gpt-6-luna", 800 * 0.0000001 + 200 * 0.00000001 + 50 * 0.0000005),
    ],
)
def test_from_response_estimates_cost_from_catalog_price(model: str, expected: float) -> None:
    usage = LLMUsage.from_response(
        _gateway_body(
            prompt_tokens=1000,
            completion_tokens=50,
            prompt_tokens_details={"cached_tokens": 200},
        ),
        requested_model=model,
    )

    assert usage is not None
    assert usage.cost_source == "estimated"
    assert usage.cost_credits == pytest.approx(expected)


def test_from_response_unknown_model_without_reported_cost_has_no_cost() -> None:
    body = _gateway_body(prompt_tokens=10, completion_tokens=2)
    body["model"] = "openai/not-in-catalog"

    usage = LLMUsage.from_response(body, requested_model="openai/not-in-catalog")

    assert usage is not None
    assert usage.cost_credits is None
    assert usage.cost_source is None


def test_from_response_returns_none_without_usage() -> None:
    assert LLMUsage.from_response({"id": "gen_1", "choices": []}) is None
    assert LLMUsage.from_response("not a body") is None


@pytest.mark.asyncio
async def test_record_event_inserts_usage_payload() -> None:
    repo = RecordingUsageRepository()
    usage = LLMUsage(
        model="openai/gpt-6.1-sol",
        provider_request_id="chatcmpl-1",
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
    )

    event_id = await repo.record_event(
        user_id="u1",
        project_id="p1",
        conversation_id=7,
        message_id=11,
        provider="vercel-ai-gateway",
        source="chat",
        model=None,
        usage=usage,
        metadata={"turn": 1},
    )

    assert event_id == 42
    args = repo.queries[0][1]
    assert args[:8] == (
        "u1",
        "p1",
        7,
        11,
        "vercel-ai-gateway",
        "chat",
        "openai/gpt-6.1-sol",
        "chatcmpl-1",
    )
    assert args[8:14] == (10, 5, 0, 0, 0, 15)
    assert json.loads(args[-1]) == {"turn": 1}


@pytest.mark.asyncio
async def test_summarize_for_user_uses_grouping_whitelist() -> None:
    repo = RecordingUsageRepository()
    start = datetime(2026, 5, 1)

    rows = await repo.summarize_for_user("u1", start=start, group_by="model")

    assert rows[0]["total_tokens"] == 15
    query, args = repo.queries[0]
    assert "GROUP BY model" in query
    assert args == ("u1", start, start, None, None)


@pytest.mark.asyncio
async def test_list_recent_for_user_selects_metadata_only() -> None:
    repo = RecordingUsageRepository()

    rows = await repo.list_recent_for_user("u1", limit=8)

    assert rows[0]["source"] == "chat"
    query, args = repo.queries[0]
    assert "SELECT id, source, reasoning_tokens, total_tokens, created_at" in query
    assert "provider_request_id" not in query
    assert "provider" not in query
    assert "model" not in query
    assert "metadata" not in query
    assert "cost_credits" not in query
    assert "prompt_tokens" not in query
    assert "completion_tokens" not in query
    assert "WHERE user_id = %s" in query
    assert "ORDER BY created_at DESC, id DESC" in query
    assert args == ("u1", 8)
