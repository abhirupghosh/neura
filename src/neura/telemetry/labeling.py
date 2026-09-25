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

**Weights.** The quotas above sample rule positives / detections at a much
higher rate than negatives / non-detections, so raw counts over the sample
are biased (100 sampled TPs + 25 sampled misses reads as 80% recall even
when those 25 misses stand for 450 in the population). Every sampled row
therefore carries ``inclusion_prob`` (its within-stratum sampling fraction,
scaled by the pool fraction when the candidate pool was itself a sample) and
``weight = 1 / inclusion_prob``. :func:`score_rule` estimates precision and
recall as Horvitz–Thompson weighted ratios (``Σw·TP / Σw·(TP+FN)``) with a
Wilson interval on the Kish effective sample size ``(Σw)² / Σw²``. Rows
without a ``weight`` (older files) count 1, reproducing the unweighted
numbers. Probabilities are the per-pass fractions; a prompt eligible for
several quota passes is attributed to the pass that picked it (a documented
approximation — the per-pass fractions dominate the correction).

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


def _stratum_probs(
    pool: Sequence[Mapping[str, Any]],
    picked: Sequence[Mapping[str, Any]],
    key: Callable[[Mapping[str, Any]], Hashable],
    scale: float = 1.0,
) -> list[float]:
    """Inclusion probability of each ``picked`` row: picked / size of its stratum."""
    size: dict[Hashable, int] = defaultdict(int)
    taken: dict[Hashable, int] = defaultdict(int)
    for r in pool:
        size[key(r)] += 1
    for r in picked:
        taken[key(r)] += 1
    return [min(1.0, taken[key(r)] / size[key(r)] * scale) for r in picked]


def _with_weight(row: dict[str, Any], prob: float) -> dict[str, Any]:
    row["inclusion_prob"] = prob
    row["weight"] = 1.0 / prob if prob > 0 else 0.0
    return row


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
    probs: dict[tuple[str, int], float] = {}

    def key(r: Mapping[str, Any]) -> tuple[str, int]:
        return str(r["session_id"]), int(r["prompt_index"])

    for rule, pred in PROMPT_RULES.items():
        positives = [r for r in ordered if pred(r) and key(r) not in chosen]
        rng.shuffle(positives)
        taken = positives[: max(0, min(per_rule_positives, n - len(chosen)))]
        for r in taken:
            chosen[key(r)] = f"quota:{rule}"
            probs[key(r)] = len(taken) / len(positives)
    rest = [r for r in ordered if key(r) not in chosen]

    def stratum(r: Mapping[str, Any]) -> Hashable:
        return (r["user_id"], r["tool"], score_band(int(r["specificity_score"])))

    picked = _round_robin(rest, stratum, n - len(chosen), rng)
    for r, prob in zip(picked, _stratum_probs(rest, picked, stratum), strict=True):
        chosen[key(r)] = "stratified"
        probs[key(r)] = prob
    out: list[dict[str, Any]] = []
    for r in ordered:
        reason = chosen.get(key(r))
        if reason is None:
            continue
        row = dict(r)
        row["reason"] = reason
        for rule, pred in PROMPT_RULES.items():
            row[f"pred_{rule}"] = int(pred(r))
        out.append(_with_weight(row, probs[key(r)]))
    return out


