"""Neura's LLM model catalog: the only models Neura sends to the Vercel AI Gateway.

Two models, both OpenAI GPT-6 family, both addressed by their gateway ids:

* :data:`SOL` (``openai/gpt-6.1-sol``) — interactive reasoning. Default for web
  ``/chat`` and Slack answers.
* :data:`LUNA` (``openai/gpt-6-luna``) — efficient/background. Chat titles, to-do
  capture, sales field extraction, automation briefs.

Anything not in :data:`CHAT_MODELS` is unknown: the chat API rejects it on write,
and stored preferences or automation configs that still name a retired model
(Sonnet 4.6, GLM 4.7, DeepSeek V4 Pro, ...) fall back to the default at read
time. There are no ``:nitro`` suffixes and no provider pins — the gateway routes.

Prices are the gateway's published standard-tier list prices (USD per token,
``GET https://ai-gateway.vercel.sh/v1/models``, read 2026-10-04) for prompts up to
272k tokens. They are used only when a response carries no gateway-reported cost.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, get_args

type ReasoningEffort = Literal["low", "medium", "high"]

REASONING_EFFORTS: tuple[str, ...] = get_args(ReasoningEffort.__value__)
DEFAULT_REASONING_EFFORT: ReasoningEffort = "medium"

SOL = "openai/gpt-6.1-sol"
LUNA = "openai/gpt-6-luna"


@dataclass(frozen=True, slots=True)
class ModelPricing:
    """Gateway list price in USD per token (standard tier, prompt <= 272k tokens)."""

    input: float
    output: float
    input_cache_read: float
    input_cache_write: float


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """One catalog entry."""

    id: str
    label: str
    pricing: ModelPricing
    # Efforts the gateway accepts for this model (``reasoning_options`` in the
    # catalog); Neura only ever sends the subset in ``REASONING_EFFORTS``.
    reasoning_efforts: tuple[str, ...]


CHAT_MODELS: dict[str, ModelSpec] = {
    SOL: ModelSpec(
        id=SOL,
        label="GPT-6.1 Sol",
        pricing=ModelPricing(
            input=0.000002,
            output=0.00001,
            input_cache_read=0.0000001,
            input_cache_write=0.0000025,
        ),
        reasoning_efforts=("low", "medium", "high", "xhigh", "max"),
    ),
    LUNA: ModelSpec(
        id=LUNA,
        label="GPT-6 Luna",
        pricing=ModelPricing(
            input=0.0000001,
            output=0.0000005,
            input_cache_read=0.00000001,
            input_cache_write=0.000000125,
        ),
        reasoning_efforts=("none", "low", "medium", "high", "xhigh", "max"),
    ),
}

#: Web ``/chat`` default and Slack default (interactive reasoning).
DEFAULT_CHAT_MODEL = SOL
SLACK_DEFAULT_CHAT_MODEL = SOL
#: Background / cheap work: titles, to-do capture, sales extraction, automations.
BACKGROUND_MODEL = LUNA


def is_supported_model(model: object) -> bool:
    """True when ``model`` is a catalog id."""
    return isinstance(model, str) and model in CHAT_MODELS


def is_reasoning_effort(value: object) -> bool:
    """True when ``value`` is an effort Neura sends (``low``/``medium``/``high``)."""
    return isinstance(value, str) and value in REASONING_EFFORTS


def resolve_model(model: object, default: str = DEFAULT_CHAT_MODEL) -> str:
    """Return ``model`` when it is in the catalog, else ``default``.

    Used on every read of stored state (user prefs, automation configs, settings)
    so a retired model id degrades to the default instead of failing upstream.
    """
    return model if isinstance(model, str) and model in CHAT_MODELS else default


def resolve_reasoning_effort(model: str, effort: object) -> ReasoningEffort:
    """Return ``effort`` when ``model`` accepts it, else :data:`DEFAULT_REASONING_EFFORT`."""
    spec = CHAT_MODELS.get(model)
    if (
        isinstance(effort, str)
        and effort in REASONING_EFFORTS
        and (spec is None or effort in spec.reasoning_efforts)
    ):
        return effort  # type: ignore[return-value]
    return DEFAULT_REASONING_EFFORT


def estimate_cost_usd(
    model: str | None,
    *,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float | None:
    """Estimate a request's USD cost from token counts and the catalog list price.

    ``prompt_tokens`` includes cached and cache-write tokens (OpenAI semantics), so
    those are priced at their own rate and removed from the uncached input count.
    Reasoning tokens are already part of ``completion_tokens``. Returns ``None`` for
    a model outside the catalog.
    """
    spec = CHAT_MODELS.get(model or "")
    if spec is None:
        return None
    price = spec.pricing
    uncached = max(prompt_tokens - cached_tokens - cache_write_tokens, 0)
    return (
        uncached * price.input
        + cached_tokens * price.input_cache_read
        + cache_write_tokens * price.input_cache_write
        + completion_tokens * price.output
    )


def stored_reasoning_by_model(prefs: object) -> dict[str, ReasoningEffort]:
    """Return a user's saved per-model efforts, keeping only catalog models.

    ``prefs`` is the ``users.model_reasoning_prefs`` JSON blob. Entries for retired
    models and invalid efforts are dropped so they never reach the gateway and are
    pruned the next time the preferences are written back.
    """
    raw = prefs.get("reasoning_by_model") if isinstance(prefs, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {
        model: resolve_reasoning_effort(model, effort)
        for model, effort in raw.items()
        if is_supported_model(model) and is_reasoning_effort(effort)
    }


def model_and_effort_from_prefs(
    prefs: object,
    default_model: str = DEFAULT_CHAT_MODEL,
) -> tuple[str, ReasoningEffort]:
    """Resolve a user's saved default model and its effort, with read-time fallback.

    A saved ``default_model`` outside the catalog falls back to ``default_model``;
    a missing or invalid saved effort falls back to :data:`DEFAULT_REASONING_EFFORT`.
    """
    saved = prefs.get("default_model") if isinstance(prefs, dict) else None
    model = resolve_model(saved, default_model)
    effort = stored_reasoning_by_model(prefs).get(model, DEFAULT_REASONING_EFFORT)
    return model, effort
