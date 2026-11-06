"""Efficiency-score maths (project 035). Pure: no I/O.

Phase 2 holds calibration: how far the digest's ``human_equiv_hours`` estimate
(prompt version 3) is from the hours the engineer reports for the same family.
The score itself (phase 3) builds on the same inputs; nothing here is shown as
a score until calibration says the estimate is usable.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from neura.telemetry.session_digest import COMPLEXITIES

#: Below this many calibrated families a bucket reports no error figures.
MIN_CALIBRATION_PAIRS = 5


@dataclass(frozen=True, slots=True)
class CalibrationBucket:
    """Estimate error over one complexity bucket (or ``all``)."""

    complexity: str
    n: int
    #: Mean |estimate - self-report|, hours. ``None`` below the minimum sample.
    mae_hours: float | None
    #: Mean (estimate - self-report): positive means the digest over-estimates.
    bias_hours: float | None
    #: Median of estimate / self-report over pairs with a positive self-report.
    median_ratio: float | None


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _bucket(name: str, pairs: list[tuple[float, float]]) -> CalibrationBucket:
    n = len(pairs)
    if n < MIN_CALIBRATION_PAIRS:
        return CalibrationBucket(name, n, None, None, None)
    errors = [est - real for est, real in pairs]
    ratios = [est / real for est, real in pairs if real > 0]
    return CalibrationBucket(
        complexity=name,
        n=n,
        mae_hours=round(sum(abs(e) for e in errors) / n, 3),
        bias_hours=round(sum(errors) / n, 3),
        median_ratio=None if not ratios else round(_median(ratios) or 0.0, 3),
    )


def calibration_stats(rows: Iterable[Mapping[str, object]]) -> list[CalibrationBucket]:
    """Per-complexity and overall error, from rows carrying ``complexity``,
    ``human_equiv_hours`` (the estimate) and ``self_reported_hours``.

    Rows with no estimate (pre-v3 digests, or hours dropped by validation) are
    skipped: there is nothing to compare.
    """
    by_bucket: dict[str, list[tuple[float, float]]] = {c: [] for c in COMPLEXITIES}
    every: list[tuple[float, float]] = []
    for row in rows:
        est, real = row.get("human_equiv_hours"), row.get("self_reported_hours")
        if not isinstance(est, int | float) or not isinstance(real, int | float):
            continue
        if not (math.isfinite(est) and math.isfinite(real)):
            continue
        pair = (float(est), float(real))
        every.append(pair)
        complexity = row.get("complexity")
        if isinstance(complexity, str) and complexity in by_bucket:
            by_bucket[complexity].append(pair)
    return [_bucket(c, by_bucket[c]) for c in COMPLEXITIES] + [_bucket("all", every)]


# ---------------------------------------------------------------- calibration gate (phase 3)

#: The bar calibration must clear before any score is shown (project 035 spec).
GATE_MIN_PAIRS = 30
GATE_MIN_PEOPLE = 5
GATE_MAX_BIAS_SHARE = 0.25
GATE_RATIO_RANGE = (0.67, 1.5)
#: A person counts toward GATE_MIN_PEOPLE only with at least this many self-reports.
GATE_MIN_PAIRS_PER_PERSON = 3
#: No one person may supply more than this share of the pairs.
GATE_MAX_PERSON_SHARE = 0.30
#: Buckets that must each pass bias and ratio on their own, and their minimum size.
GATE_REQUIRED_BUCKETS = ("medium", "large")
GATE_MIN_BUCKET_PAIRS = 8
#: Median of |estimate - self| / self. Bias and the median ratio are signed, so equal
#: over- and underestimates cancel (15 ratios of 0.4 and 15 of 1.6 give bias 0 and
#: median 1.0); this bound does not cancel.
GATE_MAX_MEDIAN_ABS_ERROR = 0.35


@dataclass(frozen=True, slots=True)
class CalibrationGate:
    passed: bool
    pairs: int
    people: int
    #: |mean(estimate - self)| / mean(self). ``None`` with no pairs.
    bias_share: float | None
    median_ratio: float | None
    #: Why the gate is closed, as short phrases; empty when it passed.
    reasons: tuple[str, ...]
    #: Median absolute percentage error over pairs with a positive self-report.
    median_abs_error: float | None = None


def _bias_and_ratio(pairs: list[tuple[float, float]]) -> tuple[float | None, float | None]:
    mean_real = sum(r for _, r in pairs) / len(pairs)
    bias = sum(e - r for e, r in pairs) / len(pairs)
    bias_share = round(abs(bias) / mean_real, 3) if mean_real > 0 else None
    ratio = _median([e / r for e, r in pairs if r > 0])
    return bias_share, None if ratio is None else round(ratio, 3)


def _median_abs_error(pairs: list[tuple[float, float]]) -> float | None:
    err = _median([abs(e - r) / r for e, r in pairs if r > 0])
    return None if err is None else round(err, 3)


def _within(pairs: list[tuple[float, float]]) -> bool:
    bias_share, ratio = _bias_and_ratio(pairs)
    err = _median_abs_error(pairs)
    lo, hi = GATE_RATIO_RANGE
    return (
        bias_share is not None
        and bias_share <= GATE_MAX_BIAS_SHARE
        and ratio is not None
        and lo <= ratio <= hi
        and err is not None
        and err <= GATE_MAX_MEDIAN_ABS_ERROR
    )


def calibration_gate(rows: Iterable[Mapping[str, object]]) -> CalibrationGate:
    """Whether the digest's hour estimates are trustworthy enough to score on.

    Overall: enough pairs, from enough people who each reported at least
    :data:`GATE_MIN_PAIRS_PER_PERSON` times, with no one person over
    :data:`GATE_MAX_PERSON_SHARE` of the pairs, bias and median ratio in range,
    and a median absolute error within :data:`GATE_MAX_MEDIAN_ABS_ERROR` (so
    errors that cancel out don't pass). Each of :data:`GATE_REQUIRED_BUCKETS`
    must also pass on its own, so accurate small tasks can't carry inaccurate big
    ones.
    """
    pairs: list[tuple[float, float]] = []
    by_person: dict[object, int] = {}
    by_bucket: dict[str, list[tuple[float, float]]] = {b: [] for b in GATE_REQUIRED_BUCKETS}
    for row in rows:
        est, real = row.get("human_equiv_hours"), row.get("self_reported_hours")
        if not isinstance(est, int | float) or not isinstance(real, int | float):
            continue
        if not (math.isfinite(est) and math.isfinite(real)):
            continue
        pair = (float(est), float(real))
        pairs.append(pair)
        person = row.get("user_id")
        by_person[person] = by_person.get(person, 0) + 1
        bucket = row.get("complexity")
        if isinstance(bucket, str) and bucket in by_bucket:
            by_bucket[bucket].append(pair)
    people = sum(1 for n in by_person.values() if n >= GATE_MIN_PAIRS_PER_PERSON)
    reasons: list[str] = []
    if len(pairs) < GATE_MIN_PAIRS:
        reasons.append(f"needs {GATE_MIN_PAIRS} self-reports, has {len(pairs)}")
    if people < GATE_MIN_PEOPLE:
        reasons.append(
            f"needs {GATE_MIN_PEOPLE} engineers with {GATE_MIN_PAIRS_PER_PERSON}+ "
            f"self-reports, has {people}"
        )
    if pairs and max(by_person.values()) > GATE_MAX_PERSON_SHARE * len(pairs):
        reasons.append("one engineer supplies too many of the self-reports")
    bias_share = median_ratio = abs_error = None
    if pairs:
        bias_share, median_ratio = _bias_and_ratio(pairs)
        abs_error = _median_abs_error(pairs)
        if abs_error is None or abs_error > GATE_MAX_MEDIAN_ABS_ERROR:
            reasons.append("individual estimates are too far off")
        if bias_share is None or bias_share > GATE_MAX_BIAS_SHARE:
            reasons.append("estimates are biased")
        lo, hi = GATE_RATIO_RANGE
        if median_ratio is None or not lo <= median_ratio <= hi:
            reasons.append("estimates are off by more than half")
    for bucket, bucket_pairs in by_bucket.items():
        if len(bucket_pairs) < GATE_MIN_BUCKET_PAIRS:
            reasons.append(
                f"needs {GATE_MIN_BUCKET_PAIRS} {bucket} self-reports, has {len(bucket_pairs)}"
            )
        elif not _within(bucket_pairs):
            reasons.append(f"{bucket} estimates are off")
    return CalibrationGate(
        passed=not reasons,
        pairs=len(pairs),
        people=people,
        bias_share=bias_share,
        median_ratio=median_ratio,
        reasons=tuple(reasons),
        median_abs_error=abs_error,
    )


# ---------------------------------------------------------------- the score (phase 3)

#: Fewer useful root sessions than this in the window: grade Unknown, no score.
MIN_USEFUL_SESSIONS = 10
#: Weight of volume in the score: 100 x (E + VOLUME_WEIGHT x V x (1 - E)).
VOLUME_WEIGHT = 0.2


@dataclass(slots=True)
class PersonInputs:
    """One person's window, already aggregated per lineage root."""

    user_id: str
    compute_units: float = 0.0
    root_sessions: int = 0
    useful_sessions: int = 0
    useful_hours: float = 0.0
    active_days: int = 0
    merged_prs: int = 0
    stuck_roots: int = 0
    unpriced_tokens: int = 0
    priced_tokens: int = 0


@dataclass(frozen=True, slots=True)
class PersonScore:
    user_id: str
    grade: str  # "scored" | "unknown"
    score: float | None
    efficiency: float | None  # E, 0..1
    volume: float | None  # V, 0..1
    hours_per_cu: float | None
    hours_per_day: float | None
    inputs: PersonInputs


def rating(x: float | None, median: float | None) -> float | None:
    """``x / (x + median)``: 0.5 at the team median, flattening above it."""
    if x is None or median is None or median <= 0 or x < 0:
        return None
    return x / (x + median)


def combine(efficiency: float, volume: float) -> float:
    return 100 * (efficiency + VOLUME_WEIGHT * volume * (1 - efficiency))


def _raw(p: PersonInputs) -> tuple[float | None, float | None]:
    per_cu = p.useful_hours / p.compute_units if p.compute_units > 0 else None
    per_day = p.useful_hours / p.active_days if p.active_days > 0 else None
    return per_cu, per_day


#: Above this share of unpriced tokens (Grok without usage data, Devin without a rate)
#: the spend figure is too partial to score on.
MAX_UNPRICED_SHARE = 0.5


def mostly_unpriced(p: PersonInputs) -> bool:
    total = p.priced_tokens + p.unpriced_tokens
    return total > 0 and p.unpriced_tokens / total > MAX_UNPRICED_SHARE


def _gradeable(p: PersonInputs) -> bool:
    return p.useful_sessions >= MIN_USEFUL_SESSIONS and not mostly_unpriced(p)


@dataclass(frozen=True, slots=True)
class TeamMedians:
    hours_per_cu: float | None
    hours_per_day: float | None
    people: int


def team_medians(people: Iterable[PersonInputs]) -> TeamMedians:
    """Medians over gradeable people only, so thin samples don't set the bar."""
    per_cu: list[float] = []
    per_day: list[float] = []
    n = 0
    for p in people:
        if not _gradeable(p):
            continue
        n += 1
        cu, day = _raw(p)
        if cu is not None:
            per_cu.append(cu)
        if day is not None:
            per_day.append(day)
    return TeamMedians(_median(per_cu), _median(per_day), n)


def score_person(p: PersonInputs, medians: TeamMedians) -> PersonScore:
    per_cu, per_day = _raw(p)
    e = rating(per_cu, medians.hours_per_cu)
    v = rating(per_day, medians.hours_per_day)
    scored = _gradeable(p) and e is not None and v is not None
    return PersonScore(
        user_id=p.user_id,
        grade="scored" if scored else "unknown",
        score=round(combine(e, v), 1) if scored and e is not None and v is not None else None,
        efficiency=round(e, 4) if scored and e is not None else None,
        volume=round(v, 4) if scored and v is not None else None,
        hours_per_cu=None if per_cu is None else round(per_cu, 4),
        hours_per_day=None if per_day is None else round(per_day, 4),
        inputs=p,
    )
