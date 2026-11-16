"""Streaming chat completions for Neura conversations over the Vercel AI Gateway.

Turns one gateway Chat Completions stream into Neura's typed chat events
(``message.created`` / ``message.delta`` / ``tool.start`` / ``done`` / ``error``)
and owns the short non-streaming title summary. The client, request options and
error normalization live in :mod:`neura.llm.gateway`; the model catalog in
:mod:`neura.llm.models`.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal
from uuid import uuid4

import openai
from pydantic import BaseModel, Field

from neura.config import get_settings
from neura.llm.gateway import error_detail, gateway_client, request_options
from neura.llm.models import (
    BACKGROUND_MODEL,
    ReasoningEffort,
    gateway_reasoning_effort,
    resolve_model,
)
from neura.llm_usage import LLMUsage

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


def _error_type(exc: openai.APIError, status: int | None, kind: str, code: str) -> ERROR_TYPE:
    """Map a gateway failure to Neura's chat error vocabulary.

    The gateway's ``error.type`` (``authentication_error``, ``rate_limit_exceeded``,
    ``model_not_found``, ``no_providers_available``, ...) wins over the status code
    because the gateway reuses 400 for routing failures.
    """
    marker = f"{kind} {code}".lower()
    if isinstance(exc, openai.APITimeoutError) or status == 408:
        return "request_timeout"
    if isinstance(exc, openai.RateLimitError) or "rate_limit" in marker:
        return "rate_limit_exceeded"
    if "context_length" in marker:
        return "context_length_exceeded"
    if "content_filter" in marker:
        return "content_filter"
    if "insufficient" in marker or status == 402:
        return "insufficient_credits"
    if "no_providers_available" in marker or "failed_dependency" in marker:
        return "model_unavailable"
    if isinstance(exc, openai.AuthenticationError) or "authentication" in marker:
        return "invalid_credentials"
    if isinstance(exc, openai.PermissionDeniedError) or kind == "forbidden":
        return "forbidden"
    if isinstance(exc, openai.NotFoundError) or "model_not_found" in marker:
        return "model_not_found"
    if status == 500:
        return "internal_server_error"
    if status == 502:
        return "bad_gateway"
    if status in (503, 424):
        return "model_unavailable"
    if status == 504:
        return "gateway_timeout"
    if isinstance(exc, openai.APIConnectionError) and status is None:
        return "bad_gateway"
    return "bad_request"


def _map_api_error(exc: openai.APIError) -> ErrorEvent:
    detail = error_detail(exc)
    error_type = _error_type(exc, detail.status, detail.type, detail.code)
    if error_type == "bad_request" and "context length" in detail.message.lower():
        error_type = "context_length_exceeded"
    return ErrorEvent(error_type=error_type, message=detail.message, http_status=detail.status)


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
    """Stream a single gateway chat completion as typed chat events.

    ``model`` must already be a catalog id (callers resolve stored preferences).
    It is sent to the gateway unchanged. ``reasoning_effort`` is snapped to an
    effort that model accepts, and omitted when the model has no effort control.
    """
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
            **request_options(
                reasoning_effort=gateway_reasoning_effort(model, reasoning_effort),
                stream=True,
            ),
        }
        if tools is not None:
            create_kwargs["tools"] = tools

        stream = await gateway_client().chat.completions.create(**create_kwargs)
        async for chunk in stream:
            if not created:
                created = True
                yield MessageCreatedEvent(message_id=message_id)

            response_model = getattr(chunk, "model", None) or response_model
            usage = LLMUsage.from_response(chunk, requested_model=model)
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
                    message="The model response was truncated before completion",
                    http_status=None,
                )
                return
            elif finish_reason == "content_filter":
                yield ErrorEvent(
                    error_type="content_filter",
                    message="The model response was blocked by the content filter",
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
    title_model = resolve_model(model or get_settings().chat_title_model, BACKGROUND_MODEL)

    try:
        response = await gateway_client().chat.completions.create(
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
            **request_options(reasoning_effort="low"),
        )
    except openai.APIError:
        return fallback, None

    usage = LLMUsage.from_response(response, requested_model=title_model)
    return _extract_text(response) or fallback, usage


async def summarize_title(first_user_message: str, model: str | None = None) -> str:
    """Summarize the first user message into a short conversation title."""
    title, _usage = await summarize_title_with_usage(first_user_message, model=model)
    return title
