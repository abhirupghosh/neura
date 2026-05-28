"""Tests for the OpenRouter chat client."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import respx

from neura.agents import openrouter_chat
from neura.agents.openrouter_chat import (
    DoneEvent,
    ErrorEvent,
    MessageDeltaEvent,
    ToolStartEvent,
    stream_completion,
    summarize_title,
    summarize_title_with_usage,
)
from neura.config import get_settings

OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def _collect_events(**kwargs: Any) -> list[Any]:
    defaults = {
        "model": "openai/gpt-5.5",
        "messages": [{"role": "user", "content": "hello"}],
    }
    defaults.update(kwargs)
    return [event async for event in stream_completion(**defaults)]


def _sse(*payloads: dict[str, Any] | str) -> bytes:
    lines: list[str] = []
    for payload in payloads:
        data = payload if isinstance(payload, str) else json.dumps(payload)
        lines.append(f"data: {data}\n\n")
    return "".join(lines).encode()


def _chunk(
    *,
    model: str = "openai/gpt-5.5",
    delta: dict[str, Any] | None = None,
    finish_reason: str | None = None,
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": delta or {},
                "finish_reason": finish_reason,
            }
        ],
    }


def _usage_chunk(
    *,
    model: str = "openai/gpt-5.5",
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
    total_tokens: int = 15,
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-usage",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": model,
        "choices": [],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "completion_tokens_details": {"reasoning_tokens": 2},
            "prompt_tokens_details": {"cached_tokens": 3, "cache_write_tokens": 4},
            "cost": 0.0012,
        },
    }


def _stream_response(*payloads: dict[str, Any] | str) -> httpx.Response:
    return httpx.Response(
        200,
        content=_sse(*payloads, "[DONE]"),
        headers={"content-type": "text/event-stream"},
    )


def _error_response(
    status_code: int, code: str | None = None, message: str = "failed"
) -> httpx.Response:
    error: dict[str, Any] = {"message": message}
    if code:
        error["code"] = code
    return httpx.Response(status_code, json={"error": error})


@respx.mock
async def test_stream_completion_happy_path() -> None:
    respx.post(OPENROUTER_CHAT_URL).mock(
        return_value=_stream_response(
            _chunk(delta={"role": "assistant"}),
            _chunk(delta={"content": "Hello"}),
            _chunk(delta={"content": " there"}),
            _chunk(finish_reason="stop"),
        )
    )

    events = await _collect_events(model="openai/gpt-5.5")

    assert [event.type for event in events] == [
        "message.created",
        "message.delta",
        "message.delta",
        "done",
    ]
    assert [event.delta for event in events if isinstance(event, MessageDeltaEvent)] == [
        "Hello",
        " there",
    ]
    assert isinstance(events[-1], DoneEvent)
    assert events[-1].model == "openai/gpt-5.5"


@respx.mock
async def test_stream_completion_captures_final_usage_chunk() -> None:
    respx.post(OPENROUTER_CHAT_URL).mock(
        return_value=_stream_response(
            _chunk(delta={"role": "assistant"}),
            _chunk(delta={"content": "Hello"}),
            _chunk(finish_reason="stop"),
            _usage_chunk(),
        )
    )

    events = await _collect_events(model="openai/gpt-5.5")

    done = events[-1]
    assert isinstance(done, DoneEvent)
    assert done.usage is not None
    assert done.usage.prompt_tokens == 10
    assert done.usage.completion_tokens == 5
    assert done.usage.reasoning_tokens == 2
    assert done.usage.cached_tokens == 3
    assert done.usage.cache_write_tokens == 4
    assert done.usage.cost_credits == 0.0012


@respx.mock
async def test_stream_completion_with_tool_calls() -> None:
    respx.post(OPENROUTER_CHAT_URL).mock(
        return_value=_stream_response(
            _chunk(delta={"role": "assistant"}),
            _chunk(
                delta={
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "linear_search", "arguments": '{"query"'},
                        }
                    ]
                }
            ),
            _chunk(
                delta={
                    "tool_calls": [
                        {
                            "index": 0,
                            "function": {"arguments": ': "bug"}'},
                        }
                    ]
                },
                finish_reason="tool_calls",
            ),
            _chunk(delta={"content": "Found it"}),
            _chunk(finish_reason="stop"),
        )
    )

    events = await _collect_events(
        tools=[{"type": "function", "function": {"name": "linear_search"}}]
    )

    assert "tool.start" in [event.type for event in events]
    assert "tool.result" not in [event.type for event in events]
    tool_start = next(event for event in events if isinstance(event, ToolStartEvent))
    assert tool_start.call_id == "call_1"
    assert tool_start.tool_name == "linear_search"
    assert tool_start.arguments == {"query": "bug"}
    assert any(
        isinstance(event, MessageDeltaEvent) and event.delta == "Found it" for event in events
    )


@pytest.mark.parametrize(
    ("status_code", "code", "message", "error_type"),
    [
        (429, None, "rate limited", "rate_limit_exceeded"),
        (400, "context_length_exceeded", "too much context", "context_length_exceeded"),
        (400, None, "context length exceeded", "context_length_exceeded"),
        (400, "content_filter", "blocked", "content_filter"),
        (503, None, "unavailable", "model_unavailable"),
        (401, None, "bad key", "invalid_credentials"),
        (402, None, "no credits", "insufficient_credits"),
        (403, None, "forbidden", "forbidden"),
        (404, None, "missing model", "model_not_found"),
        (408, None, "timed out", "request_timeout"),
        (500, None, "server error", "internal_server_error"),
        (502, None, "bad gateway", "bad_gateway"),
        (504, None, "gateway timeout", "gateway_timeout"),
    ],
)
@respx.mock
async def test_stream_completion_error_taxonomy(
    status_code: int,
    code: str | None,
    message: str,
    error_type: str,
) -> None:
    respx.post(OPENROUTER_CHAT_URL).mock(
        return_value=_error_response(status_code, code=code, message=message)
    )

    events = await _collect_events()

    assert len(events) == 1
    assert isinstance(events[0], ErrorEvent)
    assert events[0].error_type == error_type
    assert events[0].http_status == status_code


@respx.mock
async def test_stream_completion_request_timeout_exception() -> None:
    respx.post(OPENROUTER_CHAT_URL).mock(side_effect=httpx.ReadTimeout("timed out"))

    events = await _collect_events()

    assert len(events) == 1
    assert isinstance(events[0], ErrorEvent)
    assert events[0].error_type == "request_timeout"


@respx.mock
async def test_stream_completion_tool_budget_exceeded() -> None:
    tool_calls = [
        {
            "index": index,
            "id": f"call_{index}",
            "type": "function",
            "function": {"name": "lookup", "arguments": "{}"},
        }
        for index in range(7)
    ]
    respx.post(OPENROUTER_CHAT_URL).mock(
        return_value=_stream_response(
            _chunk(delta={"role": "assistant"}),
            _chunk(delta={"tool_calls": tool_calls}, finish_reason="tool_calls"),
        )
    )

    events = await _collect_events(max_tool_calls=6)

    assert isinstance(events[-1], ErrorEvent)
    assert events[-1].error_type == "tool_budget_exceeded"
    assert events[-1].message == "Tool call budget exceeded: max 6"


@respx.mock
async def test_stream_completion_uses_settings_tool_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CHAT_MAX_TOOL_CALLS", "1")
    get_settings.cache_clear()
    respx.post(OPENROUTER_CHAT_URL).mock(
        return_value=_stream_response(
            _chunk(delta={"role": "assistant"}),
            _chunk(
                delta={
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_0",
                            "type": "function",
                            "function": {"name": "lookup", "arguments": "{}"},
                        },
                        {
                            "index": 1,
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "lookup", "arguments": "{}"},
                        },
                    ]
                },
                finish_reason="tool_calls",
            ),
        )
    )

    events = await _collect_events()

    assert isinstance(events[-1], ErrorEvent)
    assert events[-1].error_type == "tool_budget_exceeded"
    assert events[-1].message == "Tool call budget exceeded: max 1"


@respx.mock
async def test_stream_completion_omits_tools_when_none() -> None:
    route = respx.post(OPENROUTER_CHAT_URL).mock(
        return_value=_stream_response(_chunk(model="openai/gpt-5.5", finish_reason="stop"))
    )

    await _collect_events()

    body = json.loads(route.calls.last.request.content)
    assert "tools" not in body


@pytest.mark.parametrize(
    ("finish_reason", "error_type"),
    [
        ("length", "context_length_exceeded"),
        ("content_filter", "content_filter"),
    ],
)
@respx.mock
async def test_stream_completion_non_stop_finish_reasons_emit_errors(
    finish_reason: str,
    error_type: str,
) -> None:
    respx.post(OPENROUTER_CHAT_URL).mock(
        return_value=_stream_response(
            _chunk(delta={"role": "assistant"}),
            _chunk(delta={"content": "partial"}, finish_reason=finish_reason),
        )
    )

    events = await _collect_events()

    assert [event.type for event in events] == ["message.created", "message.delta", "error"]
    assert isinstance(events[-1], ErrorEvent)
    assert events[-1].error_type == error_type


async def test_stream_completion_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    class CancellingStream:
        def __aiter__(self) -> AsyncIterator[Any]:
            return self

        async def __anext__(self) -> Any:
            raise asyncio.CancelledError

    class FakeCompletions:
        async def create(self, **_: Any) -> CancellingStream:
            return CancellingStream()

    class FakeClient:
        chat = type("Chat", (), {"completions": FakeCompletions()})()

    monkeypatch.setattr(openrouter_chat, "_client", lambda: FakeClient())

    with pytest.raises(asyncio.CancelledError):
        await _collect_events()


@pytest.mark.parametrize(
    ("effort", "budget"),
    [("low", 2048), ("medium", 8192), ("high", 32768)],
)
@respx.mock
async def test_reasoning_effort_anthropic_maps_to_thinking_budget(
    effort: str,
    budget: int,
) -> None:
    route = respx.post(OPENROUTER_CHAT_URL).mock(
        return_value=_stream_response(_chunk(model="anthropic/claude-sonnet", finish_reason="stop"))
    )

    await _collect_events(model="anthropic/claude-sonnet", reasoning_effort=effort)

    body = json.loads(route.calls.last.request.content)
    assert body["thinking"]["type"] == "enabled"
    assert body["thinking"]["budget_tokens"] == budget


@respx.mock
async def test_reasoning_effort_openai_maps_to_reasoning_effort_high() -> None:
    route = respx.post(OPENROUTER_CHAT_URL).mock(
        return_value=_stream_response(_chunk(model="openai/gpt-5.5", finish_reason="stop"))
    )

    await _collect_events(model="openai/gpt-5.5", reasoning_effort="high")

    body = json.loads(route.calls.last.request.content)
    assert body["reasoning"]["effort"] == "high"


def _title_response(content: str, model: str = "openai/gpt-5.4-nano") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-title",
            "object": "chat.completion",
            "created": 1,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 7,
                "completion_tokens": 4,
                "total_tokens": 11,
            },
        },
    )


@respx.mock
async def test_summarize_title_happy_path() -> None:
    respx.post(OPENROUTER_CHAT_URL).mock(return_value=_title_response("Chat Persistence Plan"))

    title = await summarize_title("Can you help with chat persistence?")

    assert title == "Chat Persistence Plan"


@respx.mock
async def test_summarize_title_with_usage() -> None:
    respx.post(OPENROUTER_CHAT_URL).mock(return_value=_title_response("Usage Title"))

    title, usage = await summarize_title_with_usage("Can you help with accounting?")

    assert title == "Usage Title"
    assert usage is not None
    assert usage.prompt_tokens == 7
    assert usage.total_tokens == 11


@respx.mock
async def test_summarize_title_truncates_long_input() -> None:
    route = respx.post(OPENROUTER_CHAT_URL).mock(return_value=_title_response("Long Input Summary"))

    await summarize_title("x" * 5000)

    body = json.loads(route.calls.last.request.content)
    assert body["messages"][1]["content"] == "x" * 2000


@respx.mock
async def test_summarize_title_falls_back_on_error() -> None:
    respx.post(OPENROUTER_CHAT_URL).mock(return_value=_error_response(500, message="server error"))

    title = await summarize_title("a" * 80)

    assert title == "a" * 60


@respx.mock
async def test_summarize_title_uses_settings_default_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAT_TITLE_MODEL", "openai/custom-title")
    get_settings.cache_clear()
    route = respx.post(OPENROUTER_CHAT_URL).mock(
        return_value=_title_response("Configured Model", model="openai/custom-title")
    )

    await summarize_title("hello")

    body = json.loads(route.calls.last.request.content)
    assert body["model"] == "openai/custom-title"


def test_extra_body_encodes_anthropic_thinking_without_pin() -> None:
    body = openrouter_chat._extra_body("anthropic/claude-sonnet-4.6", "high")
    assert body["thinking"] == {"type": "enabled", "budget_tokens": 32768}
    assert "provider" not in body
    assert "reasoning" not in body


def test_extra_body_pins_glm_to_google_vertex_with_reasoning() -> None:
    body = openrouter_chat._extra_body("z-ai/glm-4.7:nitro", "low")
    assert body["reasoning"] == {"effort": "low"}
    assert body["provider"] == {"order": ["google-vertex"], "allow_fallbacks": True}


def test_extra_body_pins_gpt_oss_to_groq_with_reasoning() -> None:
    body = openrouter_chat._extra_body("openai/gpt-oss-120b:nitro", "medium")
    assert body["reasoning"] == {"effort": "medium"}
    assert body["provider"] == {"order": ["groq"], "allow_fallbacks": True}


def test_extra_body_leaves_unpinned_models_without_provider() -> None:
    body = openrouter_chat._extra_body("openai/gpt-5.5", "medium")
    assert body == {"reasoning": {"effort": "medium"}}


@respx.mock
async def test_stream_completion_sends_provider_pin_in_request() -> None:
    route = respx.post(OPENROUTER_CHAT_URL).mock(
        return_value=_stream_response(
            _chunk(model="z-ai/glm-4.7:nitro", delta={"content": "hi"}),
            _chunk(model="z-ai/glm-4.7:nitro", finish_reason="stop"),
        )
    )

    await _collect_events(model="z-ai/glm-4.7:nitro", reasoning_effort="low")

    body = json.loads(route.calls.last.request.content)
    assert body["provider"] == {"order": ["google-vertex"], "allow_fallbacks": True}
    assert body["reasoning"] == {"effort": "low"}
