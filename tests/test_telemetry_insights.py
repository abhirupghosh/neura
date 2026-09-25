"""Unit tests for :mod:`neura.telemetry.insights` (project 033 insights panels)."""

from __future__ import annotations

import pytest

from neura.telemetry.insights import (
    CRITERIA,
    Core,
    Row,
    Session,
    build_sessions,
    clarity_core,
    insight_derived,
    lift_for,
    map_cause,
    median,
    review_core,
    sessions_core,
    suppress,
    takeaway,
    team_median,
    thirds,
    with_compare,
)


def _s(
    sid: str,
    *,
    n: int = 2,
    spec: float = 1.0,
    crit: dict[str, int] | None = None,
    outcome: str | None = "satisfied",
    modes: tuple[str, ...] = (),
    user: str = "u1",
    task: str = "feature",
) -> Session:
    return Session(
        session_id=sid,
        user_id=user,
        n=n,
        spec_sum=spec,
        crit=crit or {},
        by_task={task: (n, spec)},
        outcome=outcome,
        modes=modes,
        interactive=True,
    )


# ---------------------------------------------------------------- build


def test_build_sessions_merges_task_types_and_outcomes():
    prompts = [
        {"user_id": "u", "session_id": "s1", "task_type": "bugfix", "n": 2, "spec_sum": 1.0,
         "c_says_how_to_verify": 1},
        {"user_id": "u", "session_id": "s1", "task_type": None, "n": 1, "spec_sum": 0.5,
         "c_says_how_to_verify": 1},
    ]  # fmt: skip
    sessions = [{"user_id": "u", "session_id": "s1", "outcome": "partial", "modes": ["x"]}]
    out = build_sessions(prompts, sessions)
    s = out["s1"]
    assert s.n == 3 and s.spec_sum == pytest.approx(1.5)
    assert s.crit["says_how_to_verify"] == 2
    assert s.by_task == {"bugfix": (2, 1.0), "other": (1, 0.5)}
    assert s.outcome == "partial" and s.modes == ("x",) and s.interactive
    assert s.clarity == pytest.approx(50.0)


# ---------------------------------------------------------------- causes


@pytest.mark.parametrize(
    ("p", "missing", "cls", "linked", "want"),
    [
        (None, None, "defect", False, "not_linked"),
        (0.9, "requirement", "design", False, "not_linked"),
        (None, "none", "defect", True, "not_linked"),
        (0.2, "none", "design", True, "implementation_slip"),
        (0.2, "requirement", "defect", True, "implementation_slip"),
        (0.49, "context", "design", True, "implementation_slip"),
        (0.5, "requirement", "spec_mismatch", True, "spec_gap"),
        (0.8, "constraint", "design", True, "spec_gap"),
        (0.8, "verification", "missing_tests", True, "verification_gap"),
        (0.8, "context", "defect", True, "context_gap"),
        (0.8, "none", "defect", True, "spec_gap"),
        (0.8, None, "defect", True, "spec_gap"),
    ],
)
def test_map_cause(p, missing, cls, linked, want):
    assert map_cause(p, missing, cls, linked) == want


# ---------------------------------------------------------------- lift / thirds


def _impact_population() -> list[Session]:
    # 6 sessions meeting verify (>= half) with 5 satisfied, 6 without with 3 satisfied.
    out = []
    for i in range(6):
        out.append(_s(f"w{i}", crit={"says_how_to_verify": 1}, outcome="satisfied" if i < 5
                      else "not_satisfied"))  # fmt: skip
    for i in range(6):
        out.append(_s(f"o{i}", crit={}, outcome="satisfied" if i < 3 else "partial"))
    return out


def test_lift_math():
    lift, n_w, n_wo, rate_w = lift_for(_impact_population(), "says_how_to_verify")
    assert (n_w, n_wo) == (6, 6)
    assert rate_w == pytest.approx(83.3)
    # 83.3 / 50.0
    assert lift == pytest.approx(1.67, abs=0.01)


def test_lift_half_counts_as_meeting_and_unclear_excluded():
    sessions = [_s(f"a{i}", n=2, crit={"gives_context": 1}) for i in range(5)]
    sessions += [_s(f"b{i}", n=3, crit={"gives_context": 1}, outcome="partial") for i in range(5)]
    sessions += [_s("u", crit={"gives_context": 2}, outcome="unclear")]
    lift, n_w, n_wo, rate = lift_for(sessions, "gives_context")
    assert n_w == 5 and n_wo == 5  # 1 of 2 meets (half), 1 of 3 does not; unclear dropped
    assert rate == 100.0
    assert lift is None  # without-rate is 0


