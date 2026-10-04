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

**Retries and billing.** A request that never reached the gateway (connect
error, connect / pool timeout) and a 429 are retried with backoff and are
never billed. A 5xx is retried too, but the provider may already have
processed (and billed) the prompt, and its response carries no usage; a
transport failure *after* the request was sent (read / write timeout, a
dropped connection, an attempt past its wall-clock cap) is not retried at
all, for the same reason — the caller's own backoff tries the request again
later. Each such attempt is counted in ``maybe_billed_attempts`` on the
result or the error, so a caller can charge its estimate for it. Token usage
is reported on every result and, when the gateway answered but the answer is
unusable (cut off at the token limit, not text), on the error too. An answer
that reports no usage (no ``usage`` block, other field names, or zero prompt
tokens — a real completion always has some) was still billed: the answering
attempt is counted in ``maybe_billed_attempts`` too, so it is never free.

**Time.** Every attempt is capped at ``timeout`` seconds of wall clock (connect
and pool waits are bounded separately and much shorter), and a call makes at
most ``max_attempts`` attempts plus, after a schema rejection, one more —
:func:`worst_call_seconds` is the resulting bound a caller budgets for.

**Whose failure.** :attr:`GatewayChatError.gateway_unavailable` marks an error
that says nothing about the request: the key, the account or the model was
refused (401 / 402 / 403 / 404, or an auth / model error type). A caller
working through a queue should stop rather than blame the item. Every other
error carries a :attr:`~GatewayChatError.cause` — ``exhausted`` (every retry
failed), ``lost`` (sent, then no answer), ``rejected`` (a 4xx for this
request) or ``unusable`` (the gateway answered, but not with a digest) — and
one such error alone cannot tell a broken request from a broken gateway: the
caller decides from how its other calls fared (see
:mod:`neura.telemetry.session_digest_derivation`).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx

from neura.telemetry.jev import JevError, response_error_type, response_request_id

CHAT_URL = "https://ai-gateway.vercel.sh/v1/chat/completions"
#: Wall-clock cap of one attempt, and of its connect / pool waits.
DEFAULT_TIMEOUT = 180.0
CONNECT_TIMEOUT = 10.0
WRITE_TIMEOUT = 30.0
DEFAULT_ATTEMPTS = 3
#: A request the provider refused as malformed (``response_format`` it does
#: not support, typically): retried without the schema, with the attempts the
#: first round left (at least one).
SCHEMA_REJECTED_STATUSES = frozenset({400, 422})
#: Status codes worth another attempt.
TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})
#: Transport failures raised before the request reached the gateway: retried, never billed.
UNSENT_ERRORS: tuple[type[httpx.HTTPError], ...] = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
)
#: Rejections of the key, the account (402: no credit) or the model rather
#: than of one request.
UNAVAILABLE_STATUSES = frozenset({401, 402, 403, 404})
#: Error types meaning the same. Each must be in
#: :data:`neura.telemetry.jev.ALLOWED_ERROR_TYPES` — anything else reaches
#: this module as ``"other"`` (a test pins the subset).
UNAVAILABLE_ERROR_TYPES = frozenset(
    {"authentication_error", "invalid_api_key", "model_not_found", "permission_denied"}
)

#: :attr:`GatewayChatError.cause` values.
CAUSE_EXHAUSTED = "exhausted"
CAUSE_LOST = "lost"
CAUSE_REJECTED = "rejected"
CAUSE_UNUSABLE = "unusable"


def backoff(attempt: int) -> float:
    """Seconds to wait after failed attempt ``attempt`` (0-based)."""
    return min(8.0, 1.0 * 2**attempt)


def worst_call_seconds(timeout: float = DEFAULT_TIMEOUT, attempts: int = DEFAULT_ATTEMPTS) -> float:
    """The longest one :meth:`GatewayChatClient.complete_json` call can take.

    ``attempts`` capped attempts with backoff between them, then — after a
    schema rejection on the last one — a single schemaless attempt.
    """
    return timeout * (attempts + 1) + sum(backoff(i) for i in range(attempts - 1))


class GatewayChatError(JevError):
    """A chat completion failed, or its answer is unusable.

    ``input_tokens`` / ``output_tokens`` are what the gateway billed for the
    failed answer (0 when it never answered). ``maybe_billed_attempts`` counts
    the attempts that may have been processed without reporting usage (a 5xx,
    a transport failure after the request was sent). ``gateway_unavailable``
    is set when the failure is the key's, the account's or the model's, not
    the request's; ``cause`` says what failed otherwise (see the module
    docstring). ``attempts`` is how many requests the failing round made.
    """

    def __init__(
        self,
        reason: str,
        *,
        status: int | None = None,
        error_type: str | None = None,
        request_id: str | None = None,
        transient: bool = False,
        cause: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
        maybe_billed_attempts: int = 0,
        gateway_unavailable: bool = False,
        attempts: int = 1,
    ) -> None:
        super().__init__(
            reason,
            status=status,
            error_type=error_type,
            request_id=request_id,
            transient=transient,
        )
        self.cause = cause
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.maybe_billed_attempts = maybe_billed_attempts
        self.gateway_unavailable = gateway_unavailable
        self.attempts = attempts


@dataclass(frozen=True)
class ChatResult:
    content: str
    input_tokens: int
    output_tokens: int
    model: str | None = None
    #: Attempts of this call that may have been billed without reporting usage:
    #: earlier 5xx answers, plus the answering attempt when it reported none.
    maybe_billed_attempts: int = 0


def _token_count(usage: dict[str, Any], *names: str) -> int:
    """The first of ``names`` in ``usage`` that holds a non-negative integer; 0 otherwise."""
    for name in names:
        value = usage.get(name)
        if isinstance(value, bool):
            continue
        try:
            n = int(value)
        except (TypeError, ValueError):
            continue
        if n >= 0:
            return n
    return 0


