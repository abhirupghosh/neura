"""Tests for the ``neura eval`` CLI behavior."""

from __future__ import annotations

import json

import pytest

from neura.cli import main


def test_eval_cli_emits_metrics_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["eval", "--qrels", "tests/fixtures/qrels.jsonl"])

    assert exc_info.value.code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["P@5"] >= 0.45
    assert output["R@5"] >= 0.95
    assert output["leak_rate"] < 0.01


def test_eval_cli_fails_thresholds_unless_report_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["eval", "--qrels", "tests/fixtures/qrels.jsonl", "--min-p-at-5", "0.99"])

    assert exc_info.value.code == 1
    assert "P@5" in capsys.readouterr().err

    with pytest.raises(SystemExit) as report_exc:
        main(
            [
                "eval",
                "--qrels",
                "tests/fixtures/qrels.jsonl",
                "--min-p-at-5",
                "0.99",
                "--report-only",
            ]
        )

    assert report_exc.value.code == 0
