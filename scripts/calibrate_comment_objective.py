"""Calibrate the comment-objective question set against the private labelled sample.

Runs the current question set (:data:`neura.github.comment_objective.QUESTION_SET`, v2)
with jev on the labelled review-comment sample and reports, per question, agreement with
the existing Sonnet labels (and, for comparison, the v1 jev answers stored in the sample).
Questions new in v2 have no labels: the report gives their answer distribution only.

Privacy: the sample and the labels hold prompt text. This script never prints or logs
them; it prints aggregate numbers only and writes the report (aggregates only, no text)
into the private directory with mode 0600. Every jev call asks for zero data retention
and non-ZDR answers are rejected (:mod:`neura.telemetry.jev`). Nothing here runs Sonnet.

The sample stores the v1 state layout (prompts, PR, comment); rebuilding the v2 state
needs the production databases, so this measures the v2 *questions* on the v1 state.

Usage::

    infisical run -- uv run python scripts/calibrate_comment_objective.py
    infisical run -- uv run python scripts/calibrate_comment_objective.py --limit 10

Needs ``AI_GATEWAY_API_KEY``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from neura.github.comment_objective import (
    QUESTION_SET,
    V2_BOOLEANS,
    derive_missing,
)
from neura.telemetry.insights import map_cause
from neura.telemetry.jev import JevClient, JevResult, safe_error

DEFAULT_DIR = Path.home() / "private" / "prompt-quality-labels"
#: Questions with Sonnet labels in ``out_*/objective_*.json`` (booleans as 0/1).
LABELLED_BOOLEANS = ("issue_unspecified", "preventable_by_prompt", "agent_error_despite_spec")


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open() as fh:
        return [json.loads(line) for line in fh if line.strip()]


def load_labels(directory: Path) -> dict[str, dict[str, Any]]:
    """``{comment_id: label}`` from every ``out_*/objective_*.json`` (first rater wins)."""
    out: dict[str, dict[str, Any]] = {}
    for path in sorted(directory.glob("out_*/objective_*.json")):
        data = json.loads(path.read_text())
        for label in data.get("labels", []) if isinstance(data, dict) else []:
            if isinstance(label, dict) and label.get("id"):
                out.setdefault(str(label["id"]), label)
    return out


def _agree(pairs: Sequence[tuple[Any, Any]]) -> dict[str, Any]:
    n = len(pairs)
    hits = sum(1 for a, b in pairs if a == b)
    return {"n": n, "agree": hits, "agreement": round(hits / n, 3) if n else None}


def _bool(p: Any) -> bool | None:
    return None if p is None else float(p) >= 0.5


def _v2_view(result: JevResult) -> dict[str, Any]:
    probs = {col: result.probability(q) for q, col in V2_BOOLEANS.items()}
    preventable = result.probability("preventable_by_prompt")
    missing = derive_missing(preventable, probs)
    return {
        "booleans": {q: result.probability(q) for q in QUESTION_SET.questions},
        "missing": missing,
        "cause": map_cause(preventable, missing, None, True) if preventable is not None else None,
    }


def _v1_view(jev: Mapping[str, Any]) -> dict[str, Any]:
    preventable = jev.get("preventable_by_prompt")
    missing = jev.get("missing")
    return {
        "booleans": {q: jev.get(q) for q in LABELLED_BOOLEANS},
        "missing": missing,
        "cause": map_cause(preventable, missing, None, True) if preventable is not None else None,
    }


def report(
    samples: Sequence[Mapping[str, Any]],
    labels: Mapping[str, Mapping[str, Any]],
    v2: Mapping[str, dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate agreement (no text). ``v2`` maps comment id → :func:`_v2_view`."""
    ids = [str(s["id"]) for s in samples if str(s["id"]) in labels and str(s["id"]) in v2]
    out: dict[str, Any] = {
        "question_set": QUESTION_SET.key,
        "state_layout": "v1 (sample)",
        "n_samples": len(samples),
        "n_scored": len(ids),
        "per_question": {},
        "new_questions": {},
    }
    v1 = {str(s["id"]): _v1_view(s.get("jev") or {}) for s in samples}
    for q in LABELLED_BOOLEANS:
        pairs2 = [
            (_bool(v2[i]["booleans"].get(q)), bool(labels[i].get(q)))
            for i in ids
            if v2[i]["booleans"].get(q) is not None
        ]
        pairs1 = [
            (_bool(v1[i]["booleans"].get(q)), bool(labels[i].get(q)))
            for i in ids
            if v1[i]["booleans"].get(q) is not None
        ]
        out["per_question"][q] = {
            "v2": _agree(pairs2),
            "v1": _agree(pairs1),
            "label_rate": round(sum(bool(labels[i].get(q)) for i in ids) / len(ids), 3)
            if ids
            else None,
            "v2_rate": round(sum(1 for a, _ in pairs2 if a) / len(pairs2), 3) if pairs2 else None,
        }
    for key, label_key in (("missing (derived in v2)", "missing"), ("cause", "category")):
        field = "missing" if label_key == "missing" else "cause"
        out["per_question"][key] = {
            "v2": _agree([(v2[i][field], labels[i].get(label_key)) for i in ids]),
            "v1": _agree([(v1[i][field], labels[i].get(label_key)) for i in ids]),
        }
    for q in QUESTION_SET.questions:
        if q in LABELLED_BOOLEANS:
            continue
        ps = [float(v2[i]["booleans"][q]) for i in v2 if v2[i]["booleans"].get(q) is not None]
        out["new_questions"][q] = {
            "n": len(ps),
            "share_true": round(sum(p >= 0.5 for p in ps) / len(ps), 3) if ps else None,
            "mean_p": round(sum(ps) / len(ps), 3) if ps else None,
        }
    return out


def write_private(path: Path, obj: Any) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(obj, fh, indent=1)
    os.chmod(path, 0o600)


async def _amain(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--concurrency", type=int, default=6)
    args = p.parse_args(argv)
    key = os.environ.get("AI_GATEWAY_API_KEY", "")
    if not key:
        raise SystemExit("AI_GATEWAY_API_KEY is not set.")
    samples = load_jsonl(args.dir / "objective_sample.jsonl")[: args.limit]
    labels = load_labels(args.dir)
    jev = JevClient(
        key, model=os.environ.get("JEV_MODEL", "typesafe-ai/jev"), concurrency=args.concurrency
    )
    views: dict[str, dict[str, Any]] = {}
    failed = 0

    async def one(sample: Mapping[str, Any]) -> None:
        nonlocal failed
        try:
            views[str(sample["id"])] = _v2_view(await jev.evaluate(sample["state"], QUESTION_SET))
        except Exception as exc:  # noqa: BLE001 — counted; never echo the state
            failed += 1
            print(f"jev failed: {safe_error(exc)}", file=sys.stderr)

    try:
        await asyncio.gather(*(one(s) for s in samples))
    finally:
        await jev.aclose()
    out = report(samples, labels, views)
    out["failed"] = failed
    out["input_tokens"] = jev.tokens_used
    dest = args.dir / f"calibration_{QUESTION_SET.key}.json"
    write_private(dest, out)
    print(json.dumps(out, indent=1))
    print(f"report written to {dest}", file=sys.stderr)
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> None:
    raise SystemExit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
