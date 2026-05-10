"""Phase 0 D11 spike regression: BrainBench retrieval thresholds."""

from __future__ import annotations

import json

import pytest

from neura.cli import main
from neura.eval.brainbench import EvalThresholds, evaluate_cases, load_qrels, misses_thresholds

QRELS_FIXTURE = "tests/fixtures/qrels.jsonl"


async def test_brainbench_fixture_meets_phase_0_retrieval_thresholds() -> None:
    """Pin P@5, R@5, and leak-rate gates on the checked-in qrels fixture."""
    metrics = await evaluate_cases(load_qrels(QRELS_FIXTURE), k=5)

    assert metrics.precision_at_5 >= 0.45
    assert metrics.recall_at_5 >= 0.95
    assert metrics.leak_rate < 0.01
    assert misses_thresholds(metrics, EvalThresholds()) == []


def test_neura_eval_cli_enforces_phase_0_brainbench_thresholds(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Keep the CI gate wired through the public ``neura eval`` CLI seam."""
    with pytest.raises(SystemExit) as exc_info:
        main(["eval", "--qrels", QRELS_FIXTURE])

    output = json.loads(capsys.readouterr().out)
    assert exc_info.value.code == 0
    assert output["P@5"] >= 0.45
    assert output["R@5"] >= 0.95
    assert output["leak_rate"] < 0.01
