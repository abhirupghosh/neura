"""Tests for the Vercel AI Gateway chat client (neura.agents.gateway_chat)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import respx

from neura.agents import gateway_chat
from neura.agents.gateway_chat import (
    DoneEvent,
    ErrorEvent,
    MessageDeltaEvent,
    ToolStartEvent,
    stream_completion,
    summarize_title,
    summarize_title_with_usage,
)
from neura.config import get_settings
from neura.llm.models import LUNA, SOL

GATEWAY_CHAT_URL = "https://ai-gateway.vercel.sh/v1/chat/completions"


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "vck-test")
    monkeypatch.delenv("CHAT_TITLE_MODEL", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def _collect_events(**kwargs: Any) -> list[Any]:
    defaults = {
        "model": SOL,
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
    model: str = SOL,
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
    model: str = SOL,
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
            "prompt_tokens_details": {"cached_tokens": 3},
            "cache_creation_input_tokens": 4,
            "cost": 0.0012,
            "is_byok": False,
            "market_cost": 0.0012,
            "gateway_cost": 0.0012,
        },
        "generationId": "gen_usage",
    }


def _stream_response(*payloads: dict[str, Any] | str) -> httpx.Response:
    return httpx.Response(
        200,
        content=_sse(*payloads, "[DONE]"),
        headers={"content-type": "text/event-stream"},
    )


def _error_response(
    status_code: int,
    code: str | None = None,
    message: str = "failed",
    error_type: str | None = None,
) -> httpx.Response:
    error: dict[str, Any] = {"message": message}
    if code:
        error["code"] = code
    if error_type:
        error["type"] = error_type
    return httpx.Response(status_code, json={"error": error})


@respx.mock
async def test_stream_completion_happy_path() -> None:
    respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_stream_response(
            _chunk(delta={"role": "assistant"}),
            _chunk(delta={"content": "Hello"}),
            _chunk(delta={"content": " there"}),
            _chunk(finish_reason="stop"),
        )
    )

    events = await _collect_events(model=SOL)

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
    assert events[-1].model == SOL


@respx.mock
async def test_stream_completion_captures_final_usage_chunk() -> None:
    respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_stream_response(
            _chunk(delta={"role": "assistant"}),
            _chunk(delta={"content": "Hello"}),
            _chunk(finish_reason="stop"),
            _usage_chunk(),
        )
    )

    events = await _collect_events(model=SOL)

    done = events[-1]
    assert isinstance(done, DoneEvent)
    assert done.usage is not None
    assert done.usage.prompt_tokens == 10
    assert done.usage.completion_tokens == 5
    assert done.usage.reasoning_tokens == 2
    assert done.usage.cached_tokens == 3
    assert done.usage.cache_write_tokens == 4
    assert done.usage.cost_credits == 0.0012
    assert done.usage.cost_source == "gateway"
    assert done.usage.provider == "vercel-ai-gateway"


@respx.mock
async def test_stream_completion_with_tool_calls() -> None:
    respx.post(GATEWAY_CHAT_URL).mock(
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
    respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_error_response(status_code, code=code, message=message)
    )

    events = await _collect_events()

    assert len(events) == 1
    assert isinstance(events[0], ErrorEvent)
    assert events[0].error_type == error_type
    assert events[0].http_status == status_code


@respx.mock
async def test_stream_completion_request_timeout_exception() -> None:
    respx.post(GATEWAY_CHAT_URL).mock(side_effect=httpx.ReadTimeout("timed out"))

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
    respx.post(GATEWAY_CHAT_URL).mock(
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
    respx.post(GATEWAY_CHAT_URL).mock(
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
    route = respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_stream_response(_chunk(model=SOL, finish_reason="stop"))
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
    respx.post(GATEWAY_CHAT_URL).mock(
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

    monkeypatch.setattr(gateway_chat, "gateway_client", lambda: FakeClient())

    with pytest.raises(asyncio.CancelledError):
        await _collect_events()


@pytest.mark.parametrize("effort", ["low", "medium", "high"])
@respx.mock
async def test_reasoning_effort_is_sent_as_standard_field(effort: str) -> None:
    route = respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_stream_response(_chunk(model=SOL, finish_reason="stop"))
    )

    await _collect_events(model=SOL, reasoning_effort=effort)

    body = json.loads(route.calls.last.request.content)
    assert body["reasoning_effort"] == effort
    assert "reasoning" not in body
    assert "thinking" not in body


@respx.mock
async def test_stream_sends_the_selected_gateway_model_id() -> None:
    model = "anthropic/claude-sonnet-5.5"
    route = respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_stream_response(_chunk(model=model, finish_reason="stop"))
    )

    events = await _collect_events(model=model, reasoning_effort="high")

    request = route.calls.last.request
    body = json.loads(request.content)
    assert str(request.url) == GATEWAY_CHAT_URL
    assert body["model"] == model
    assert body["stream"] is True
    assert body["reasoning_effort"] == "high"
    assert body["stream_options"] == {"include_usage": True}
    assert body["providerOptions"] == {"gateway": {"zeroDataRetention": True}}
    assert isinstance(events[-1], DoneEvent)
    assert events[-1].model == model


@respx.mock
async def test_stream_omits_reasoning_effort_when_the_model_has_none() -> None:
    model = "meta/llama-4-maverick"
    route = respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_stream_response(_chunk(model=model, finish_reason="stop"))
    )

    await _collect_events(model=model, reasoning_effort="medium")

    body = json.loads(route.calls.last.request.content)
    assert body["model"] == model
    assert body["stream"] is True
    assert "reasoning_effort" not in body


@respx.mock
async def test_stream_snaps_medium_effort_for_models_that_reject_it() -> None:
    model = "deepseek/deepseek-v4.1-flash"
    route = respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_stream_response(_chunk(model=model, finish_reason="stop"))
    )

    await _collect_events(model=model, reasoning_effort="medium")

    body = json.loads(route.calls.last.request.content)
    assert body["model"] == model
    assert body["reasoning_effort"] == "high"


@respx.mock
async def test_unsupported_reasoning_effort_is_clamped_to_medium() -> None:
    route = respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_stream_response(_chunk(model=LUNA, finish_reason="stop"))
    )

    await _collect_events(model=LUNA, reasoning_effort="extreme")

    body = json.loads(route.calls.last.request.content)
    assert body["reasoning_effort"] == "medium"


@respx.mock
async def test_stream_request_shape_has_no_openrouter_extensions() -> None:
    route = respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_stream_response(_chunk(model=LUNA, finish_reason="stop"))
    )

    await _collect_events(model=LUNA, reasoning_effort="low")

    request = route.calls.last.request
    body = json.loads(request.content)
    assert request.headers["authorization"] == "Bearer vck-test"
    assert body["model"] == LUNA
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}
    assert "provider" not in body
    assert body["providerOptions"] == {"gateway": {"zeroDataRetention": True}}
    assert "models" not in body


@respx.mock
async def test_every_request_asks_for_zero_data_retention() -> None:
    route = respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_stream_response(_chunk(model=LUNA, finish_reason="stop"))
    )

    await _collect_events(model=LUNA)

    body = json.loads(route.calls.last.request.content)
    assert body["providerOptions"] == {"gateway": {"zeroDataRetention": True}}


@respx.mock
async def test_stream_usage_without_gateway_cost_is_estimated_from_catalog_price() -> None:
    usage_chunk = _usage_chunk(model=LUNA, prompt_tokens=1000, completion_tokens=200)
    del usage_chunk["usage"]["cost"]
    del usage_chunk["usage"]["market_cost"]
    del usage_chunk["usage"]["gateway_cost"]
    respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_stream_response(
            _chunk(model=LUNA, delta={"content": "hi"}),
            _chunk(model=LUNA, finish_reason="stop"),
            usage_chunk,
        )
    )

    events = await _collect_events(model=LUNA)

    done = events[-1]
    assert isinstance(done, DoneEvent)
    assert done.usage is not None
    assert done.usage.cost_source == "estimated"
    # Luna list price: 993 uncached input + 3 cached + 4 cache-write + 200 output tokens.
    expected = 993 * 0.0000001 + 3 * 0.00000001 + 4 * 0.000000125 + 200 * 0.0000005
    assert done.usage.cost_credits == pytest.approx(expected)


@pytest.mark.parametrize(
    ("status_code", "error_type_field", "error_type"),
    [
        (404, "model_not_found", "model_not_found"),
        (401, "authentication_error", "invalid_credentials"),
        (429, "rate_limit_exceeded", "rate_limit_exceeded"),
        (400, "invalid_request_error", "bad_request"),
        (500, "internal_server_error", "internal_server_error"),
    ],
)
@respx.mock
async def test_gateway_typed_errors_map_to_chat_error_types(
    status_code: int,
    error_type_field: str,
    error_type: str,
) -> None:
    respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_error_response(status_code, message="nope", error_type=error_type_field)
    )

    events = await _collect_events()

    assert len(events) == 1
    assert isinstance(events[0], ErrorEvent)
    assert events[0].error_type == error_type
    assert events[0].message == "nope"
    assert events[0].http_status == status_code


@respx.mock
async def test_gateway_flat_no_providers_error_maps_to_model_unavailable() -> None:
    # Routing failures (e.g. ZDR with no eligible provider) use a flat body whose
    # ``error`` is a string; the SDK drops ``type``, so the raw body is consulted.
    respx.post(GATEWAY_CHAT_URL).mock(
        return_value=httpx.Response(
            400,
            json={
                "error": "No ZDR (Zero Data Retention) providers available for model: x",
                "type": "no_providers_available",
                "statusCode": 400,
            },
        )
    )

    events = await _collect_events()

    assert len(events) == 1
    assert isinstance(events[0], ErrorEvent)
    assert events[0].error_type == "model_unavailable"
    assert events[0].message.startswith("No ZDR")
    assert events[0].http_status == 400


@respx.mock
async def test_connection_error_maps_to_bad_gateway() -> None:
    respx.post(GATEWAY_CHAT_URL).mock(side_effect=httpx.ConnectError("refused"))

    events = await _collect_events()

    assert len(events) == 1
    assert isinstance(events[0], ErrorEvent)
    assert events[0].error_type == "bad_gateway"


def _title_response(content: str, model: str = LUNA) -> httpx.Response:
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
    respx.post(GATEWAY_CHAT_URL).mock(return_value=_title_response("Chat Persistence Plan"))

    title = await summarize_title("Can you help with chat persistence?")

    assert title == "Chat Persistence Plan"


@respx.mock
async def test_summarize_title_with_usage() -> None:
    respx.post(GATEWAY_CHAT_URL).mock(return_value=_title_response("Usage Title"))

    title, usage = await summarize_title_with_usage("Can you help with accounting?")

    assert title == "Usage Title"
    assert usage is not None
    assert usage.prompt_tokens == 7
    assert usage.total_tokens == 11
    # No gateway-reported cost in this body, so it is priced from the catalog.
    assert usage.cost_source == "estimated"
    assert usage.cost_credits == pytest.approx(7 * 0.0000001 + 4 * 0.0000005)


@respx.mock
async def test_summarize_title_truncates_long_input() -> None:
    route = respx.post(GATEWAY_CHAT_URL).mock(return_value=_title_response("Long Input Summary"))

    await summarize_title("x" * 5000)

    body = json.loads(route.calls.last.request.content)
    assert body["messages"][1]["content"] == "x" * 2000


@respx.mock
async def test_summarize_title_falls_back_on_error() -> None:
    respx.post(GATEWAY_CHAT_URL).mock(return_value=_error_response(500, message="server error"))

    title = await summarize_title("a" * 80)

    assert title == "a" * 60


@respx.mock
async def test_summarize_title_defaults_to_luna_with_low_effort() -> None:
    route = respx.post(GATEWAY_CHAT_URL).mock(return_value=_title_response("Default Model"))

    await summarize_title("hello")

    body = json.loads(route.calls.last.request.content)
    assert body["model"] == LUNA
    assert body["reasoning_effort"] == "low"
    assert body["stream"] is False


@respx.mock
async def test_summarize_title_uses_settings_default_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAT_TITLE_MODEL", SOL)
    get_settings.cache_clear()
    route = respx.post(GATEWAY_CHAT_URL).mock(
        return_value=_title_response("Configured Model", model=SOL)
    )

    await summarize_title("hello")

    body = json.loads(route.calls.last.request.content)
    assert body["model"] == SOL


@respx.mock
async def test_summarize_title_retired_settings_model_falls_back_to_luna(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CHAT_TITLE_MODEL", "openai/gpt-5.4-nano")
    get_settings.cache_clear()
    route = respx.post(GATEWAY_CHAT_URL).mock(return_value=_title_response("Fallback"))

    await summarize_title("hello")

    body = json.loads(route.calls.last.request.content)
    assert body["model"] == LUNA
