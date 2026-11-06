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