def sample_modes(
    detections: Sequence[Mapping[str, Any]],
    negatives: Sequence[Mapping[str, Any]] = (),
    *,
    n: int = 200,
    negatives_per_mode: int = 0,
    seed: int = 33,
    negative_population: Mapping[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Equal quota per mode (round-robin over person/tool), plus sampled non-detections.

    ``negatives`` rows are ``{session_id, mode, user_id, tool, ...}`` for
    interactive sessions where ``mode`` did NOT fire. When ``negatives`` is
    itself a sample of the non-detections, pass the true per-mode count in
    ``negative_population`` so the exported weights scale up to it.
    """

    def stratum(r: Mapping[str, Any]) -> Hashable:
        return (r["user_id"], r["tool"])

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
            take = _round_robin(by_mode[mode], stratum, quota + spare, rng)
            spare = quota + spare - len(take)
            for d, prob in zip(take, _stratum_probs(by_mode[mode], take, stratum), strict=True):
                out.append(_with_weight({**d, "pred": 1, "reason": "detection"}, prob))
    if negatives_per_mode:
        neg_by_mode: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for r in sorted(negatives, key=lambda r: (r["mode"], str(r["session_id"]))):
            neg_by_mode[r["mode"]].append(r)
        for mode in sorted(neg_by_mode):
            pool = neg_by_mode[mode]
            take = _round_robin(pool, stratum, negatives_per_mode, rng)
            population = (negative_population or {}).get(mode, len(pool))
            scale = len(pool) / population if population > len(pool) else 1.0
            for d, prob in zip(take, _stratum_probs(pool, take, stratum, scale), strict=True):
                out.append(_with_weight({**d, "pred": 0, "reason": "non_detection"}, prob))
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


def weighted_proportion(
    hits: float, total: float, sum_sq: float, z: float = 1.96
) -> tuple[float | None, tuple[float, float] | None]:
    """Weighted ratio ``hits / total`` + Wilson interval on Kish's n_eff.

    ``total`` = Σw over the denominator rows, ``sum_sq`` = Σw² over them; the
    effective sample size is ``total² / sum_sq`` (= n for unit weights).
    """
    if total <= 0 or sum_sq <= 0:
        return None, None
    p = hits / total
    n_eff = total * total / sum_sq
    denom = 1 + z * z / n_eff
    centre = (p + z * z / (2 * n_eff)) / denom
    half = z * math.sqrt(p * (1 - p) / n_eff + z * z / (4 * n_eff * n_eff)) / denom
    return p, (max(0.0, centre - half), min(1.0, centre + half))


def parse_weight(value: Any) -> float | None:
    """A positive finite design weight, or None when absent / invalid."""
    if value is None or value == "":
        return None
    try:
        w = float(value)
    except (TypeError, ValueError):
        return None
    return w if math.isfinite(w) and w > 0 else None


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
    #: True when any scored row carried a design ``weight`` (precision / recall
    #: are then Horvitz–Thompson estimates; tp/fp/fn/tn stay raw row counts).
    weighted: bool = False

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
    weight_col: str = "weight",
) -> RuleScore:
    """Weighted precision / recall (Wilson 95% on n_eff) against truth, and A-vs-B kappa."""
    tp = fp = fn = tn = 0
    rtp = rfn = 0
    labelled = 0
    weighted = False
    # [Σw, Σw²] per cell: precision uses TP/FP, recall uses the filtered TP/FN.
    w_tp = [0.0, 0.0]
    w_fp = [0.0, 0.0]
    w_rtp = [0.0, 0.0]
    w_rfn = [0.0, 0.0]

    def add(cell: list[float], w: float) -> None:
        cell[0] += w
        cell[1] += w * w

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
        w = parse_weight(r.get(weight_col))
        weighted = weighted or w is not None
        w = w or 1.0
        if pred and truth:
            tp += 1
            add(w_tp, w)
        elif pred and not truth:
            fp += 1
            add(w_fp, w)
        elif not pred and truth:
            fn += 1
        else:
            tn += 1
        if truth and (recall_filter is None or recall_filter(r)):
            if pred:
                rtp += 1
                add(w_rtp, w)
            else:
                rfn += 1
                add(w_rfn, w)
    positives = rtp + rfn
    precision, precision_ci = weighted_proportion(w_tp[0], w_tp[0] + w_fp[0], w_tp[1] + w_fp[1])
    recall, recall_ci = weighted_proportion(w_rtp[0], w_rtp[0] + w_rfn[0], w_rtp[1] + w_rfn[1])
    return RuleScore(
        rule=rule,
        labelled=labelled,
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        precision=precision,
        precision_ci=precision_ci,
        recall=recall,
        recall_ci=recall_ci,
        recall_rows=positives,
        kappa=cohens_kappa(pairs),
        kappa_rows=len(pairs),
        weighted=weighted,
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
    if any(s.weighted for s in scores):
        title += " (precision / recall design-weighted; TP/FP/FN are raw sampled rows)"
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