def test_lift_needs_five_each_side():
    sessions = _impact_population()[:10]  # 6 with, 4 without
    assert lift_for(sessions, "says_how_to_verify")[0] is None


def test_thirds_split_by_clarity():
    sessions = [_s(f"s{i}", n=1, spec=i / 10) for i in range(10)]
    top, bottom = thirds(sessions)
    assert [s.session_id for s in top] == ["s9", "s8", "s7"]
    assert {s.session_id for s in bottom} == {"s0", "s1", "s2"}
    assert thirds(sessions[:2]) == ([], [])


def test_thirds_ignores_unscored_sessions():
    sessions = [_s(f"s{i}", n=1, spec=i / 10) for i in range(3)] + [_s("z", n=0, spec=0)]
    top, bottom = thirds(sessions)
    assert len(top) == 1 and top[0].session_id == "s2" and bottom[0].session_id == "s0"


# ---------------------------------------------------------------- panels


def test_clarity_coverage_rows_and_headline():
    core = clarity_core(_impact_population(), "coverage")
    assert core.n == 24 and core.headline == pytest.approx(50.0)
    rows = {r.key: r for r in core.rows}
    assert list(rows) == list(CRITERIA)
    assert rows["says_how_to_verify"].value == pytest.approx(25.0)
    assert rows["says_how_to_verify"].lift == pytest.approx(1.67, abs=0.01)
    assert rows["names_components"].value == 0.0


def test_clarity_task_type_rows():
    sessions = [_s("a", n=4, spec=2.0, task="bugfix"), _s("b", n=2, spec=2.0, task="docs")]
    rows = {r.key: r for r in clarity_core(sessions, "task_type").rows}
    assert rows["bugfix"].value == 50.0 and rows["bugfix"].n == 4
    assert rows["docs"].value == 100.0


def test_sessions_outcomes_share_and_satisfied_rate():
    sessions = [_s(f"s{i}", outcome=o) for i, o in enumerate(
        ["satisfied"] * 4 + ["partial"] * 2 + ["unclear"] * 2 + [None])]  # fmt: skip
    core = sessions_core(sessions, "outcomes")
    assert core.headline == pytest.approx(66.7) and core.n == 6  # 4 / 6 rated
    rows = {r.key: r for r in core.rows}
    assert rows["satisfied"].value == 50.0  # 4 / 8 with an outcome
    assert rows["unclear"].value == 25.0
    assert rows["abandoned"].value == 0.0


def test_sessions_failure_modes_counts_sessions():
    sessions = [_s("a", modes=("search_loop", "retry_spiral")), _s("b", modes=("search_loop",))]
    sessions += [_s(f"c{i}") for i in range(4)]
    core = sessions_core(sessions, "failure_modes")
    assert core.n == 6 and core.headline == 3.0
    assert [(r.key, r.value) for r in core.rows] == [("search_loop", 2.0), ("retry_spiral", 1.0)]


def test_sessions_by_clarity_pairs_top_and_bottom():
    sessions = [_s(f"t{i}", n=1, spec=0.9, outcome="satisfied") for i in range(5)]
    sessions += [_s(f"m{i}", n=1, spec=0.5, outcome="partial") for i in range(5)]
    sessions += [_s(f"b{i}", n=1, spec=0.1, outcome="abandoned") for i in range(5)]
    core = suppress(sessions_core(sessions, "by_clarity"))
    rows = {r.key: r for r in core.rows}
    assert rows["satisfied"].value == 100.0 and rows["satisfied"].compare_value == 0.0
    assert rows["abandoned"].compare_value == 100.0
    assert "clearest prompts end satisfied 100%" in takeaway("sessions", "by_clarity", core)


def _comments() -> list[dict]:
    rows = []
    for cause, k in (("implementation_slip", 3), ("spec_gap", 4), ("not_linked", 3)):
        for _ in range(k):
            p = 0.8 if cause == "spec_gap" else (0.1 if cause != "not_linked" else None)
            rows.append({"cause": cause, "preventable_p": p, "missing": "requirement"})
    return rows


