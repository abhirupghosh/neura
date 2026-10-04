"""Client for evaluation models on Vercel AI Gateway (project 033: ``typesafe-ai/jev``).

Jev is an *evaluation* model: it takes a piece of shared ``state`` and named, typed questions, and
returns probabilities rather than free text:

* ``boolean`` → ``{"type": "boolean", "probability": 0.93}``
* ``choice`` (``criteria`` = ``{label: description}``) →
  ``{"choice": "bugfix", "probabilities": {...}}``
* ``score`` (``criteria`` = ``[criterion, ...]``) → ``{"score": 0.37, "probabilities": {...}}``,
  a distribution over how many of the criteria the state meets.

Every request asks for zero data retention, and the client refuses answers that the gateway did not
route to a ZDR provider. Question sets are versioned (:class:`QuestionSet`) so stored answers stay
traceable when wording changes.

Limits (per the gateway's model listing): 64k tokens per request, 32k for the state plus the longest
question. :data:`MAX_STATE_CHARS` keeps the state comfortably under that.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger(__name__)

EVALUATE_URL = "https://ai-gateway.vercel.sh/v1/evaluate"
ZDR_PROVIDERS = frozenset({"typesafe-ai"})
MAX_STATE_CHARS = 60_000


#: Error ``type`` / ``code`` values copied from a gateway error body into :class:`JevError`.
#: Anything else is reported as ``"other"``: the body of a validation error can echo the submitted
#: ``state`` (prompt text), so no free text from a response ever leaves this module.
ALLOWED_ERROR_TYPES = frozenset(
    {
        "authentication_error",
        "bad_request",
        "context_length_exceeded",
        "internal_server_error",
        "invalid_api_key",
        "invalid_request",
        "invalid_request_error",
        "model_not_found",
        "not_found",
        "permission_denied",
        "rate_limit_exceeded",
        "rate_limit_error",
        "service_unavailable",
        "timeout",
        "validation_error",
    }
)
REQUEST_ID_HEADERS = ("x-request-id", "x-vercel-id")
_SAFE_ID = re.compile(r"^[A-Za-z0-9:_.-]{1,128}$")


class JevError(RuntimeError):
    """The evaluation request failed after retries, or was not served with zero data retention.

    The message is built only from fixed text, the HTTP status, an allowlisted error ``type`` and
    request-id headers — never from a response body — so it is safe to log and persist.
    """

    def __init__(
        self,
        reason: str,
        *,
        status: int | None = None,
        error_type: str | None = None,
        request_id: str | None = None,
        transient: bool = False,
    ) -> None:
        self.reason = reason
        self.status = status
        self.error_type = error_type
        self.request_id = request_id
        self.transient = transient
        parts = [reason]
        if status is not None:
            parts.append(f"status={status}")
        if error_type:
            parts.append(f"type={error_type}")
        if request_id:
            parts.append(f"request_id={request_id}")
        super().__init__(" ".join(parts))

    @classmethod
    def from_response(cls, resp: httpx.Response, *, transient: bool) -> JevError:
        return cls(
            "jev transient" if transient else "jev request rejected",
            status=resp.status_code,
            error_type=response_error_type(resp),
            request_id=response_request_id(resp),
            transient=transient,
        )


def response_error_type(resp: httpx.Response) -> str | None:
    """The error body's ``type`` / ``code`` if allowlisted, ``"other"`` if not, else ``None``."""
    try:
        data = resp.json()
    except ValueError:
        return None
    err = data.get("error") if isinstance(data, dict) else None
    candidates = [err] if isinstance(err, str) else []
    if isinstance(err, dict):
        candidates = [err.get("type"), err.get("code")]
    elif isinstance(data, dict):
        candidates += [data.get("type"), data.get("code")]
    for c in candidates:
        if isinstance(c, str) and c in ALLOWED_ERROR_TYPES:
            return c
    return "other" if any(candidates) else None


def response_request_id(resp: httpx.Response) -> str | None:
    """The first well-formed request-id header of ``resp``."""
    for h in REQUEST_ID_HEADERS:
        v = resp.headers.get(h)
        if v and _SAFE_ID.match(v):
            return v
    return None


def safe_error(exc: BaseException) -> str:
    """A loggable / persistable description of ``exc`` that cannot carry prompt text.

    :class:`JevError` messages are built from safe fields only; any other exception (httpx,
    database, parsing) is reduced to its class name.
    """
    if isinstance(exc, JevError):
        return str(exc)
    return type(exc).__name__


@dataclass(frozen=True)
class QuestionSet:
    """A named, versioned group of questions asked together in one request."""

    name: str
    version: int
    questions: Mapping[str, Mapping[str, Any]]

    @property
    def key(self) -> str:
        return f"{self.name}.v{self.version}"


