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
    model_and_effort_from_prefs,
    resolve_model,
    resolve_reasoning_effort,
    stored_reasoning_by_model,
)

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


def test_catalog_is_exactly_sol_and_luna() -> None:
    assert list(CHAT_MODELS) == ["openai/gpt-6.1-sol", "openai/gpt-6-luna"]
    assert SOL == "openai/gpt-6.1-sol"
    assert LUNA == "openai/gpt-6-luna"
    assert all(":" not in model for model in CHAT_MODELS)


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


@pytest.mark.parametrize("model", [SOL, LUNA])
@pytest.mark.parametrize("effort", ["low", "medium", "high"])
def test_both_models_accept_every_picker_effort(model: str, effort: str) -> None:
    assert resolve_reasoning_effort(model, effort) == effort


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
