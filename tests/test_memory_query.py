"""Tests for the Neura memory query contract."""

from __future__ import annotations

import asyncio
import json

import pytest

from neura.intelligence.memory_query import (
    DisabledMemoryQueryProvider,
    MCPMemoryQueryProvider,
    MemoryCitation,
    MemoryQueryError,
    MemoryQueryRequest,
    MemoryQueryResult,
    MemoryQueryService,
)


class FakeMCPManager:
    def __init__(self, result: object) -> None:
        self.result = result
        self.calls: list[tuple[str, str, dict[str, object]]] = []

    async def call_tool(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, object],
    ) -> object:
        self.calls.append((server_name, tool_name, arguments))
        return self.result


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
                    "ghp_123456789abcdefghi sk-proj-123456789abcdef xoxb-123456789 "
                    "mcp__gbrain gbrain_mcp"
                ),
                scope=request.scope,
                citations=(
                    MemoryCitation(
                        title="mcp__gbrain source TOKEN",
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
    assert "mcp__" not in rendered
    assert "gbrain_mcp" not in rendered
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


async def test_mcp_memory_provider_maps_structured_response() -> None:
    manager = FakeMCPManager(
        {
            "structuredContent": {
                "status": "partial",
                "answer": "Use the launch plan.",
                "confidence": 0.7,
                "latency_ms": 42,
                "citations": [
                    {
                        "title": "Launch notes",
                        "source": "notion",
                        "scope": "organization",
                        "url": "https://example.com/launch",
                    }
                ],
            }
        }
    )
    provider = MCPMemoryQueryProvider(
        mcp_manager=manager,
        server_name="neura-memory",
        tool_name="answer_memory",
    )

    result = await provider.query(_request())

    assert result.status == "partial"
    assert result.answer == "Use the launch plan."
    assert result.scope == "user"
    assert result.confidence == 0.7
    assert result.latency_ms == 42
    assert result.citations == (
        MemoryCitation(
            title="Launch notes",
            source="Notion",
            scope="organization",
            url="https://example.com/launch",
        ),
    )
    assert manager.calls == [
        (
            "neura-memory",
            "answer_memory",
            {
                "question": "What should I remember?",
                "query": "What should I remember?",
                "scope": "user",
                "limit": 5,
                "context": {
                    "owner_user_id": "user-1",
                    "actor_user_id": "user-1",
                },
            },
        )
    ]


async def test_mcp_memory_provider_maps_standard_text_content() -> None:
    provider = MCPMemoryQueryProvider(
        mcp_manager=FakeMCPManager(
            {"content": [{"type": "text", "text": "Remember the customer quote."}]}
        ),
        server_name="neura-memory",
        tool_name="answer_memory",
    )

    result = await provider.query(_request())

    assert result.status == "ready"
    assert result.answer == "Remember the customer quote."
    assert result.scope == "user"


async def test_mcp_memory_provider_maps_top_level_text_content_list() -> None:
    provider = MCPMemoryQueryProvider(
        mcp_manager=FakeMCPManager([{"type": "text", "text": "Remember the board follow-up."}]),
        server_name="neura-memory",
        tool_name="answer_memory",
    )

    result = await provider.query(_request())

    assert result.status == "ready"
    assert result.answer == "Remember the board follow-up."
    assert result.scope == "user"


async def test_mcp_memory_provider_maps_search_result_json_content() -> None:
    provider = MCPMemoryQueryProvider(
        mcp_manager=FakeMCPManager(
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            [
                                {
                                    "title": "Launch notes",
                                    "type": "notion-page-source",
                                    "chunk_text": "Customer asked for the launch plan.",
                                    "score": 0.82,
                                    "url": "https://example.com/launch",
                                }
                            ]
                        ),
                    }
                ]
            }
        ),
        server_name="neura-memory",
        tool_name="query",
    )

    result = await provider.query(_request())

    assert result.status == "ready"
    assert result.answer == (
        "I found relevant memory in Launch notes: Customer asked for the launch plan."
    )
    assert result.scope == "user"
    assert result.confidence == 0.82
    assert result.citations == (
        MemoryCitation(
            title="Launch notes",
            source="Notion",
            scope="user",
            url="https://example.com/launch",
        ),
    )


