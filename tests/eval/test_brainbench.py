"""Tests for BrainBench metric and fixture evaluation."""

from __future__ import annotations

from pathlib import Path

from neura.eval.brainbench import (
    EvalThresholds,
    evaluate_cases,
    load_qrels,
    misses_thresholds,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)

FIXTURE = Path("tests/fixtures/qrels.jsonl")


def test_metric_calculations_are_stable() -> None:
    relevant = {"a": 3, "c": 2, "e": 1}
    results = ["x", "a", "b", "c", "d"]

    assert precision_at_k(results, relevant, k=5) == 0.4
    assert recall_at_k(results, relevant, k=5) == 2 / 3
    assert reciprocal_rank(results, relevant) == 0.5
    assert round(ndcg_at_k(results, relevant, k=5), 3) == 0.608


async def test_fixture_eval_passes_brainbench_thresholds_without_network() -> None:
    cases = load_qrels(FIXTURE)

    metrics = await evaluate_cases(cases)

    assert metrics.query_count == 5
    assert metrics.precision_at_5 >= 0.45
    assert metrics.recall_at_5 >= 0.95
    assert metrics.leak_rate < 0.01
    assert misses_thresholds(metrics, EvalThresholds()) == []


async def test_unsafe_eval_mode_counts_visibility_leaks() -> None:
    cases = load_qrels(FIXTURE)

    metrics = await evaluate_cases(cases, enforce_visibility=False)

    assert metrics.leak_count > 0
    assert metrics.leak_rate > 0
    assert "leak_rate" in misses_thresholds(metrics, EvalThresholds(leak_rate=0.01))