def test_review_causes_and_preventable():
    core = review_core(_comments(), "causes")
    rows = {r.key: r for r in core.rows}
    assert core.n == 10 and rows["spec_gap"].value == 40.0 and rows["not_linked"].value == 30.0
    assert core.headline == pytest.approx(57.1)  # 4 of 7 linked
    prev = review_core(_comments(), "preventable")
    assert prev.n == 7
    assert {r.key: r.value for r in prev.rows}["requirement"] == pytest.approx(57.1)


# ---------------------------------------------------------------- suppression / team


def test_suppress_panel_below_min_n_nulls_everything():
    core = Core(80.0, 4, [Row("a", "A", 50.0, 4, 4, lift=1.2, compare_value=3.0)])
    out = suppress(core)
    assert out.headline is None and out.rows[0].value is None and out.rows[0].lift is None


def test_suppress_row_below_min_n():
    core = Core(80.0, 20, [Row("a", "A", 50.0, 3, 3), Row("b", "B", 10.0, 9, 9)])
    out = suppress(core)
    assert out.headline == 80.0 and out.rows[0].value is None and out.rows[1].value == 10.0


def test_team_median_skips_thin_users():
    per_user = {
        "u1": Core(10.0, 10, [Row("a", "A", 1.0, 10, 10)]),
        "u2": Core(30.0, 10, [Row("a", "A", 3.0, 10, 10)]),
        "u3": Core(90.0, 2, [Row("a", "A", 9.0, 2, 2)]),  # n < 5: excluded
    }
    head, rows = team_median(per_user)
    assert head == 20.0 and rows == {"a": 2.0}
    assert median([]) is None


def test_with_compare_copies_values_by_key():
    core = Core(1.0, 10, [Row("a", "A", 1.0, 10, 10), Row("b", "B", 2.0, 10, 10)])
    other = Core(5.0, 10, [Row("a", "A", 7.0, 10, 10), Row("b", "B", 8.0, 2, 2)])
    out = with_compare(core, other)
    assert [r.compare_value for r in out.rows] == [7.0, None]


# ---------------------------------------------------------------- takeaways


def test_coverage_takeaway_matches_contract_example():
    core = suppress(clarity_core(_impact_population(), "coverage"))
    text = takeaway("clarity", "coverage", core)
    # weakest criterion is one of the 0% ones (alphabetical tie-break: gives_context)
    assert text == "Your prompts give the context the agent needs 0% of the time."
    rows = [r for r in core.rows if r.key != "says_how_to_verify"]
    only_verify = Core(core.headline, core.n, [r for r in core.rows if r not in rows])
    assert takeaway("clarity", "coverage", only_verify) == (
        "Your prompts say how to verify 25% of the time; sessions that do end satisfied "
        "1.7× as often."
    )


def test_takeaway_none_when_not_enough_data():
    core = suppress(Core(50.0, 3, [Row("says_how_to_verify", "x", 10.0, 3, 3)]))
    assert takeaway("clarity", "coverage", core) is None
    assert takeaway("sessions", "failure_modes", suppress(Core(1.0, 3, []))) is None


def test_impact_takeaway_uses_best_lift():
    core = suppress(clarity_core(_impact_population(), "impact"))
    assert takeaway("clarity", "impact", core) == (
        "Sessions where your prompts say how to verify end satisfied 1.7× as often as those "
        "where they don't."
    )


def test_other_takeaways():
    sessions = [_s(f"s{i}", outcome=o) for i, o in enumerate(["satisfied"] * 6 + ["partial"] * 4)]
    t = takeaway("sessions", "outcomes", suppress(sessions_core(sessions, "outcomes")))
    assert t == (
        "60% of your sessions with a clear outcome end satisfied; the most common other "
        "outcome is partially satisfied (40%)."
    )
    fm = suppress(sessions_core([_s(f"s{i}") for i in range(5)], "failure_modes"))
    assert takeaway("sessions", "failure_modes", fm).startswith("No confirmed failure modes")
    causes = suppress(review_core(_comments(), "causes"))
    assert takeaway("review", "causes", causes) == (
        "Most review comments on your PRs are spec gaps (40%)."
    )
    prev = suppress(review_core(_comments(), "preventable"))
    text = takeaway("review", "preventable", prev)
    assert text.startswith("57% of linked, valid review comments")
    themes = suppress(
        review_core(
            _comments(),
            "themes",
            [{"id": "t1", "title": "Error handling in src/*.py", "n_comments": 4}],
        )  # fmt: skip
    )
    assert takeaway("review", "themes", themes) == (
        "Your top recurring review theme is Error handling in src/*.py (4 comments)."
    )
    task = suppress(clarity_core([_s("a", n=6, spec=1.2, task="bugfix"),
                                   _s("b", n=6, spec=4.8, task="docs")], "task_type"))  # fmt: skip
    assert takeaway("clarity", "task_type", task) == (
        "Your bugfix prompts are the least specific: clarity 20/100 vs 50 overall."
    )


