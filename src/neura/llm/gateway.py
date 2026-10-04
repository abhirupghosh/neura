"""The one Vercel AI Gateway client for Neura LLM calls.

Every Neura chat completion (web ``/chat``, Slack answers, chat titles, to-do
capture, sales field extraction) goes through :func:`gateway_client` against the
gateway's OpenAI-compatible Chat Completions API at :data:`AI_GATEWAY_BASE_URL`,
authenticated with ``settings.AI_GATEWAY_API_KEY``.

Request shaping lives here so callers never hand-build gateway extensions:

* reasoning — the standard ``reasoning_effort`` field (the gateway aliases it to
  ``reasoning.effort`` and maps it to the serving provider's native control);
* streaming usage — ``stream_options.include_usage`` so the final chunk carries
  token counts;
* zero data retention — ``providerOptions.gateway.zeroDataRetention`` when
  ``AI_GATEWAY_ZERO_DATA_RETENTION`` is on.

No provider pins and no model fallbacks: the gateway routes each model itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import openai
from openai import AsyncOpenAI

from neura.config import get_settings
from neura.llm.models import ReasoningEffort

AI_GATEWAY_BASE_URL = "https://ai-gateway.vercel.sh/v1"
PROVIDER_NAME = "vercel-ai-gateway"

# Placeholder so the SDK constructs without a key (tests, unconfigured envs). The
# gateway answers it with a 401, which maps to ``invalid_credentials``.
_MISSING_KEY = "missing-ai-gateway-api-key"


def gateway_client(api_key: str | None = None) -> AsyncOpenAI:
    """Return an ``AsyncOpenAI`` client pointed at the Vercel AI Gateway."""
    key = api_key if api_key is not None else get_settings().AI_GATEWAY_API_KEY
    return AsyncOpenAI(api_key=key or _MISSING_KEY, base_url=AI_GATEWAY_BASE_URL)


def request_options(
    *,
    reasoning_effort: ReasoningEffort | None = None,
    stream: bool = False,
    zero_data_retention: bool | None = None,
) -> dict[str, Any]:
    """Gateway-specific ``chat.completions.create`` kwargs shared by every caller.

    ``zero_data_retention`` defaults to ``settings.AI_GATEWAY_ZERO_DATA_RETENTION``.
    """
    options: dict[str, Any] = {}
    if reasoning_effort is not None:
        options["reasoning_effort"] = reasoning_effort
    if stream:
        options["stream_options"] = {"include_usage": True}
    if zero_data_retention is None:
        zero_data_retention = bool(get_settings().AI_GATEWAY_ZERO_DATA_RETENTION)
    if zero_data_retention:
        options["extra_body"] = {"providerOptions": {"gateway": {"zeroDataRetention": True}}}
    return options


@dataclass(frozen=True, slots=True)
class GatewayErrorDetail:
    """What the gateway said about a failed request."""

    status: int | None
    type: str
    code: str
    message: str


def _response_json(exc: openai.APIError) -> dict[str, Any]:
    response = getattr(exc, "response", None)
    if response is None:
        return {}
    try:
        data = response.json()
    except Exception:  # noqa: BLE001 — a non-JSON error body is just "no detail"
        return {}
    return data if isinstance(data, dict) else {}


def error_detail(exc: openai.APIError) -> GatewayErrorDetail:
    """Normalize a gateway error into status/type/code/message.

    The gateway answers with the OpenAI shape ``{"error": {"message", "type",
    "code", "param"}}`` and, for routing failures, a flat shape
    ``{"error": "<message>", "type": "no_providers_available", "statusCode": 400}``.
    The OpenAI SDK unwraps ``error`` into ``exc.body``, which drops the flat
    shape's ``type`` — so the raw response body is consulted too.
    """
    status = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)
    raw = _response_json(exc)
    nested = raw.get("error") if isinstance(raw.get("error"), dict) else None

    def pick(key: str) -> str:
        for source in (body, nested, raw):
            if isinstance(source, dict) and isinstance(source.get(key), str):
                return source[key]
        return ""

    message = pick("message")
    if not message and isinstance(raw.get("error"), str):
        message = raw["error"]
    if not message and isinstance(body, str):
        message = body
    if not message:
        sdk_message = getattr(exc, "message", None)
        message = sdk_message if isinstance(sdk_message, str) and sdk_message else str(exc)
    if status is None and isinstance(raw.get("statusCode"), int):
        status = raw["statusCode"]
    return GatewayErrorDetail(status=status, type=pick("type"), code=pick("code"), message=message)
