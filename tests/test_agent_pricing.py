"""Unit tests for the coding-agent list-price table (project 035, phase 1)."""

from __future__ import annotations

import pytest

from neura.telemetry.agent_pricing import (
    TokenCounts,
    compute_units,
    cost_by_root,
    normalize_model,
    price_for,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("claude-opus-4-8[1m]", "claude-opus-4-8"),
        ("anthropic/Claude-Sonnet-4-6", "claude-sonnet-4-6"),
        ("claude-haiku-4-5-20251001", "claude-haiku-4-5"),
        ("openai/gpt-6.1-sol", "gpt-6.1-sol"),
        ("", None),
        (None, None),
    ],
)
def test_normalize_model(raw, expected):
    assert normalize_model(raw) == expected


def test_longest_prefix_wins():
    # claude-opus-5-5 must not fall through to the pricier claude-opus-5 row.
    assert price_for("claude", "claude-opus-5-5").input == 4.0
    assert price_for("claude", "claude-opus-5").input == 5.0
    assert price_for("claude", "claude-opus-4-8").input == 5.0


def test_unknown_model_and_unpriced_providers_are_none():
    assert price_for("claude", "claude-unknown-9") is None
    assert price_for("grok", "grok-5") is None
    assert price_for("devin", "devin") is None
    assert price_for("claude", None) is None
    assert compute_units("grok", "grok-5", TokenCounts(input=10)) is None


def test_claude_compute_units_per_token_class():
    tokens = TokenCounts(input=1_000_000, output=1_000_000, cache_read=1_000_000, cache_write=0)
    # Sonnet 4.6: $3 in, $15 out, $0.30 cache read.
    assert compute_units("claude", "claude-sonnet-4-6", tokens) == pytest.approx(18.30)
    # Cache write is the 1h rate, 2x input (Claude Code's TTL).
    write = TokenCounts(cache_write=1_000_000)
    assert compute_units("claude", "claude-sonnet-4-6", write) == pytest.approx(6.0)


def test_codex_input_includes_cache_read():
    tokens = TokenCounts(input=1_000_000, cache_read=400_000)
    # Sol: $2 input, $0.10 cache read; only 600k input is uncached.
    assert compute_units("codex", "gpt-6.1-sol", tokens) == pytest.approx(1.2 + 0.04)


def _row(root, provider, model, **tok):
    return {
        "root_id": root,
        "user_id": "u1",
        "provider": provider,
        "model": model,
        "sessions": 1,
        "input_tokens": tok.get("i", 0),
        "output_tokens": tok.get("o", 0),
        "cache_read_tokens": None,
        "cache_create_tokens": None,
    }


def test_cost_by_root_folds_models_and_keeps_unpriced_tokens_apart():
    roots = cost_by_root(
        [
            _row("r1", "claude", "claude-opus-4-8", i=1_000_000),
            _row("r1", "claude", "claude-haiku-4-5", o=1_000_000),
            _row("r1", "grok", "grok-5", i=500),
            _row("r2", "claude", None, i=7),
        ]
    )
    r1 = roots["r1"]
    assert r1.sessions == 1  # family size, repeated on each per-model row
    assert r1.priced_tokens == 2_000_000
    assert r1.compute_units == pytest.approx(5.0 + 5.0)
    assert r1.unpriced_tokens == 500
    assert set(r1.by_model) == {"claude:claude-opus-4-8", "claude:claude-haiku-4-5"}
    assert roots["r2"].compute_units == 0.0
    assert roots["r2"].unpriced_tokens == 7


def test_codex_cached_input_is_counted_once_in_token_shares():
    tokens = TokenCounts(input=1_000_000, output=10, cache_read=600_000, cache_write=0)
    assert tokens.unique_total("codex") == 1_000_010
    assert tokens.unique_total("claude") == 1_600_010
    roots = cost_by_root(
        [
            {
                "root_id": "r",
                "user_id": "u",
                "provider": "codex",
                "model": "gpt-6.1-sol",
                "sessions": 1,
                "input_tokens": 1_000_000,
                "output_tokens": 10,
                "cache_read_tokens": 600_000,
                "cache_create_tokens": 0,
            }
        ]
    )
    assert roots["r"].priced_tokens == 1_000_010