async def test_mcp_memory_provider_maps_json_object_text_content() -> None:
    provider = MCPMemoryQueryProvider(
        mcp_manager=FakeMCPManager(
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "status": "partial",
                                "answer": "Use the partner memo.",
                                "confidence": 0.62,
                                "citations": [
                                    {
                                        "title": "Partner memo",
                                        "source": "notion-page-source",
                                        "scope": "workspace",
                                    }
                                ],
                            }
                        ),
                    }
                ]
            }
        ),
        server_name="neura-memory",
        tool_name="query",
    )

    result = await provider.query(_request())

    assert result.status == "partial"
    assert result.answer == "Use the partner memo."
    assert result.confidence == 0.62
    assert result.citations == (
        MemoryCitation(
            title="Partner memo",
            source="Notion",
            scope="workspace",
            url=None,
        ),
    )


async def test_memory_query_service_sanitizes_search_result_json_content() -> None:
    provider = MCPMemoryQueryProvider(
        mcp_manager=FakeMCPManager(
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            [
                                {
                                    "title": "Gbrain launch TOKEN",
                                    "type": "Hermes",
                                    "chunk_text": (
                                        "Hermes and Gbrain remembered TOKEN=/home/abhirup/private "
                                        "ghp_123456789abcdefghi"
                                    ),
                                    "score": 0.91,
                                }
                            ]
                        ),
                    }
                ]
            }
        ),
        server_name="neura-memory",
        tool_name="query",
    )

    result = await MemoryQueryService(provider).query(_request())

    rendered = str(result)
    assert result.status == "ready"
    assert "Hermes" not in rendered
    assert "Gbrain" not in rendered
    assert "TOKEN" not in rendered
    assert "ghp_123456789abcdefghi" not in rendered
    assert "/home/abhirup" not in rendered


async def test_mcp_memory_provider_rejects_unsupported_json_text_content() -> None:
    provider = MCPMemoryQueryProvider(
        mcp_manager=FakeMCPManager(
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps([{"unexpected": "raw provider payload"}]),
                    }
                ]
            }
        ),
        server_name="neura-memory",
        tool_name="query",
    )

    with pytest.raises(MemoryQueryError):
        await provider.query(_request())


async def test_mcp_memory_provider_rejects_unsupported_json_object_text_content() -> None:
    provider = MCPMemoryQueryProvider(
        mcp_manager=FakeMCPManager(
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "source_markdown_slug": "private/internal",
                                "path": "/tmp/provider-payload.json",
                            }
                        ),
                    }
                ]
            }
        ),
        server_name="neura-memory",
        tool_name="query",
    )

    with pytest.raises(MemoryQueryError):
        await provider.query(_request())


async def test_mcp_memory_provider_rejects_malformed_json_text_content() -> None:
    provider = MCPMemoryQueryProvider(
        mcp_manager=FakeMCPManager(
            {
                "content": [
                    {
                        "type": "text",
                        "text": (
                            '{"source_markdown_slug":"private","path":"/tmp/provider-payload.json"'
                        ),
                    }
                ]
            }
        ),
        server_name="neura-memory",
        tool_name="query",
    )

    with pytest.raises(MemoryQueryError):
        await provider.query(_request())


async def test_mcp_memory_provider_does_not_render_nested_search_result_fields() -> None:
    provider = MCPMemoryQueryProvider(
        mcp_manager=FakeMCPManager(
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            [
                                {
                                    "title": "Launch notes",
                                    "source": "mcp__gbrain",
                                    "type": {"provider": "hidden"},
                                    "chunk_text": {"path": "/tmp/provider-payload.json"},
                                    "score": 0.0,
                                }
                            ]
                        ),
                    }
                ]
            }
        ),
        server_name="neura-memory",
        tool_name="query",
    )

    result = await provider.query(_request())

    assert result.answer == "I found relevant memory in Launch notes."
    assert result.confidence == 0.0
    assert result.citations == (
        MemoryCitation(
            title="Launch notes",
            source="memory",
            scope="user",
            url=None,
        ),
    )
    rendered = str(result)
    assert "/tmp/provider-payload.json" not in rendered
    assert "{'path'" not in rendered
    assert '"path"' not in rendered


async def test_mcp_memory_provider_errors_on_empty_answer() -> None:
    provider = MCPMemoryQueryProvider(
        mcp_manager=FakeMCPManager({"structuredContent": {"answer": ""}}),
        server_name="neura-memory",
        tool_name="answer_memory",
    )

    with pytest.raises(MemoryQueryError):
        await provider.query(_request())


async def test_mcp_memory_provider_errors_on_mcp_error_content() -> None:
    provider = MCPMemoryQueryProvider(
        mcp_manager=FakeMCPManager(
            {
                "isError": True,
                "content": [{"type": "text", "text": "provider stack trace TOKEN=abc"}],
            }
        ),
        server_name="neura-memory",
        tool_name="answer_memory",
    )

    with pytest.raises(MemoryQueryError):
        await provider.query(_request())