@dataclass
class JevResult:
    answers: dict[str, dict[str, Any]]
    input_tokens: int = 0
    provider: str | None = None
    raw_usage: dict[str, Any] = field(default_factory=dict)
    #: The gateway's request id header (``x-request-id`` / ``x-vercel-id``), when well formed.
    request_id: str | None = None
    #: ``usage.outputTokens``: the gateway reports the answer's size, but jev bills input only.
    output_tokens: int = 0
    #: What the gateway billed, in USD (``providerMetadata.gateway.cost``), when it says.
    cost_usd: float | None = None

    def probability(self, name: str) -> float | None:
        a = self.answers.get(name) or {}
        return a.get("probability")

    def choice(self, name: str) -> str | None:
        return (self.answers.get(name) or {}).get("choice")

    def score(self, name: str) -> float | None:
        return (self.answers.get(name) or {}).get("score")


def clip_state(text: str, limit: int = MAX_STATE_CHARS) -> str:
    """Keep the head and tail of oversized states; evaluation needs both the ask and the outcome."""
    if len(text) <= limit:
        return text
    half = (limit - 40) // 2
    return f"{text[:half]}\n…[{len(text) - 2 * half} chars omitted]…\n{text[-half:]}"


class JevClient:
    """Async evaluation client. Share one instance; it bounds its own concurrency."""

    def __init__(
        self,
        api_key: str,
        *,
        model: str = "typesafe-ai/jev",
        concurrency: int = 8,
        timeout: float = 30.0,
        max_attempts: int = 4,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("AI_GATEWAY_API_KEY is required for jev")
        self._key = api_key
        self._model = model
        self._sem = asyncio.Semaphore(concurrency)
        self._timeout = timeout
        self._attempts = max_attempts
        self._client = client or httpx.AsyncClient(timeout=timeout)
        self.tokens_used = 0

    async def aclose(self) -> None:
        await self._client.aclose()

    async def evaluate(self, state: str, qs: QuestionSet) -> JevResult:
        body = {
            "model": self._model,
            "state": clip_state(state),
            "questions": {k: dict(v) for k, v in qs.questions.items()},
            "providerOptions": {"gateway": {"zeroDataRetention": True}},
        }
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        last: Exception | None = None
        async with self._sem:
            for attempt in range(self._attempts):
                try:
                    resp = await self._client.post(EVALUATE_URL, json=body, headers=headers)
                except httpx.HTTPError as exc:
                    # Class name only: never propagate library messages (or chain the exception).
                    last = JevError(f"jev transport {type(exc).__name__}", transient=True)
                else:
                    if resp.status_code in (429, 500, 502, 503, 504):
                        last = JevError.from_response(resp, transient=True)
                    elif resp.status_code >= 400:
                        raise JevError.from_response(resp, transient=False)
                    else:
                        return self._parse(resp)
                if attempt + 1 < self._attempts:
                    await asyncio.sleep(min(8.0, 0.5 * 2**attempt))
        raise JevError(
            f"jev failed after {self._attempts} attempts: {last}",
            status=getattr(last, "status", None),
            request_id=getattr(last, "request_id", None),
        )

    def _parse(self, resp: httpx.Response) -> JevResult:
        rid = response_request_id(resp)
        try:
            data = resp.json()
        except ValueError:
            raise JevError(
                "jev response is not JSON", status=resp.status_code, request_id=rid
            ) from None
        if not isinstance(data, dict):
            raise JevError("jev response is not an object", status=resp.status_code, request_id=rid)
        routing = ((data.get("providerMetadata") or {}).get("gateway") or {}).get("routing") or {}
        provider = routing.get("finalProvider")
        if provider not in ZDR_PROVIDERS:
            shown = provider if isinstance(provider, str) and _SAFE_ID.match(provider) else "?"
            raise JevError(f"jev served by non-ZDR provider {shown!r}", request_id=rid)
        usage = data.get("usage") or {}
        tokens = int(usage.get("inputTokens") or 0)
        self.tokens_used += tokens
        return JevResult(
            data.get("answers") or {},
            tokens,
            provider,
            usage,
            request_id=rid,
            output_tokens=int(usage.get("outputTokens") or 0),
            cost_usd=_gateway_cost(data),
        )


def _gateway_cost(data: Mapping[str, Any]) -> float | None:
    """``providerMetadata.gateway.cost`` (a decimal string, USD) as a float, if present."""
    gateway = (data.get("providerMetadata") or {}).get("gateway") or {}
    raw = gateway.get("cost") if isinstance(gateway, Mapping) else None
    try:
        cost = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None
    return cost if cost is not None and cost >= 0 else None


def client_from_settings(settings: Any) -> JevClient | None:
    """Build a client when jev is enabled and configured; ``None`` means callers skip jev work."""
    if not getattr(settings, "JEV_ENABLED", False) or not getattr(
        settings, "AI_GATEWAY_API_KEY", ""
    ):
        return None
    return JevClient(
        settings.AI_GATEWAY_API_KEY, model=getattr(settings, "JEV_MODEL", "typesafe-ai/jev")
    )
