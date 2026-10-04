"""Chat completions on Vercel AI Gateway with zero data retention (session digests).

The text-generating sibling of :mod:`neura.telemetry.jev`: same gateway, same
``AI_GATEWAY_API_KEY``, same rules. Every request sets
``providerOptions.gateway.zeroDataRetention`` — the gateway then routes only to
providers with a ZDR agreement and *fails the request* when none can serve the
model, so a non-ZDR answer cannot come back. Errors are
:class:`~neura.telemetry.jev.JevError` subclasses built from fixed text, the
HTTP status, an allowlisted error ``type`` and request-id headers only — never
from a response body, which can echo the prompt (transcript text) — so
:func:`~neura.telemetry.jev.safe_error` makes them safe to log and persist.

Transient failures (429, 5xx, transport) are retried with backoff; anything
else raises at once. Token usage is reported on every result and, when the
gateway answered but the answer is unusable (cut off at the token limit, not
text), on the error too, so a caller can charge what was spent to its budget.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx

from neura.telemetry.jev import JevError, _error_type, _request_id

CHAT_URL = "https://ai-gateway.vercel.sh/v1/chat/completions"
#: Per-request timeout and attempts. One call can therefore take up to
#: ``DEFAULT_TIMEOUT * DEFAULT_ATTEMPTS`` plus :func:`backoff` between tries
#: (a schema-rejected request adds one more fast-failing round) — the digest
#: job's wall-clock budget leaves that much under its arq timeout.
DEFAULT_TIMEOUT = 180.0
DEFAULT_ATTEMPTS = 3
#: A request the provider refused as malformed (``response_format`` it does
#: not support, typically): retried once without the schema.
SCHEMA_REJECTED_STATUSES = frozenset({400, 422})
#: Status codes worth another attempt.
TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})


class GatewayChatError(JevError):
    """A chat completion failed, or its answer is unusable.

    ``input_tokens`` / ``output_tokens`` are what the gateway billed for the
    failed answer (0 when it never answered).
    """

    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class ChatResult:
    content: str
    input_tokens: int
    output_tokens: int
    model: str | None = None
    finish_reason: str | None = None


def backoff(attempt: int) -> float:
    """Seconds to wait after failed attempt ``attempt`` (0-based)."""
    return min(8.0, 1.0 * 2**attempt)


def _usage(data: dict[str, Any]) -> tuple[int, int]:
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    try:
        return int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
    except (TypeError, ValueError):
        return 0, 0


def _content(message: Any) -> str | None:
    """A message's text: a string, or the text parts of a content array."""
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            p.get("text") for p in content if isinstance(p, dict) and isinstance(p.get("text"), str)
        ]
        return "".join(parts) if parts else None
    return None


class GatewayChatClient:
    """Async chat-completions client. Share one instance; it bounds its own concurrency."""

    def __init__(
        self,
        api_key: str,
        *,
        model: str,
        concurrency: int = 4,
        timeout: float = DEFAULT_TIMEOUT,
        max_attempts: int = DEFAULT_ATTEMPTS,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("AI_GATEWAY_API_KEY is required for gateway chat")
        if not model:
            raise ValueError("a model is required for gateway chat")
        self._key = api_key
        self.model = model
        self._sem = asyncio.Semaphore(concurrency)
        self._attempts = max_attempts
        self._client = client or httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def complete_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
        max_output_tokens: int,
        temperature: float = 0.2,
    ) -> ChatResult:
        """One completion asked to answer JSON matching ``schema``.

        ``strict`` is off: not every gateway provider enforces a schema, so
        the caller validates the answer itself. A provider that rejects
        ``response_format`` outright (a 400 / 422, which is not billed) is
        asked once more without it — the prompt carries the same instruction.
        """
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_output_tokens,
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema, "strict": False},
            },
            "providerOptions": {"gateway": {"zeroDataRetention": True}},
        }
        async with self._sem:
            try:
                return await self._post(body)
            except GatewayChatError as exc:
                if exc.transient or exc.status not in SCHEMA_REJECTED_STATUSES:
                    raise
            plain = {k: v for k, v in body.items() if k != "response_format"}
            return await self._post(plain)

    async def _post(self, body: dict[str, Any]) -> ChatResult:
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        last: JevError | None = None
        for attempt in range(self._attempts):
            try:
                resp = await self._client.post(CHAT_URL, json=body, headers=headers)
            except httpx.HTTPError as exc:
                # Class name only: library messages can carry the URL / body.
                last = GatewayChatError(f"chat transport {type(exc).__name__}", transient=True)
            else:
                if resp.status_code in TRANSIENT_STATUSES:
                    last = self._error(resp, transient=True)
                elif resp.status_code >= 400:
                    raise self._error(resp, transient=False)
                else:
                    return self._parse(resp)
            if attempt + 1 < self._attempts:
                await asyncio.sleep(backoff(attempt))
        raise GatewayChatError(
            f"chat failed after {self._attempts} attempts: {last}",
            status=getattr(last, "status", None),
            request_id=getattr(last, "request_id", None),
            transient=True,
        )

    @staticmethod
    def _error(resp: httpx.Response, *, transient: bool) -> GatewayChatError:
        return GatewayChatError(
            "chat transient" if transient else "chat request rejected",
            status=resp.status_code,
            error_type=_error_type(resp),
            request_id=_request_id(resp),
            transient=transient,
        )

    def _parse(self, resp: httpx.Response) -> ChatResult:
        rid = _request_id(resp)
        try:
            data = resp.json()
        except ValueError:
            raise GatewayChatError(
                "chat response is not JSON", status=resp.status_code, request_id=rid
            ) from None
        if not isinstance(data, dict):
            raise GatewayChatError("chat response is not an object", request_id=rid)
        input_tokens, output_tokens = _usage(data)
        choices = data.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices else {}
        choice = choice if isinstance(choice, dict) else {}
        finish = choice.get("finish_reason")
        content = _content(choice.get("message"))

        def unusable(reason: str) -> GatewayChatError:
            err = GatewayChatError(reason, status=resp.status_code, request_id=rid)
            err.input_tokens, err.output_tokens = input_tokens, output_tokens
            return err

        if finish == "length":
            raise unusable("chat answer cut off at the token limit")
        if not content:
            raise unusable("chat answer has no text")
        model = data.get("model")
        return ChatResult(
            content=content,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model=model if isinstance(model, str) else None,
            finish_reason=finish if isinstance(finish, str) else None,
        )


def digest_client_from_settings(settings: Any) -> GatewayChatClient | None:
    """A client when digests are enabled and configured; ``None`` means skip the work."""
    if not getattr(settings, "TELEMETRY_DIGESTS_ENABLED", False):
        return None
    key = getattr(settings, "AI_GATEWAY_API_KEY", "")
    model = getattr(settings, "TELEMETRY_DIGEST_MODEL", "")
    if not key or not model:
        return None
    return GatewayChatClient(key, model=model)
