"""Tests for the gateway model catalog (neura.llm.models)."""

from __future__ import annotations

import pytest

from neura.llm import models
from neura.llm.models import (
    BACKGROUND_MODEL,
    CHAT_MODELS,
    DEFAULT_CHAT_MODEL,
    LUNA,
    SLACK_DEFAULT_CHAT_MODEL,
    SOL,
    estimate_cost_usd,
    gateway_reasoning_effort,
    model_and_effort_from_prefs,
    resolve_model,
    resolve_reasoning_effort,
    stored_reasoning_by_model,
)

CATALOG_IDS = [
    "openai/gpt-6-astra",
    "openai/gpt-6.1-sol",
    "openai/gpt-6.1-terra",
    "openai/gpt-6-luna",
    "google/gemini-4-hydrogen",
    "google/gemini-4-argon",
    "google/gemini-4-carbon",
    "anthropic/claude-sonnet-5.5",
    "anthropic/claude-opus-5.5",
    "anthropic/claude-haiku-5.5",
    "deepseek/deepseek-v4.1-flash",
    "alibaba/qwen4-max",
    "meta/llama-4-maverick",
    "moonshotai/kimi-k3.1-pro",
    "zai/glm-5.3",
    "mistral/mistral-large-4",
    "openai/gpt-oss-120b",
]

RETIRED = [
    "anthropic/claude-sonnet-4.6",
    "z-ai/glm-4.7:nitro",
    "openai/gpt-oss-120b:nitro",
    "openai/gpt-5.5",
    "openai/gpt-5.4",
    "openai/gpt-5.4-mini",
    "openai/gpt-5.4-nano",
    "deepseek/deepseek-v4-pro",
    "moonshotai/kimi-k2-0905",
    "minimax/minimax-m2.5",
]


def test_catalog_matches_the_gateway_picker() -> None:
    assert list(CHAT_MODELS) == CATALOG_IDS
    assert SOL == "openai/gpt-6.1-sol"
    assert LUNA == "openai/gpt-6-luna"
    assert all(":" not in model for model in CHAT_MODELS)
    assert all("fable" not in model for model in CHAT_MODELS)
    assert all(
        not model.endswith("-fast") and not model.endswith("-batch") for model in CHAT_MODELS
    )
    for spec in CHAT_MODELS.values():
        assert spec.label
        assert spec.context_window > 0
        assert spec.id == next(model_id for model_id, entry in CHAT_MODELS.items() if entry is spec)


def test_defaults_are_sol_for_interactive_and_luna_for_background() -> None:
    assert DEFAULT_CHAT_MODEL == SOL
    assert SLACK_DEFAULT_CHAT_MODEL == SOL
    assert BACKGROUND_MODEL == LUNA


@pytest.mark.parametrize("retired", RETIRED)
def test_retired_models_are_not_supported_and_resolve_to_default(retired: str) -> None:
    assert not models.is_supported_model(retired)
    assert resolve_model(retired) == DEFAULT_CHAT_MODEL
    assert resolve_model(retired, LUNA) == LUNA


@pytest.mark.parametrize("value", [None, "", 42, {"model": SOL}])
def test_resolve_model_handles_non_string_values(value: object) -> None:
    assert resolve_model(value, LUNA) == LUNA


def test_resolve_model_keeps_catalog_ids() -> None:
    assert resolve_model(LUNA) == LUNA
    assert resolve_model(SOL, LUNA) == SOL


@pytest.mark.parametrize("model", [SOL, LUNA, "openai/gpt-6-astra", "anthropic/claude-sonnet-5.5"])
@pytest.mark.parametrize("effort", ["low", "medium", "high"])
def test_full_effort_models_accept_every_picker_effort(model: str, effort: str) -> None:
    assert resolve_reasoning_effort(model, effort) == effort
    assert gateway_reasoning_effort(model, effort) == effort


@pytest.mark.parametrize(
    "model",
    [
        "deepseek/deepseek-v4.1-flash",
        "alibaba/qwen4-max",
        "moonshotai/kimi-k3.1-pro",
        "zai/glm-5.3",
    ],
)
def test_models_without_medium_snap_medium_to_high(model: str) -> None:
    assert gateway_reasoning_effort(model, "medium") == "high"
    assert gateway_reasoning_effort(model, "low") == "low"
    assert resolve_reasoning_effort(model, "medium") == "high"


def test_mistral_only_accepts_high_and_llama_omits_effort() -> None:
    assert gateway_reasoning_effort("mistral/mistral-large-4", "low") == "high"
    assert gateway_reasoning_effort("meta/llama-4-maverick", "high") is None
    assert resolve_reasoning_effort("meta/llama-4-maverick", "low") == "low"


def test_fable_models_are_not_in_the_catalog() -> None:
    for model in (
        "anthropic/claude-fable-5",
        "anthropic/claude-fable-5.1",
        "anthropic/claude-fable-5.2",
    ):
        assert not models.is_supported_model(model)
        assert resolve_model(model) == DEFAULT_CHAT_MODEL


@pytest.mark.parametrize("effort", ["none", "minimal", "xhigh", "max", "", None, 3])
def test_efforts_outside_the_picker_fall_back_to_medium(effort: object) -> None:
    assert resolve_reasoning_effort(LUNA, effort) == "medium"


def test_stored_reasoning_by_model_prunes_retired_models_and_bad_efforts() -> None:
    prefs = {
        "reasoning_by_model": {
            "anthropic/claude-sonnet-4.6": "high",
            LUNA: "low",
            SOL: "turbo",
        }
    }

    assert stored_reasoning_by_model(prefs) == {LUNA: "low"}
    assert stored_reasoning_by_model({"reasoning_by_model": "nope"}) == {}
    assert stored_reasoning_by_model(None) == {}


def test_model_and_effort_from_prefs_uses_saved_catalog_choice() -> None:
    prefs = {"default_model": LUNA, "reasoning_by_model": {LUNA: "high"}}

    assert model_and_effort_from_prefs(prefs) == (LUNA, "high")


def test_model_and_effort_from_prefs_falls_back_for_retired_model() -> None:
    prefs = {
        "default_model": "openai/gpt-5.5",
        "reasoning_by_model": {"openai/gpt-5.5": "high", SOL: "low"},
    }

    # The retired default falls back to Sol, which keeps its own saved effort.
    assert model_and_effort_from_prefs(prefs) == (SOL, "low")
    assert model_and_effort_from_prefs({}, LUNA) == (LUNA, "medium")
    assert model_and_effort_from_prefs("garbage") == (SOL, "medium")


def test_estimate_cost_prices_cached_and_cache_write_tokens_separately() -> None:
    cost = estimate_cost_usd(
        SOL,
        prompt_tokens=1_000_000,
        completion_tokens=100_000,
        cached_tokens=200_000,
        cache_write_tokens=100_000,
    )

    # 700k uncached * $2/M + 200k cached * $0.10/M + 100k write * $2.50/M + 100k out * $10/M
    assert cost == pytest.approx(1.4 + 0.02 + 0.25 + 1.0)


def test_estimate_cost_is_none_for_models_outside_catalog() -> None:
    assert estimate_cost_usd("openai/gpt-5.5", prompt_tokens=10, completion_tokens=1) is None
    assert estimate_cost_usd(None, prompt_tokens=10, completion_tokens=1) is None
