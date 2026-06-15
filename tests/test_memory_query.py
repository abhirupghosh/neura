"""Tests for the Neura memory query contract."""

from __future__ import annotations

import asyncio

import pytest

from neura.intelligence.memory_query import (
    DisabledMemoryQueryProvider,
    MemoryCitation,
    MemoryQueryError,
    MemoryQueryRequest,
    MemoryQueryResult,
    MemoryQueryService,
)


def _request() -> MemoryQueryRequest:
    return MemoryQueryRequest(
        question="What should I remember?",
        scope="user",
        owner_user_id="user-1",
        actor_user_id="user-1",
        limit=5,
    )


async def test_disabled_provider_returns_unavailable_result() -> None:
    result = await DisabledMemoryQueryProvider().query(_request())

    assert result.status == "unavailable"
    assert result.answer == "Memory answers are not configured."
    assert result.scope == "user"


async def test_memory_query_service_sanitizes_provider_output() -> None:
    class Provider:
        async def query(self, request: MemoryQueryRequest) -> MemoryQueryResult:
            assert request.owner_user_id == "user-1"
            return MemoryQueryResult(
                status="ready",
                answer=(
                    "Hermes and Gbrain used TOKEN=/home/abhirup/.secret "
                    "ghp_123456789abcdefghi sk-proj-123456789abcdef xoxb-123456789"
                ),
                scope=request.scope,
                citations=(
                    MemoryCitation(
                        title="Gbrain source TOKEN",
                        source="Hermes",
                        scope="organization",
                        url="https://example.com/page",
                    ),
                    MemoryCitation(
                        title="token URL",
                        source="source",
                        scope="organization",
                        url="https://example.com/page?access_token=abc",
                    ),
                    MemoryCitation(
                        title="credential URL",
                        source="source",
                        scope="organization",
                        url="https://user:password@example.com/page",
                    ),
                    MemoryCitation(
                        title="/home/abhirup/private.md",
                        source="company-brain",
                        scope="user",
                        url="/home/abhirup/private.md",
                    ),
                ),
            )

    result = await MemoryQueryService(Provider()).query(_request())

    rendered = str(result)
    assert result.status == "ready"
    assert result.latency_ms is not None
    assert "Hermes" not in rendered
    assert "Gbrain" not in rendered
    assert "company-brain" not in rendered
    assert "TOKEN" not in rendered
    assert "ghp_123456789abcdefghi" not in rendered
    assert "sk-proj-123456789abcdef" not in rendered
    assert "xoxb-123456789" not in rendered
    assert "/home/abhirup" not in rendered
    assert result.citations[0].url == "https://example.com/page"
    assert result.citations[1].url is None
    assert result.citations[2].url is None
    assert result.citations[3].url is None


async def test_memory_query_service_wraps_timeout() -> None:
    class SlowProvider:
        async def query(self, request: MemoryQueryRequest) -> MemoryQueryResult:
            await asyncio.sleep(1)
            return MemoryQueryResult(status="ready", answer="late", scope=request.scope)

    with pytest.raises(MemoryQueryError):
        await MemoryQueryService(SlowProvider(), timeout_seconds=0.001).query(_request())
