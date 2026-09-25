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
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger(__name__)

EVALUATE_URL = "https://ai-gateway.vercel.sh/v1/evaluate"
ZDR_PROVIDERS = frozenset({"typesafe-ai"})
MAX_STATE_CHARS = 60_000


class JevError(RuntimeError):
    """The evaluation request failed after retries, or was not served with zero data retention."""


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
                    if resp.status_code in (429, 500, 502, 503, 504):
                        raise JevError(f"jev transient {resp.status_code}")
                    if resp.status_code >= 400:
                        raise JevError(f"jev {resp.status_code}: {resp.text[:300]}")
                    data = resp.json()
                    routing = ((data.get("providerMetadata") or {}).get("gateway") or {}).get(
                        "routing"
                    ) or {}
                    provider = routing.get("finalProvider")
                    if provider not in ZDR_PROVIDERS:
                        raise JevError(f"jev served by non-ZDR provider {provider!r}")
                    usage = data.get("usage") or {}
                    tokens = int(usage.get("inputTokens") or 0)
                    self.tokens_used += tokens
                    return JevResult(data.get("answers") or {}, tokens, provider, usage)
                except (httpx.HTTPError, JevError) as exc:
                    last = exc
                    if isinstance(exc, JevError) and "transient" not in str(exc):
                        raise
                    await asyncio.sleep(min(8.0, 0.5 * 2**attempt))
        raise JevError(f"jev failed after {self._attempts} attempts: {last}")


def client_from_settings(settings: Any) -> JevClient | None:
    """Build a client when jev is enabled and configured; ``None`` means callers skip jev work."""
    if not getattr(settings, "JEV_ENABLED", False) or not getattr(
        settings, "AI_GATEWAY_API_KEY", ""
    ):
        return None
    return JevClient(
        settings.AI_GATEWAY_API_KEY, model=getattr(settings, "JEV_MODEL", "typesafe-ai/jev")
    )
