"""Score a filled project 033 labelling sample: per-rule precision / recall + kappa.

Reads the files written by ``scripts/export_labeling_sample.py`` once raters
have filled ``a_<rule>`` / ``b_<rule>`` (prompts) and ``label_a`` /
``label_b`` (modes), optionally with adjudicated ``gold_*`` / ``gold``.
Accepts ``.csv`` or ``.jsonl``. Prints a markdown table per file with
precision and recall (95% Wilson intervals) and two-rater Cohen's kappa;
``--json`` also writes the numbers as JSON.

Rows exported with a ``weight`` column (1 / inclusion probability) are
scored as Horvitz–Thompson weighted ratios with Wilson intervals on the Kish
effective sample size, which corrects the unequal quotas (rule positives /
detections are over-sampled relative to negatives); files without weights
score unweighted. Prompt recall is computed on the ``reason = stratified`` rows only (the
per-rule quota rows over-sample rule positives); pass ``--recall-all-rows``
to use every row. Mode recall needs the sampled non-detections
(``--negatives-per-mode`` at export time).

Usage:

    uv run python scripts/score_labels.py --prompts /tmp/labels/prompts.csv \\
        --modes /tmp/labels/modes.csv --json /tmp/labels/scores.json
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from neura.telemetry.labeling import markdown_table, score_mode_sample, score_prompt_sample


def read_rows(path: Path) -> list[dict[str, Any]]:
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh))


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Score a filled project 033 labelling sample.")
    p.add_argument("--prompts", type=Path, default=None)
    p.add_argument("--modes", type=Path, default=None)
    p.add_argument("--recall-all-rows", action="store_true")
    p.add_argument("--json", type=Path, default=None, help="Also write scores here.")
    return p.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.prompts is None and args.modes is None:
        print("nothing to score: pass --prompts and/or --modes", file=sys.stderr)
        return 2
    report: dict[str, Any] = {}
    if args.prompts is not None:
        scores = score_prompt_sample(
            read_rows(args.prompts), recall_on_all_rows=args.recall_all_rows
        )
        print(markdown_table("Prompt features", scores))
        report["prompts"] = [s.as_dict() for s in scores]
    if args.modes is not None:
        scores = score_mode_sample(read_rows(args.modes))
        print(markdown_table("Session failure modes", scores))
        report["modes"] = [s.as_dict() for s in scores]
    if args.json is not None:
        args.json.write_text(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
