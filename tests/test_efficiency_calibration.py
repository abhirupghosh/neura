"""Calibration maths for the efficiency score (project 035, phase 2)."""

from __future__ import annotations

import pytest

from neura.telemetry.efficiency import MIN_CALIBRATION_PAIRS, calibration_stats


def _row(complexity: str | None, est: float | None, real: float) -> dict[str, object]:
    return {"complexity": complexity, "human_equiv_hours": est, "self_reported_hours": real}


def _by_name(rows):
    return {b.complexity: b for b in calibration_stats(rows)}


def test_small_samples_report_counts_only():
    buckets = _by_name([_row("small", 1.0, 2.0)] * (MIN_CALIBRATION_PAIRS - 1))
    small = buckets["small"]
    assert small.n == MIN_CALIBRATION_PAIRS - 1
    assert (small.mae_hours, small.bias_hours, small.median_ratio) == (None, None, None)


def test_error_bias_and_ratio_per_bucket_and_overall():
    rows = [_row("medium", est, real) for est, real in [(6, 4), (4, 4), (2, 4), (8, 4), (5, 4)]]
    rows += [_row("small", 1.0, 1.0)] * 5
    buckets = _by_name(rows)
    medium = buckets["medium"]
    assert medium.n == 5
    assert medium.mae_hours == pytest.approx((2 + 0 + 2 + 4 + 1) / 5)
    assert medium.bias_hours == pytest.approx((2 + 0 - 2 + 4 + 1) / 5)
    assert medium.median_ratio == pytest.approx(1.25)
    assert buckets["small"].mae_hours == 0
    assert buckets["all"].n == 10
    assert buckets["large"].n == 0


def test_rows_without_an_estimate_are_skipped():
    rows = [_row("small", None, 3.0), _row(None, 2.0, 2.0), _row("small", float("nan"), 1.0)]
    buckets = _by_name(rows)
    assert buckets["small"].n == 0
    assert buckets["all"].n == 1  # unknown complexity still counts overall
    assert [b.complexity for b in calibration_stats([])] == [
        "trivial",
        "small",
        "medium",
        "large",
        "all",
    ]


def test_zero_self_report_is_excluded_from_the_ratio_only():
    rows = [_row("trivial", 0.25, 0.0)] + [_row("trivial", 0.5, 0.5)] * 4
    trivial = _by_name(rows)["trivial"]
    assert trivial.n == 5
    assert trivial.median_ratio == pytest.approx(1.0)


# ---------------------------------------------------------------- gate + score (phase 3)

from neura.telemetry.efficiency import (  # noqa: E402
    GATE_MIN_PAIRS,
    MIN_USEFUL_SESSIONS,
    PersonInputs,
    calibration_gate,
    combine,
    rating,
    score_person,
    team_medians,
)


def _pairs(n: int, people: int, est: float, real: float) -> list[dict[str, object]]:
    return [
        {
            "user_id": f"u{i % people}",
            "human_equiv_hours": est,
            "self_reported_hours": real,
            "complexity": ("medium", "large")[i % 2],
        }
        for i in range(n)
    ]


def test_gate_passes_with_enough_unbiased_reports():
    gate = calibration_gate(_pairs(GATE_MIN_PAIRS, 5, 4.2, 4.0))
    assert gate.passed and gate.reasons == ()
    assert gate.bias_share == pytest.approx(0.05)


@pytest.mark.parametrize(
    ("rows", "reason"),
    [
        (_pairs(GATE_MIN_PAIRS - 1, 5, 4, 4), "self-reports"),
        (_pairs(GATE_MIN_PAIRS, 4, 4, 4), "engineers"),
        (_pairs(GATE_MIN_PAIRS, 5, 6, 4), "biased"),
        (_pairs(GATE_MIN_PAIRS, 5, 1, 4), "off by more than half"),
    ],
)
def test_gate_stays_closed_and_says_why(rows, reason):
    gate = calibration_gate(rows)
    assert not gate.passed
    assert any(reason in r for r in gate.reasons)


