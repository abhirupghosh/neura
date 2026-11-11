from __future__ import annotations

from neura.reviews.matching import canonical_fingerprints, same_mechanism


def original():
    return {
        "fingerprint": "old",
        "taxonomy_class": "logic-error",
        "path": "src/ledger/statements.py",
        "side": "RIGHT",
        "start_line": 39,
        "end_line": 39,
        "existing_code": "    periods = days_late // 30",
        "mechanism_key": "late-fee-floors-instead-of-started-periods",
    }


def drifted():
    return {
        **original(),
        "fingerprint": "new",
        "end_line": 40,
        "existing_code": (
            "    periods = days_late // 30\n    fee = total_cents * periods * 15 // 1000"
        ),
        "mechanism_key": "late-fee-floor-instead-of-started-periods",
    }


def test_live_late_fee_anchor_and_wording_drift_reuses_identity():
    assert canonical_fingerprints([drifted()], [original()]) == {"new": "old"}


def test_distinct_nearby_mechanism_and_missing_evidence_stay_separate():
    for change in (
        {"mechanism_key": "wrong-tenant-query"},
        {"existing_code": "return"},
        {"side": "LEFT"},
        {"taxonomy_class": "injection"},
        {"path": "other.py"},
        {"start_line": 100, "end_line": 100},
    ):
        assert not same_mechanism({**drifted(), **change}, original())


def test_ambiguity_and_exact_matches_never_steal_another_identity():
    assert (
        canonical_fingerprints([drifted()], [original(), {**original(), "fingerprint": "other"}])
        == {}
    )
    assert (
        canonical_fingerprints([drifted(), {**drifted(), "fingerprint": "other"}], [original()])
        == {}
    )
    assert canonical_fingerprints([original(), drifted()], [original()]) == {}


def test_restated_title_links_across_class_and_line_drift():
    old = {**original(), "title": "Late fee charges per completed period, not per started one"}
    new = {
        **drifted(),
        "title": "Late fee charges per completed period, not per started one.",
        "taxonomy_class": "data-integrity",
        "start_line": 90,
        "end_line": 91,
        "existing_code": "return fee",
        "mechanism_key": "something-else-entirely",
    }
    assert same_mechanism(new, old)
    # Other sides, other files and distant anchors never link on title alone.
    for change in ({"side": "LEFT"}, {"path": "other.py"}, {"start_line": 200, "end_line": 200}):
        assert not same_mechanism({**new, **change}, old)
    # Nor do titles too short to identify a finding.
    short = "Late fee wrong"
    assert not same_mechanism({**new, "title": short}, {**old, "title": short})


def test_same_code_links_on_title_words_when_mechanism_keys_drift():
    old = {**original(), "title": "Late fee floors partial periods instead of rounding up"}
    new = {
        **drifted(),
        "title": "Late fee floors partial periods rather than rounding up",
        "mechanism_key": "days-late-integer-division",
    }
    assert same_mechanism(new, old)
    assert not same_mechanism({**new, "title": "Fee total overflows for large balances"}, old)


def test_mixed_candidates_resolve_only_on_a_single_title_match():
    titled = {**original(), "title": "Late fee floors partial periods instead of rounding up"}
    other = {**original(), "fingerprint": "other", "title": "Statement total skips refunds"}
    new = {**drifted(), "title": titled["title"]}
    assert canonical_fingerprints([new], [titled, other]) == {"new": "old"}
    untitled = {**drifted(), "title": ""}
    assert canonical_fingerprints([untitled], [titled, other]) == {}