# ---------------------------------------------------------------- timeseries


def test_insight_derived_ratios_and_zero_denominators():
    b = {
        "_jev_prompts": 8,
        "_spec_sum": 4.0,
        "_verify_prompts": 2,
        "_rated_sessions": 6,
        "_satisfied_sessions": 3,
        "_confirmed_modes": 3,
        "_linked_comments": 8,
        "_preventable_comments": 2,
        "_eligible_comments_on_opened": 5,
        "_prs_opened": 2,
    }
    assert insight_derived(b) == {
        "clarity_score": 50.0,
        "verification_rate": 25.0,
        "satisfied_rate": 50.0,
        "confirmed_failure_modes": 3.0,
        "preventable_comment_share": 25.0,
        "review_comments_per_pr": 2.5,
    }
    empty = insight_derived({})
    assert empty["confirmed_failure_modes"] == 0.0
    assert all(v is None for k, v in empty.items() if k != "confirmed_failure_modes")


# ---------------------------------------------------------------- task prompts


@pytest.mark.parametrize(
    "text",
    ["continue", "Yes.", "ok, go ahead!", "LGTM ship it", "merged", "thanks!!", "do it - proceed",
     "looks good, thanks"],
)  # fmt: skip
def test_pure_approvals_are_not_task_prompts(text):
    from neura.telemetry.insights import is_approval, is_task_prompt

    assert is_approval(text)
    assert not is_task_prompt(first=False, words=len(text.split()), text=text)
    # Even padded past the word minimum, an approval-only prompt is excluded.
    padded = " ".join([text] * 12)
    assert not is_task_prompt(first=False, words=len(padded.split()), text=padded)


@pytest.mark.parametrize(
    ("first", "words", "text", "expected"),
    [
        (True, 1, "continue", True),  # the first prompt always starts a task
        (False, 5, "ok go ahead and push", False),  # short follow-up
        (False, 11, "rename the helper and update every caller in the server package", False),
        (False, 12, "rename the helper and update every caller in the server package now", True),
        (False, 14, "continue, but this time also add tests for the empty cursor branch", True),
        (False, None, None, False),
    ],
)
def test_task_prompt_rule(first, words, text, expected):
    from neura.telemetry.insights import is_task_prompt

    assert is_task_prompt(first=first, words=words, text=text) is expected


def test_task_prompt_sql_takes_the_approval_pattern():
    from neura.telemetry.insights import TASK_MIN_WORDS, task_prompt_sql

    sql = task_prompt_sql("e")
    assert sql.count("%s") == 1
    assert f"tp.words >= {TASK_MIN_WORDS}" in sql and "e.prompt_index" in sql


def test_summary_headlines_reuse_the_panel_math():
    from neura.telemetry.insights import Session, annotate_comment, summary_headlines

    sessions = [
        Session(f"s{i}", "u", n=1, spec_sum=0.5, outcome=o, interactive=True)
        for i, o in enumerate(["satisfied", "satisfied", "partial", "abandoned", "unclear"])
    ]
    comments = [
        annotate_comment({"evaluated": True, "originating_session_ids": ["s0"],
                          "preventable_p": p, "missing": "context"})
        for p in (0.9, 0.6, 0.1, 0.2, 0.3)
    ]  # fmt: skip
    out = summary_headlines(sessions, comments)
    # Only four rated sessions (unclear excluded) -> satisfied rate suppressed.
    assert out == {"clarity_score": 50.0, "satisfied_rate": None,
                   "preventable_comment_share": 40.0}  # fmt: skip


