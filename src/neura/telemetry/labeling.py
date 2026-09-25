"""Hand-labelling sample + scoring for the project 033 rules (spec "Validation").

Pure functions used by ``scripts/export_labeling_sample.py`` and
``scripts/score_labels.py``. No number from the prompt-feature or
failure-mode rules reaches the UI before each rule has a measured precision /
recall (Wilson intervals) and a two-rater Cohen's kappa.

**Sampling.** Seeded, so a sample can be regenerated exactly.

* Prompts: first a per-feature quota of rule *positives* (so every rule has
  enough flagged rows to estimate precision), then the rest drawn
  round-robin across ``(person, tool, score band)`` strata (``reason =
  "stratified"``). Recall is computed on the stratified rows only by default:
  the quota rows over-represent rule positives and would inflate it.
* Session modes: an equal quota of detections per mode, round-robin across
  ``(person, tool)`` inside each mode, plus optional sampled *non*-detections
  (``pred = 0``) per mode so recall can be estimated.

**Labels.** Every row carries the rule output (``pred_*`` / ``pred``) and blank
columns for two raters (``a_*`` / ``b_*`` or ``label_a`` / ``label_b``) and an
optional adjudicated ``gold_*`` / ``gold``. Truth for precision / recall is
gold when present, else rater A, else rater B. Kappa is computed on rows both
raters filled. Accepted label values: ``1/0``, ``y/n``, ``yes/no``,
``true/false`` (case-insensitive); anything else is "not labelled".
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

#: Boolean prompt rules exported for labelling: name -> predicate over a
#: ``telemetry_fact_prompt_features`` row.
PROMPT_RULES: dict[str, Callable[[Mapping[str, Any]], bool]] = {
    "path_ref": lambda r: int(r["path_refs"] or 0) > 0,
    "identifier_ref": lambda r: int(r["identifier_refs"] or 0) > 0,
    "error_trace": lambda r: bool(r["has_error_trace"]),
    "acceptance_criteria": lambda r: int(r["acceptance_criteria"] or 0) > 0,
    "verification": lambda r: int(r["verification"] or 0) > 0,
    "constraint": lambda r: int(r["constraints"] or 0) > 0,
    "example": lambda r: int(r["code_fences"] or 0) + int(r["example_markers"] or 0) > 0,
    "repro_steps": lambda r: bool(r["has_repro_steps"]),
    "link_ref": lambda r: int(r["link_refs"] or 0) > 0,
    "vague": lambda r: int(r["vague_hits"] or 0) > 0,
    "multiple_asks": lambda r: int(r["asks"] or 0) >= 2,
    "question": lambda r: r["mood"] in ("question", "mixed"),
}

SCORE_BANDS: tuple[tuple[int, str], ...] = ((20, "0-19"), (40, "20-39"), (60, "40-59"))


def score_band(score: int) -> str:
    for limit, label in SCORE_BANDS:
        if score < limit:
            return label
    return "60-100"


# ---------------------------------------------------------------- sampling


def _round_robin(
    rows: Sequence[Mapping[str, Any]],
    key: Callable[[Mapping[str, Any]], Hashable],
    n: int,
    rng: random.Random,
) -> list[Mapping[str, Any]]:
    """Up to ``n`` rows, one stratum at a time (shuffled strata, shuffled rows)."""
    strata: dict[Hashable, list[Mapping[str, Any]]] = defaultdict(list)
    for r in rows:
        strata[key(r)].append(r)
    order = sorted(strata, key=repr)
    rng.shuffle(order)
    for k in order:
        rng.shuffle(strata[k])
    picked: list[Mapping[str, Any]] = []
    while len(picked) < n and any(strata[k] for k in order):
        for k in order:
            if strata[k] and len(picked) < n:
                picked.append(strata[k].pop())
    return picked


def sample_prompts(
    rows: Sequence[Mapping[str, Any]],
    *,
    n: int = 200,
    per_rule_positives: int = 8,
    seed: int = 33,
) -> list[dict[str, Any]]:
    """Seeded stratified prompt sample; each result has ``reason`` + ``pred_*``."""
    rng = random.Random(seed)
    ordered = sorted(rows, key=lambda r: (str(r["session_id"]), int(r["prompt_index"])))
    chosen: dict[tuple[str, int], str] = {}

    def key(r: Mapping[str, Any]) -> tuple[str, int]:
        return str(r["session_id"]), int(r["prompt_index"])

    for rule, pred in PROMPT_RULES.items():
        positives = [r for r in ordered if pred(r) and key(r) not in chosen]
        rng.shuffle(positives)
        for r in positives[:per_rule_positives]:
            if len(chosen) >= n:
                break
            chosen[key(r)] = f"quota:{rule}"
    rest = [r for r in ordered if key(r) not in chosen]
    for r in _round_robin(
        rest,
        lambda r: (r["user_id"], r["tool"], score_band(int(r["specificity_score"]))),
        n - len(chosen),
        rng,
    ):
        chosen[key(r)] = "stratified"
    out: list[dict[str, Any]] = []
    for r in ordered:
        reason = chosen.get(key(r))
        if reason is None:
            continue
        row = dict(r)
        row["reason"] = reason
        for rule, pred in PROMPT_RULES.items():
            row[f"pred_{rule}"] = int(pred(r))
        out.append(row)
    return out


def sample_modes(
    detections: Sequence[Mapping[str, Any]],
    negatives: Sequence[Mapping[str, Any]] = (),
    *,
    n: int = 200,
    negatives_per_mode: int = 0,
    seed: int = 33,
) -> list[dict[str, Any]]:
    """Equal quota per mode (round-robin over person/tool), plus sampled non-detections.

    ``negatives`` rows are ``{session_id, mode, user_id, tool, ...}`` for
    interactive sessions where ``mode`` did NOT fire.
    """
    rng = random.Random(seed)
    by_mode: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for d in sorted(detections, key=lambda d: (d["mode"], str(d["session_id"]))):
        by_mode[d["mode"]].append(d)
    modes = sorted(by_mode)
    out: list[dict[str, Any]] = []
    if modes:
        quota = max(1, n // len(modes))
        spare = 0
        for mode in modes:
            take = _round_robin(
                by_mode[mode], lambda r: (r["user_id"], r["tool"]), quota + spare, rng
            )
            spare = quota + spare - len(take)
            out.extend({**d, "pred": 1, "reason": "detection"} for d in take)
    if negatives_per_mode:
        neg_by_mode: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for r in sorted(negatives, key=lambda r: (r["mode"], str(r["session_id"]))):
            neg_by_mode[r["mode"]].append(r)
        for mode in sorted(neg_by_mode):
            take = _round_robin(
                neg_by_mode[mode], lambda r: (r["user_id"], r["tool"]), negatives_per_mode, rng
            )
            out.extend({**d, "pred": 0, "reason": "non_detection"} for d in take)
    return out


# ---------------------------------------------------------------- scoring


def parse_label(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int | float) and not isinstance(value, bool):
        return int(value) if value in (0, 1) else None
    s = str(value).strip().lower()
    if s in ("1", "y", "yes", "true", "t"):
        return 1
    if s in ("0", "n", "no", "false", "f"):
        return 0
    return None


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """95% Wilson score interval for ``successes / n`` (None when ``n == 0``)."""
    if n <= 0:
        return None
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def cohens_kappa(pairs: Iterable[tuple[int, int]]) -> float | None:
    """Cohen's kappa for two raters' binary labels (None when undefined)."""
    pairs = list(pairs)
    n = len(pairs)
    if n == 0:
        return None
    agree = sum(1 for a, b in pairs if a == b) / n
    pa = sum(a for a, _ in pairs) / n
    pb = sum(b for _, b in pairs) / n
    expected = pa * pb + (1 - pa) * (1 - pb)
    if expected >= 1.0:
        return 1.0 if agree == 1.0 else None
    return (agree - expected) / (1 - expected)


@dataclass
class RuleScore:
    rule: str
    labelled: int
    tp: int
    fp: int
    fn: int
    tn: int
    precision: float | None
    precision_ci: tuple[float, float] | None
    recall: float | None
    recall_ci: tuple[float, float] | None
    recall_rows: int
    kappa: float | None
    kappa_rows: int

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def score_rule(
    rule: str,
    rows: Sequence[Mapping[str, Any]],
    *,
    pred_col: str,
    a_col: str,
    b_col: str,
    gold_col: str | None = None,
    recall_filter: Callable[[Mapping[str, Any]], bool] | None = None,
) -> RuleScore:
    """Precision / recall (Wilson 95%) against truth, and A-vs-B kappa."""
    tp = fp = fn = tn = 0
    rtp = rfn = 0
    labelled = 0
    pairs: list[tuple[int, int]] = []
    for r in rows:
        pred = parse_label(r.get(pred_col))
        a = parse_label(r.get(a_col))
        b = parse_label(r.get(b_col))
        gold = parse_label(r.get(gold_col)) if gold_col else None
        if a is not None and b is not None:
            pairs.append((a, b))
        truth = gold if gold is not None else a if a is not None else b
        if pred is None or truth is None:
            continue
        labelled += 1
        if pred and truth:
            tp += 1
        elif pred and not truth:
            fp += 1
        elif not pred and truth:
            fn += 1
        else:
            tn += 1
        if truth and (recall_filter is None or recall_filter(r)):
            if pred:
                rtp += 1
            else:
                rfn += 1
    flagged = tp + fp
    positives = rtp + rfn
    return RuleScore(
        rule=rule,
        labelled=labelled,
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        precision=tp / flagged if flagged else None,
        precision_ci=wilson_interval(tp, flagged),
        recall=rtp / positives if positives else None,
        recall_ci=wilson_interval(rtp, positives),
        recall_rows=positives,
        kappa=cohens_kappa(pairs),
        kappa_rows=len(pairs),
    )


def score_prompt_sample(
    rows: Sequence[Mapping[str, Any]], *, recall_on_all_rows: bool = False
) -> list[RuleScore]:
    stratified = None if recall_on_all_rows else (lambda r: r.get("reason") == "stratified")
    return [
        score_rule(
            rule,
            rows,
            pred_col=f"pred_{rule}",
            a_col=f"a_{rule}",
            b_col=f"b_{rule}",
            gold_col=f"gold_{rule}",
            recall_filter=stratified,
        )
        for rule in PROMPT_RULES
    ]


def score_mode_sample(rows: Sequence[Mapping[str, Any]]) -> list[RuleScore]:
    by_mode: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for r in rows:
        by_mode[str(r.get("mode"))].append(r)
    return [
        score_rule(
            mode, by_mode[mode], pred_col="pred", a_col="label_a", b_col="label_b", gold_col="gold"
        )
        for mode in sorted(by_mode)
    ]


def _fmt(value: float | None, ci: tuple[float, float] | None = None) -> str:
    if value is None:
        return "-"
    text = f"{value:.2f}"
    return f"{text} [{ci[0]:.2f}, {ci[1]:.2f}]" if ci else text


def markdown_table(title: str, scores: Sequence[RuleScore]) -> str:
    lines = [
        f"### {title}",
        "",
        "| rule | labelled | TP | FP | FN | precision [95% CI] | recall [95% CI] (n) | kappa (n) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in scores:
        lines.append(
            f"| {s.rule} | {s.labelled} | {s.tp} | {s.fp} | {s.fn} "
            f"| {_fmt(s.precision, s.precision_ci)} "
            f"| {_fmt(s.recall, s.recall_ci)} ({s.recall_rows}) "
            f"| {_fmt(s.kappa)} ({s.kappa_rows}) |"
        )
    return "\n".join(lines) + "\n"