def test_gate_counts_only_people_with_enough_reports():
    rows = _pairs(28, 7, 4, 4) + _pairs(2, 1, 4, 4)  # u0 gets 2 extra; 7 people, 4+ each
    assert calibration_gate(rows).passed
    thin = [dict(r, user_id=f"solo{i}") for i, r in enumerate(_pairs(30, 1, 4, 4)[:6])]
    gate = calibration_gate(_pairs(24, 4, 4, 4) + thin)  # 4 real reporters + 6 one-offs
    assert not gate.passed and gate.people == 4


def test_gate_rejects_one_engineer_dominating():
    rows = _pairs(20, 5, 4, 4) + [dict(r, user_id="u0") for r in _pairs(12, 1, 4, 4)]
    gate = calibration_gate(rows)
    assert not gate.passed
    assert any("too many" in r for r in gate.reasons)


def test_gate_needs_medium_and_large_to_pass_on_their_own():
    good_small = [dict(r, complexity="small") for r in _pairs(30, 5, 4, 4)]
    gate = calibration_gate(good_small)
    assert any("medium" in r for r in gate.reasons) and any("large" in r for r in gate.reasons)
    # Overall fine, but large estimates are double the self-reports.
    rows = [dict(r, complexity="medium") for r in _pairs(60, 5, 4, 4)] + [
        dict(r, complexity="large") for r in _pairs(10, 5, 13, 8)
    ]
    gate = calibration_gate(rows)
    assert not gate.passed and gate.reasons == ("large estimates are off",)


def test_mostly_unpriced_spend_is_not_gradeable():
    from neura.telemetry.efficiency import mostly_unpriced

    p = _p("g", hours=40, cu=1, days=10)
    p.priced_tokens, p.unpriced_tokens = 100, 300
    assert mostly_unpriced(p)
    assert score_person(p, team_medians([p, _p("a", hours=10, cu=10, days=10)])).grade == "unknown"


def test_rating_is_half_at_the_median_and_flattens():
    assert rating(2.0, 2.0) == 0.5
    assert rating(20.0, 2.0) == pytest.approx(10 / 11)
    assert rating(1.0, 0.0) is None and rating(None, 1.0) is None


def test_combine_matches_devins_formula():
    assert combine(0.5, 0.5) == pytest.approx(100 * (0.5 + 0.2 * 0.5 * 0.5))
    assert combine(1.0, 1.0) == pytest.approx(100.0)
    assert combine(0.0, 1.0) == pytest.approx(20.0)


def _p(uid: str, *, hours: float, cu: float, days: int, useful: int = MIN_USEFUL_SESSIONS):
    return PersonInputs(
        user_id=uid, compute_units=cu, useful_hours=hours, active_days=days, useful_sessions=useful
    )


def test_median_person_scores_at_the_midpoint_and_thin_samples_are_unknown():
    people = [
        _p("a", hours=10, cu=10, days=10),
        _p("b", hours=20, cu=10, days=10),
        _p("c", hours=40, cu=10, days=10),
        _p("thin", hours=1000, cu=1, days=1, useful=MIN_USEFUL_SESSIONS - 1),
    ]
    medians = team_medians(people)
    assert medians.people == 3
    assert (medians.hours_per_cu, medians.hours_per_day) == (2.0, 2.0)  # thin sample excluded
    b = score_person(people[1], medians)
    assert b.grade == "scored" and b.score == pytest.approx(55.0)
    thin = score_person(people[3], medians)
    assert thin.grade == "unknown" and thin.score is None
    assert thin.hours_per_cu == 1000  # raw supporting figure still reported


def test_gate_rejects_errors_that_cancel_out():
    """15 estimates at 0.4x and 15 at 1.6x: zero bias and a median ratio of 1.0."""
    rows = [
        {
            "user_id": f"u{i % 5}",
            "human_equiv_hours": 4.0 * (0.4 if i % 2 else 1.6),
            "self_reported_hours": 4.0,
            "complexity": ("medium", "large")[(i // 2) % 2],
        }
        for i in range(30)
    ]
    gate = calibration_gate(rows)
    assert gate.bias_share == pytest.approx(0.0) and gate.median_ratio == pytest.approx(1.0)
    assert not gate.passed
    assert "individual estimates are too far off" in gate.reasons
    assert gate.median_abs_error == pytest.approx(0.6)
