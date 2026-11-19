"""Neura's LLM model catalog: the only models Neura sends to the Vercel AI Gateway.

Interactive chat (web ``/chat`` and Slack) offers every id in :data:`CHAT_MODELS`.
The default stays :data:`SOL` (``openai/gpt-6.1-sol``). Background work — chat
titles, to-do capture, sales extraction, automation briefs — stays on
:data:`LUNA` (``openai/gpt-6-luna``).

Ids, display names, context windows, and capability flags come from the public
catalog (``GET https://ai-gateway.vercel.sh/v1/models``, read 2026-11-16).
Prices are that catalog's standard-tier list prices in USD per token, for
prompts inside the first pricing tier. They are used only when a response
carries no gateway-reported cost. Claude Fable models are intentionally absent.

Anything not in :data:`CHAT_MODELS` is unknown: the chat API rejects it on write,
and stored preferences or automation configs that still name a retired model
fall back to the default at read time. There are no ``:nitro`` suffixes and no
provider pins — the gateway routes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, get_args

type ReasoningEffort = Literal["low", "medium", "high"]

REASONING_EFFORTS: tuple[str, ...] = get_args(ReasoningEffort.__value__)
DEFAULT_REASONING_EFFORT: ReasoningEffort = "medium"
_EFFORT_RANK: dict[str, int] = {"low": 0, "medium": 1, "high": 2}

SOL = "openai/gpt-6.1-sol"
LUNA = "openai/gpt-6-luna"


@dataclass(frozen=True, slots=True)
class ModelPricing:
    """Gateway list price in USD per token (standard tier, first context tier)."""

    input: float
    output: float
    input_cache_read: float
    input_cache_write: float


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """One catalog entry.

    ``reasoning_efforts`` is the gateway's ``reasoning_options`` effort list.
    An empty tuple means the model has no effort control, so chat requests omit
    ``reasoning_effort``. ``vision`` / ``tools`` / ``reasoning`` mirror the
    catalog tags (``vision``, ``tool-use``, ``reasoning``).
    """

    id: str
    label: str
    pricing: ModelPricing
    reasoning_efforts: tuple[str, ...]
    context_window: int
    vision: bool
    tools: bool
    reasoning: bool


def _price(
    input_per_token: float,
    output_per_token: float,
    *,
    cache_read: float = 0.0,
    cache_write: float = 0.0,
) -> ModelPricing:
    return ModelPricing(
        input=input_per_token,
        output=output_per_token,
        input_cache_read=cache_read,
        input_cache_write=cache_write,
    )


CHAT_MODELS: dict[str, ModelSpec] = {
    "openai/gpt-6-astra": ModelSpec(
        id="openai/gpt-6-astra",
        label="GPT-6 Astra",
        pricing=_price(0.00001, 0.00005, cache_read=0.000001, cache_write=0.0000125),
        reasoning_efforts=("low", "medium", "high", "xhigh", "max"),
        context_window=1_050_000,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    SOL: ModelSpec(
        id=SOL,
        label="GPT-6.1 Sol",
        pricing=_price(0.000002, 0.00001, cache_read=0.0000001, cache_write=0.0000025),
        reasoning_efforts=("low", "medium", "high", "xhigh", "max"),
        context_window=1_050_000,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    "openai/gpt-6.1-terra": ModelSpec(
        id="openai/gpt-6.1-terra",
        label="GPT-6.1 Terra",
        pricing=_price(0.000001, 0.000005, cache_read=0.00000005, cache_write=0.00000125),
        reasoning_efforts=("none", "low", "medium", "high", "xhigh", "max"),
        context_window=1_050_000,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    LUNA: ModelSpec(
        id=LUNA,
        label="GPT-6 Luna",
        pricing=_price(0.0000001, 0.0000005, cache_read=0.00000001, cache_write=0.000000125),
        reasoning_efforts=("none", "low", "medium", "high", "xhigh", "max"),
        context_window=1_050_000,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    "google/gemini-4-hydrogen": ModelSpec(
        id="google/gemini-4-hydrogen",
        label="Gemini 4 Hydrogen",
        pricing=_price(0.0000015, 0.0000075, cache_read=0.000000075),
        reasoning_efforts=("low", "medium", "high", "xhigh"),
        context_window=1_000_000,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    "google/gemini-4-argon": ModelSpec(
        id="google/gemini-4-argon",
        label="Gemini 4 Argon",
        pricing=_price(0.000002, 0.00001, cache_read=0.0000001),
        reasoning_efforts=("low", "medium", "high"),
        context_window=1_000_000,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    "google/gemini-4-carbon": ModelSpec(
        id="google/gemini-4-carbon",
        label="Gemini 4 Carbon",
        pricing=_price(0.000002, 0.00001, cache_read=0.0000001),
        reasoning_efforts=("low", "medium", "high"),
        context_window=1_000_000,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    "anthropic/claude-sonnet-5.5": ModelSpec(
        id="anthropic/claude-sonnet-5.5",
        label="Claude Sonnet 5.5",
        pricing=_price(0.000002, 0.00001, cache_read=0.0000001, cache_write=0.0000025),
        reasoning_efforts=("low", "medium", "high", "xhigh", "max"),
        context_window=1_000_000,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    "anthropic/claude-opus-5.5": ModelSpec(
        id="anthropic/claude-opus-5.5",
        label="Claude Opus 5.5",
        pricing=_price(0.000004, 0.00002, cache_read=0.0000002, cache_write=0.000005),
        reasoning_efforts=("low", "medium", "high", "xhigh", "max"),
        context_window=1_000_000,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    "anthropic/claude-haiku-5.5": ModelSpec(
        id="anthropic/claude-haiku-5.5",
        label="Claude Haiku 5.5",
        pricing=_price(0.0000001, 0.0000005, cache_read=0.00000001, cache_write=0.000000125),
        reasoning_efforts=("none", "low", "medium", "high", "xhigh", "max"),
        context_window=1_000_000,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    "deepseek/deepseek-v4.1-flash": ModelSpec(
        id="deepseek/deepseek-v4.1-flash",
        label="DeepSeek V4.1 Flash",
        pricing=_price(0.0000003, 0.0000012, cache_read=0.000000006),
        reasoning_efforts=("none", "low", "high", "max"),
        context_window=1_048_576,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    "alibaba/qwen4-max": ModelSpec(
        id="alibaba/qwen4-max",
        label="Qwen 4 Max",
        pricing=_price(0.0000015, 0.0000045, cache_read=0.000000075, cache_write=0.000001875),
        reasoning_efforts=("low", "high", "xhigh"),
        context_window=1_000_000,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    "meta/llama-4-maverick": ModelSpec(
        id="meta/llama-4-maverick",
        label="Llama 4 Maverick",
        pricing=_price(0.00000024, 0.00000097),
        reasoning_efforts=(),
        context_window=128_000,
        vision=True,
        tools=True,
        reasoning=False,
    ),
    "moonshotai/kimi-k3.1-pro": ModelSpec(
        id="moonshotai/kimi-k3.1-pro",
        label="Kimi K3.1 Pro",
        pricing=_price(0.000002, 0.00001, cache_read=0.0000002),
        reasoning_efforts=("low", "high", "max"),
        context_window=1_000_000,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    "zai/glm-5.3": ModelSpec(
        id="zai/glm-5.3",
        label="GLM 5.3",
        pricing=_price(0.0000014, 0.0000044, cache_read=0.00000014),
        reasoning_efforts=("low", "high", "max"),
        context_window=1_000_000,
        vision=False,
        tools=True,
        reasoning=True,
    ),
    "mistral/mistral-large-4": ModelSpec(
        id="mistral/mistral-large-4",
        label="Mistral Large 4",
        pricing=_price(0.0000007, 0.0000021, cache_read=0.00000007),
        reasoning_efforts=("none", "high"),
        context_window=1_048_576,
        vision=True,
        tools=True,
        reasoning=True,
    ),
    "openai/gpt-oss-120b": ModelSpec(
        id="openai/gpt-oss-120b",
        label="GPT OSS 120B",
        pricing=_price(0.0000001, 0.0000005, cache_read=0.0000001),
        reasoning_efforts=("low", "medium", "high"),
        context_window=131_072,
        vision=False,
        tools=True,
        reasoning=True,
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


def picker_efforts(model: str) -> tuple[ReasoningEffort, ...]:
    """Efforts the picker may send for ``model`` (catalog ∩ low/medium/high)."""
    spec = CHAT_MODELS.get(model)
    if spec is None:
        return ("low", "medium", "high")
    return tuple(effort for effort in REASONING_EFFORTS if effort in spec.reasoning_efforts)  # type: ignore[return-value]


def gateway_reasoning_effort(model: str, effort: object) -> ReasoningEffort | None:
    """Effort to put on the gateway request, or ``None`` when the field must be omitted.

    A requested picker effort the model accepts is kept. Otherwise the nearest
    accepted picker effort is used, with the higher effort winning a tie.
    Models with no picker effort (no ``reasoning_options``) return ``None``.
    """
    accepted = picker_efforts(model)
    if not accepted:
        return None
    if isinstance(effort, str) and effort in accepted:
        return effort  # type: ignore[return-value]
    requested = (
        effort if isinstance(effort, str) and effort in _EFFORT_RANK else DEFAULT_REASONING_EFFORT
    )
    target = _EFFORT_RANK[requested]
    return min(
        accepted,
        key=lambda candidate: (abs(_EFFORT_RANK[candidate] - target), -_EFFORT_RANK[candidate]),
    )


def resolve_model(model: object, default: str = DEFAULT_CHAT_MODEL) -> str:
    """Return ``model`` when it is in the catalog, else ``default``.

    Used on every read of stored state (user prefs, automation configs, settings)
    so a retired model id degrades to the default instead of failing upstream.
    """
    return model if isinstance(model, str) and model in CHAT_MODELS else default


def resolve_reasoning_effort(model: str, effort: object) -> ReasoningEffort:
    """Return the effort to store for ``model``.

    When the model accepts a picker effort, this matches
    :func:`gateway_reasoning_effort`. When the model has no effort control, the
    requested picker effort is kept for the UI (the gateway call omits the field).
    """
    snapped = gateway_reasoning_effort(model, effort)
    if snapped is not None:
        return snapped
    if isinstance(effort, str) and effort in REASONING_EFFORTS:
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