def _usage(data: dict[str, Any]) -> tuple[int, int, bool]:
    """``(input tokens, output tokens, reported)`` of an answer.

    OpenAI-style ``prompt_tokens`` / ``completion_tokens`` first, then the
    ``input_tokens`` / ``output_tokens`` some routes use. ``reported`` is
    ``False`` when no prompt tokens were reported: every real completion has
    some, so the answer's usage is unknown, not zero.
    """
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return 0, 0, False
    input_tokens = _token_count(usage, "prompt_tokens", "input_tokens")
    output_tokens = _token_count(usage, "completion_tokens", "output_tokens")
    return input_tokens, output_tokens, input_tokens > 0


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
        self._timeout = timeout
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(
                timeout,
                connect=min(timeout, CONNECT_TIMEOUT),
                pool=min(timeout, CONNECT_TIMEOUT),
                write=min(timeout, WRITE_TIMEOUT),
            )
        )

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
        asked again without it — the prompt carries the same instruction —
        with the attempts the first round left, never fewer than one.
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
                return await self._post(body, attempts=self._attempts)
            except GatewayChatError as exc:
                if (
                    exc.cause != CAUSE_REJECTED
                    or exc.gateway_unavailable
                    or exc.status not in SCHEMA_REJECTED_STATUSES
                ):
                    raise
                prior, left = exc.maybe_billed_attempts, max(1, self._attempts - exc.attempts)
            plain = {k: v for k, v in body.items() if k != "response_format"}
            return await self._post(plain, attempts=left, maybe_billed=prior)

    async def _post(
        self, body: dict[str, Any], *, attempts: int, maybe_billed: int = 0
    ) -> ChatResult:
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        last: JevError | None = None
        for attempt in range(attempts):
            try:
                async with asyncio.timeout(self._timeout):
                    resp = await self._client.post(CHAT_URL, json=body, headers=headers)
            except UNSENT_ERRORS as exc:
                # Class name only: library messages can carry the URL / body.
                last = GatewayChatError(f"chat transport {type(exc).__name__}", transient=True)
            except (httpx.HTTPError, TimeoutError) as exc:
                # Sent, then lost: the provider may have processed (and billed) it.
                raise GatewayChatError(
                    f"chat transport {type(exc).__name__}",
                    transient=True,
                    cause=CAUSE_LOST,
                    maybe_billed_attempts=maybe_billed + 1,
                    attempts=attempt + 1,
                ) from None
            else:
                if resp.status_code in TRANSIENT_STATUSES:
                    if resp.status_code >= 500:
                        maybe_billed += 1
                    last = self._error(resp, transient=True, attempts=attempt + 1)
                elif resp.status_code >= 400:
                    raise self._error(
                        resp,
                        transient=False,
                        attempts=attempt + 1,
                        maybe_billed_attempts=maybe_billed,
                    )
                else:
                    return self._parse(resp, maybe_billed)
            if attempt + 1 < attempts:
                await asyncio.sleep(backoff(attempt))
        raise GatewayChatError(
            f"chat failed after {attempts} attempts: {last}",
            status=getattr(last, "status", None),
            request_id=getattr(last, "request_id", None),
            transient=True,
            cause=CAUSE_EXHAUSTED,
            maybe_billed_attempts=maybe_billed,
            attempts=attempts,
        )

    @staticmethod
    def _error(
        resp: httpx.Response, *, transient: bool, attempts: int, maybe_billed_attempts: int = 0
    ) -> GatewayChatError:
        error_type = response_error_type(resp)
        return GatewayChatError(
            "chat transient" if transient else "chat request rejected",
            status=resp.status_code,
            error_type=error_type,
            request_id=response_request_id(resp),
            transient=transient,
            cause=CAUSE_EXHAUSTED if transient else CAUSE_REJECTED,
            maybe_billed_attempts=maybe_billed_attempts,
            gateway_unavailable=(
                resp.status_code in UNAVAILABLE_STATUSES or error_type in UNAVAILABLE_ERROR_TYPES
            ),
            attempts=attempts,
        )

    def _parse(self, resp: httpx.Response, maybe_billed: int = 0) -> ChatResult:
        rid = response_request_id(resp)
        try:
            data = resp.json()
        except ValueError:
            raise GatewayChatError(
                "chat response is not JSON",
                status=resp.status_code,
                request_id=rid,
                cause=CAUSE_UNUSABLE,
                maybe_billed_attempts=maybe_billed + 1,
            ) from None
        if not isinstance(data, dict):
            raise GatewayChatError(
                "chat response is not an object",
                request_id=rid,
                cause=CAUSE_UNUSABLE,
                maybe_billed_attempts=maybe_billed + 1,
            )
        input_tokens, output_tokens, reported = _usage(data)
        if not reported:
            # Answered, so billed, but at an unknown cost: the caller charges
            # its estimate for this attempt rather than nothing.
            maybe_billed += 1
        choices = data.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices else {}
        choice = choice if isinstance(choice, dict) else {}
        content = _content(choice.get("message"))

        def unusable(reason: str) -> GatewayChatError:
            return GatewayChatError(
                reason,
                status=resp.status_code,
                request_id=rid,
                cause=CAUSE_UNUSABLE,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                maybe_billed_attempts=maybe_billed,
            )

        if choice.get("finish_reason") == "length":
            raise unusable("chat answer cut off at the token limit")
        if not content:
            raise unusable("chat answer has no text")
        model = data.get("model")
        return ChatResult(
            content=content,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model=model if isinstance(model, str) else None,
            maybe_billed_attempts=maybe_billed,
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