def test_insight_derived_suppresses_estimated_metrics_below_five_per_bucket():
    from neura.telemetry.insights import insight_derived

    small = {
        "_jev_prompts": 4,
        "_spec_sum": 2.0,
        "_verify_prompts": 1,
        "_rated_sessions": 4,
        "_satisfied_sessions": 2,
        "_linked_comments": 4,
        "_preventable_comments": 1,
        "_confirmed_modes": 2,
        "_eligible_comments_on_opened": 3,
        "_prs_opened": 1,
    }
    out = insight_derived(small)
    for key in ("clarity_score", "verification_rate", "satisfied_rate",
                "preventable_comment_share"):  # fmt: skip
        assert out[key] is None, key
    # Deterministic counts / ratios are not estimated and stay.
    assert out["confirmed_failure_modes"] == 2.0 and out["review_comments_per_pr"] == 3.0
    at_five = insight_derived({**small, "_jev_prompts": 5, "_spec_sum": 2.5})
    assert at_five["clarity_score"] == 50.0


def test_review_share_headline_is_suppressed_on_the_linked_denominator():
    from neura.telemetry.insights import annotate_comment, review_core, suppress, team_median

    linked = [annotate_comment({"evaluated": True, "originating_session_ids": ["s"],
                                "preventable_p": p, "missing": "context"})
              for p in (0.9, 0.9, 0.1, 0.1)]  # fmt: skip
    unlinked = [annotate_comment({"evaluated": False}) for _ in range(6)]
    for lens in ("causes", "preventable"):
        core = review_core(linked + unlinked, lens)
        assert core.headline == 50.0 and core.headline_n == 4
        shown = suppress(core)
        assert shown.headline is None, lens
    # causes rows still show: their denominator is all 10 comments.
    assert suppress(review_core(linked + unlinked, "causes")).rows[0].value is not None
    # The team median only takes users whose own linked denominator is >= 5.
    five = linked + [linked[0]]
    head, _ = team_median({"a": review_core(linked + unlinked, "causes"),
                           "b": review_core(five, "causes")})  # fmt: skip
    assert head == round(100 * 3 / 5, 1)


def test_highlight_spans_locate_snippets_and_skip_overlaps():
    from neura.telemetry.insights import highlight_spans

    text = "Edit src/a.py and src/a.py; run PYTEST to verify it."
    spans = highlight_spans(
        text,
        {"path_refs": ["src/a.py"], "verification": ["pytest to verify"], "vague": ["it"],
         "identifier_refs": ["src/a"], "constraints": ["not there"]},
    )  # fmt: skip
    assert spans == [
        {"start": 5, "end": 13, "criterion": "names_components"},
        {"start": 18, "end": 26, "criterion": "names_components"},
        {"start": 32, "end": 48, "criterion": "says_how_to_verify"},
    ]
    assert text[32:48] == "PYTEST to verify"
    assert highlight_spans(None, {"path_refs": ["x"]}) == []
    assert highlight_spans("x", ["not", "a", "dict"]) == []


# ---------------------------------------------------------------- unattributed (commit attribution)


def test_annotate_comment_buckets_unattributed_reason():
    from neura.telemetry.insights import annotate_comment

    linked = annotate_comment(
        {"evaluated": True, "originating_session_ids": ["s"], "unattributed_reason": "bot"}
    )
    assert linked["unattributed"] is None
    hand = annotate_comment({"evaluated": False, "unattributed_reason": "written_by_hand"})
    assert hand["unattributed"] == "written_by_hand" and hand["cause"] == "not_linked"
    assert annotate_comment({"evaluated": False})["unattributed"] == "pending"
    assert annotate_comment({"unattributed_reason": "weird"})["unattributed"] == "pending"


def test_review_unattributed_lens_breaks_down_the_unlinked():
    from neura.telemetry.insights import UNATTRIBUTED_KEYS, annotate_comment

    comments = [
        annotate_comment({"evaluated": True, "originating_session_ids": ["s"]}) for _ in range(4)
    ]
    comments += [annotate_comment({"unattributed_reason": "written_by_hand"}) for _ in range(3)]
    comments += [annotate_comment({"unattributed_reason": "author_no_telemetry"})]
    comments += [annotate_comment({}) for _ in range(2)]
    core = review_core(comments, "unattributed")
    rows = {r.key: r for r in core.rows}
    assert [r.key for r in core.rows] == list(UNATTRIBUTED_KEYS)
    assert core.n == 10 and core.headline == 40.0  # 4 of 10 linked
    assert rows["written_by_hand"].value == 30.0 and rows["written_by_hand"].n == 3
    assert rows["pending"].n == 2 and rows["bot"].n == 0
    assert takeaway("review", "unattributed", suppress(core)) == (
        "40% of review comments on your PRs link to a session; "
        "the most common gap: written by hand (30%)."
    )
