"""Tests for the TokenTracker and TokenUsage (NEURA-295)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from neura.tools.token_tracker import TokenTracker, TokenUsage


class TestTokenUsage:
    def test_defaults(self) -> None:
        usage = TokenUsage()
        assert usage.prompt_tokens == 0
        assert usage.completion_tokens == 0
        assert usage.total_tokens == 0

    def test_addition(self) -> None:
        a = TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15)
        b = TokenUsage(prompt_tokens=3, completion_tokens=2, total_tokens=5)
        result = a + b
        assert result.prompt_tokens == 13
        assert result.completion_tokens == 7
        assert result.total_tokens == 20


class TestTokenTrackerInMemory:
    @pytest.fixture
    def tracker(self) -> TokenTracker:
        return TokenTracker(redis=None)

    @pytest.mark.asyncio
    async def test_record_and_get(self, tracker: TokenTracker) -> None:
        usage = TokenUsage(prompt_tokens=100, completion_tokens=50, total_tokens=150)
        await tracker.record("s1", usage)
        total = await tracker.get_session_total("s1")
        assert total.prompt_tokens == 100
        assert total.total_tokens == 150

    @pytest.mark.asyncio
    async def test_accumulation(self, tracker: TokenTracker) -> None:
        u1 = TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15)
        u2 = TokenUsage(prompt_tokens=20, completion_tokens=10, total_tokens=30)
        await tracker.record("s1", u1)
        await tracker.record("s1", u2)
        total = await tracker.get_session_total("s1")
        assert total.prompt_tokens == 30
        assert total.completion_tokens == 15
        assert total.total_tokens == 45

    @pytest.mark.asyncio
    async def test_unknown_session_returns_zeros(self, tracker: TokenTracker) -> None:
        total = await tracker.get_session_total("nonexistent")
        assert total.prompt_tokens == 0

    @pytest.mark.asyncio
    async def test_separate_sessions(self, tracker: TokenTracker) -> None:
        u1 = TokenUsage(prompt_tokens=10, completion_tokens=0, total_tokens=10)
        u2 = TokenUsage(prompt_tokens=20, completion_tokens=0, total_tokens=20)
        await tracker.record("s1", u1)
        await tracker.record("s2", u2)
        assert (await tracker.get_session_total("s1")).prompt_tokens == 10
        assert (await tracker.get_session_total("s2")).prompt_tokens == 20


class TestTokenTrackerRedis:
    @pytest.fixture
    def mock_redis(self) -> AsyncMock:
        redis = AsyncMock()
        redis.get.return_value = None
        return redis

    @pytest.fixture
    def tracker(self, mock_redis: AsyncMock) -> TokenTracker:
        return TokenTracker(redis=mock_redis)

    @pytest.mark.asyncio
    async def test_record_stores_to_redis(
        self, tracker: TokenTracker, mock_redis: AsyncMock
    ) -> None:
        usage = TokenUsage(prompt_tokens=50, completion_tokens=25, total_tokens=75)
        await tracker.record("s1", usage)
        mock_redis.set.assert_called_once()
        key_arg = mock_redis.set.call_args[0][0]
        assert key_arg == "token:usage:s1"

    @pytest.mark.asyncio
    async def test_record_accumulates_from_redis(
        self, tracker: TokenTracker, mock_redis: AsyncMock
    ) -> None:
        existing = json.dumps({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
        mock_redis.get.return_value = existing
        await tracker.record(
            "s1", TokenUsage(prompt_tokens=5, completion_tokens=3, total_tokens=8)
        )
        stored_data = json.loads(mock_redis.set.call_args[0][1])
        assert stored_data["prompt_tokens"] == 15
        assert stored_data["completion_tokens"] == 8
        assert stored_data["total_tokens"] == 23

    @pytest.mark.asyncio
    async def test_get_session_total_from_redis(
        self, tracker: TokenTracker, mock_redis: AsyncMock
    ) -> None:
        mock_redis.get.return_value = json.dumps(
            {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}
        )
        total = await tracker.get_session_total("s1")
        assert total.prompt_tokens == 100


class TestExtractOpenRouterUsage:
    def test_full_usage(self) -> None:
        response = {
            "usage": {
                "prompt_tokens": 200,
                "completion_tokens": 100,
                "total_tokens": 300,
            }
        }
        usage = TokenTracker.extract_openrouter_usage(response)
        assert usage.prompt_tokens == 200
        assert usage.completion_tokens == 100
        assert usage.total_tokens == 300

    def test_missing_usage(self) -> None:
        usage = TokenTracker.extract_openrouter_usage({})
        assert usage.prompt_tokens == 0
        assert usage.total_tokens == 0

    def test_partial_usage(self) -> None:
        response = {"usage": {"prompt_tokens": 50}}
        usage = TokenTracker.extract_openrouter_usage(response)
        assert usage.prompt_tokens == 50
        assert usage.completion_tokens == 0
        assert usage.total_tokens == 50
