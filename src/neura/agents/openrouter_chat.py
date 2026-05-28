"""OpenRouter chat client for Neura chat conversations."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal
from uuid import uuid4

import openai
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from neura.config import get_settings
from neura.llm_usage import LLMUsage

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

type ReasoningEffort = Literal["low", "medium", "high"]
ERROR_TYPE = Literal[
    "bad_request",
    "context_length_exceeded",
    "content_filter",
    "invalid_credentials",
    "insufficient_credits",
    "forbidden",
    "model_not_found",
    "request_timeout",
    "rate_limit_exceeded",
    "internal_server_error",
    "bad_gateway",
    "model_unavailable",
    "gateway_timeout",
    "mcp_unavailable",
    "tool_budget_exceeded",
]


class MessageCreatedEvent(BaseModel):
    type: Literal["message.created"] = "message.created"
    message_id: str
    role: Literal["assistant"] = "assistant"


class MessageDeltaEvent(BaseModel):
    type: Literal["message.delta"] = "message.delta"
    message_id: str
    delta: str


class ToolStartEvent(BaseModel):
    type: Literal["tool.start"] = "tool.start"
    call_id: str
    tool_name: str
    arguments: dict[str, Any]


class ToolResultEvent(BaseModel):
    type: Literal["tool.result"] = "tool.result"
    call_id: str
    result: Any = None
    error: dict[str, Any] | None = None


class DoneEvent(BaseModel):
    type: Literal["done"] = "done"
    message_id: str
    model: str
    title_updated: str | None = None
    usage: LLMUsage | None = None
    finish_reason: Literal["stop", "tool_calls", "length", "content_filter", "unknown"] = "stop"


class ErrorEvent(BaseModel):
    type: Literal["error"] = "error"
    error_type: ERROR_TYPE
    message: str
    http_status: int | None = None


type ChatEvent = Annotated[
    MessageCreatedEvent
    | MessageDeltaEvent
    | ToolStartEvent
    | ToolResultEvent
    | DoneEvent
    | ErrorEvent,
    Field(discriminator="type"),
]


class _ToolCallBuffer(BaseModel):
    call_id: str
    tool_name: str = ""
    arguments: str = ""
    emitted: bool = False


def _client(api_key: str | None = None) -> AsyncOpenAI:
    key = api_key if api_key is not None else get_settings().OPENROUTER_API_KEY
    return AsyncOpenAI(api_key=key or "missing-openrouter-api-key", base_url=OPENROUTER_BASE_URL)


# OpenRouter provider pins: *prefer* a model on one specific host. These
# slugs are chosen for the cost/latency/quant profile of the pinned provider,
# so it is routed first via `order: [provider]` — but `allow_fallbacks: True`
# lets OpenRouter route elsewhere when the preferred host is unavailable or
# rate-limited upstream. (A hard `only` pin with no fallback took Slack down
# with a 429 when google-vertex's shared GLM-4.7 pool was rate-limited.) The
# model id includes its `:nitro` throughput-sort suffix; the pin narrows the
# preferred provider only. Verified live on OpenRouter (2026-05-28): GLM 4.7
# serves from google-vertex and gpt-oss-120b from groq, both with reasoning
# and tool-calling support.
PROVIDER_PINS: dict[str, str] = {
    "z-ai/glm-4.7:nitro": "google-vertex",
    "openai/gpt-oss-120b:nitro": "groq",
}


def _reasoning_body(model: str, reasoning_effort: ReasoningEffort) -> dict[str, Any]:
    if model.startswith(("anthropic/", "~anthropic/")):
        budgets: dict[ReasoningEffort, int] = {"low": 2048, "medium": 8192, "high": 32768}
        return {
            "thinking": {
                "type": "enabled",
                "budget_tokens": budgets[reasoning_effort],
            }
        }
    # gpt-oss-120b honours graded effort natively (low/medium/high map to real
    # reasoning-token budgets). GLM 4.7 accepts the same field but treats
    # reasoning as on/off rather than graded — effort still toggles thinking,
    # it just does not scale it. Both are encoded identically here.
    return {"reasoning": {"effort": reasoning_effort}}


def _extra_body(model: str, reasoning_effort: ReasoningEffort) -> dict[str, Any]:
    """Build the OpenRouter ``extra_body``: reasoning encoding plus any pin."""
    body = _reasoning_body(model, reasoning_effort)
    provider = PROVIDER_PINS.get(model)
    if provider:
        body["provider"] = {"order": [provider], "allow_fallbacks": True}
    return body


def _error_code(exc: openai.APIError) -> str:
    code = getattr(exc, "code", None)
    if isinstance(code, str):
        return code
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        raw_error = body.get("error")
        if isinstance(raw_error, dict) and isinstance(raw_error.get("code"), str):
            return raw_error["code"]
        if isinstance(body.get("code"), str):
            return body["code"]
    return ""


def _error_message(exc: BaseException) -> str:
    message = getattr(exc, "message", None)
    if isinstance(message, str) and message:
        return message
    return str(exc)


def _map_api_error(exc: openai.APIError) -> ErrorEvent:
    status = getattr(exc, "status_code", None)
    message = _error_message(exc)
    code = _error_code(exc)
    lower_message = message.lower()

    if isinstance(exc, openai.RateLimitError):
        error_type: ERROR_TYPE = "rate_limit_exceeded"
    elif isinstance(exc, openai.BadRequestError) and (
        code == "context_length_exceeded" or "context length" in lower_message
    ):
        error_type = "context_length_exceeded"
    elif isinstance(exc, openai.BadRequestError) and code == "content_filter":
        error_type = "content_filter"
    elif isinstance(exc, openai.AuthenticationError):
        error_type = "invalid_credentials"
    elif isinstance(exc, openai.PermissionDeniedError):
        error_type = "forbidden"
    elif isinstance(exc, openai.NotFoundError):
        error_type = "model_not_found"
    elif isinstance(exc, openai.APITimeoutError):
        error_type = "request_timeout"
    elif status == 402:
        error_type = "insufficient_credits"
    elif status == 408:
        error_type = "request_timeout"
    elif status == 500:
        error_type = "internal_server_error"
    elif status == 502:
        error_type = "bad_gateway"
    elif status == 503:
        error_type = "model_unavailable"
    elif status == 504:
        error_type = "gateway_timeout"
    else:
        error_type = "bad_request"

    return ErrorEvent(error_type=error_type, message=message, http_status=status)


def _tool_arguments_json(raw_arguments: str) -> dict[str, Any]:
    if not raw_arguments:
        return {}
    try:
        parsed = json.loads(raw_arguments)
    except json.JSONDecodeError:
        return {"_raw": raw_arguments}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def _extract_text(response: Any) -> str:
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ""
    message = getattr(choices[0], "message", None)
    content = getattr(message, "content", "") if message is not None else ""
    if isinstance(content, str):
        return content.strip().strip("\"'")
    return ""


async def stream_completion(
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    reasoning_effort: ReasoningEffort = "medium",
    max_tool_calls: int | None = None,
) -> AsyncIterator[ChatEvent]:
    """Stream a single OpenRouter chat completion as typed chat events."""
    message_id = str(uuid4())
    created = False
    tool_call_count = 0
    tool_calls: dict[int, _ToolCallBuffer] = {}
    last_usage: LLMUsage | None = None
    response_model = model
    final_finish_reason: Literal["stop", "tool_calls", "length", "content_filter", "unknown"] = (
        "stop"
    )
    effective_max_tool_calls = (
        max_tool_calls if max_tool_calls is not None else get_settings().chat_max_tool_calls
    )

    try:
        create_kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": True,
            "extra_body": _extra_body(model, reasoning_effort),
        }
        if tools is not None:
            create_kwargs["tools"] = tools

        stream = await _client().chat.completions.create(**create_kwargs)
        async for chunk in stream:
            if not created:
                created = True
                yield MessageCreatedEvent(message_id=message_id)

            response_model = getattr(chunk, "model", None) or response_model
            usage = LLMUsage.from_openrouter_response(chunk)
            if usage is not None:
                last_usage = usage

            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue

            delta = getattr(choices[0], "delta", None)
            content = getattr(delta, "content", None) if delta is not None else None
            if content:
                yield MessageDeltaEvent(message_id=message_id, delta=content)

            for tool_delta in getattr(delta, "tool_calls", None) or []:
                index = getattr(tool_delta, "index", 0)
                existing = tool_calls.get(index)
                call_id = getattr(tool_delta, "id", None) or (
                    existing.call_id if existing else str(uuid4())
                )
                if existing is None:
                    tool_call_count += 1
                    if tool_call_count > effective_max_tool_calls:
                        yield ErrorEvent(
                            error_type="tool_budget_exceeded",
                            message=f"Tool call budget exceeded: max {effective_max_tool_calls}",
                            http_status=None,
                        )
                        return
                    existing = _ToolCallBuffer(call_id=call_id)
                    tool_calls[index] = existing
                existing.call_id = call_id

                function = getattr(tool_delta, "function", None)
                name = getattr(function, "name", None) if function is not None else None
                arguments = getattr(function, "arguments", None) if function is not None else None
                if name:
                    existing.tool_name += name
                if arguments:
                    existing.arguments += arguments

            finish_reason = getattr(choices[0], "finish_reason", None)
            if finish_reason in {"tool_calls", "tool_use"}:
                final_finish_reason = "tool_calls"
                for call in tool_calls.values():
                    if call.emitted:
                        continue
                    yield ToolStartEvent(
                        call_id=call.call_id,
                        tool_name=call.tool_name,
                        arguments=_tool_arguments_json(call.arguments),
                    )
                    call.emitted = True
            elif finish_reason == "stop":
                final_finish_reason = "stop"
                continue
            elif finish_reason == "length":
                yield ErrorEvent(
                    error_type="context_length_exceeded",
                    message="OpenRouter response was truncated before completion",
                    http_status=None,
                )
                return
            elif finish_reason == "content_filter":
                yield ErrorEvent(
                    error_type="content_filter",
                    message="OpenRouter response was blocked by the content filter",
                    http_status=None,
                )
                return

        if not created:
            created = True
            yield MessageCreatedEvent(message_id=message_id)
        yield DoneEvent(
            message_id=message_id,
            model=response_model,
            title_updated=None,
            usage=last_usage,
            finish_reason=final_finish_reason,
        )
    except openai.APIError as exc:
        yield _map_api_error(exc)


async def summarize_title_with_usage(
    first_user_message: str,
    model: str | None = None,
) -> tuple[str, LLMUsage | None]:
    """Summarize the first user message and return provider usage when available."""
    fallback = first_user_message[:60]
    settings = get_settings()
    title_model = model or settings.chat_title_model

    try:
        response = await _client().chat.completions.create(
            model=title_model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Summarize this message into a 4-6 word conversation title. "
                        "Output only the title, no quotes, no punctuation at the end."
                    ),
                },
                {"role": "user", "content": first_user_message[:2000]},
            ],
            stream=False,
        )
    except openai.APIError:
        return fallback, None

    usage = LLMUsage.from_openrouter_response(response)
    return _extract_text(response) or fallback, usage


async def summarize_title(first_user_message: str, model: str | None = None) -> str:
    """Summarize the first user message into a short conversation title."""
    title, _usage = await summarize_title_with_usage(first_user_message, model=model)
    return title
