"""Identity reconciliation against the live reposts of Nov 8-10 2026.

``fixtures/live_repost_findings.json`` holds findings the bot posted inline more than once on
abhirupghosh PRs: real fingerprints, classes, titles and anchors (from the comment markers and
the "Prompt To Fix" line range), with ``existing_code`` rebuilt verbatim from those lines at the
finding's head. The mechanism keys are not on GitHub, so every finding here gets its own
unrelated key: the worst case for drift, and the reason titles must carry identity.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from neura.reviews.matching import canonical_fingerprints, same_mechanism

_ROWS = json.loads((Path(__file__).parent / "fixtures" / "live_repost_findings.json").read_text())
_BY_FP = {
    r["fingerprint"]: {**r, "mechanism_key": f"unrelated-key-{r['fingerprint']}"} for r in _ROWS
}


def f(fp: str, **change: object) -> dict:
    return {**_BY_FP[fp], **change}


def row(fp: str, *, comment: int | None) -> dict:
    """An existing ``review_findings`` row, created when the finding was first posted."""
    created = datetime.fromisoformat(_BY_FP[fp]["posted_at"].replace("Z", "+00:00"))
    return f(fp, github_comment_id=comment, created_at=created)


# (later post, first post) of one finding, with the gate that let the later one through before.
REPOSTS = [
    # platform#1847, identical class and code at every head: mechanism-key drift.
    ("115d73c041f0d6f7", "8714d25d80f31b65"),
    ("7cdf0dc8d9cd64b6", "8714d25d80f31b65"),
    ("fff9b09fd0b116b8", "8714d25d80f31b65"),
    ("721e7688bd044d02", "8714d25d80f31b65"),
    ("348794c0236eb402", "a5d3778c8c25ff12"),
    ("f82aa50cdf2fdf94", "a5d3778c8c25ff12"),
    # platform#2815: class relabelled missing-wiring -> logic-error.
    ("20634944d742d4ac", "9e54a4d8c47e9b73"),
    # platform#2299: mechanism-key drift.
    ("a3d1adf5d9d35a37", "2f2c67517d840ba6"),
    # platform#2818: anchor widened 183-186 -> 183-190, mechanism-key drift.
    ("6ebdb4b02ec79855", "cabe820336c02535"),
    # platform#2814: class relabelled and re-anchored 46 lines lower, onto another finding's code.
    ("809b140875f5fbab", "57594a2fe633ba47"),
    # neura-harness#133: anchor narrowed 3939-3940 -> 3939, mechanism-key drift.
    ("6beadec8da876008", "f7a6503757b79885"),
    # neura-harness#133: class relabelled logic-error -> error-swallowed.
    ("0b962c96f7cc6019", "27bb5d7a21abcbe2"),
    # neura-harness#133: code moved down 10 lines (outside the old 5-line window).
    ("ef5b32dabcbeb9c9", "7fa8665dac061896"),
]

# Different findings posted on the same PR, file and often function.
DISTINCT = [
    ("17b0a6573d3d66ae", "57594a2fe633ba47"),  # 2814: 20 lines apart, both at 3933a67
    ("cb0e0e0915a6d982", "c6640bd097edd3e4"),  # harness#133: cancellation, 12 lines apart
    ("7fa8665dac061896", "27bb5d7a21abcbe2"),  # harness#133: same batch path, 31 lines apart
    ("b20047d9dd0bde83", "cabe820336c02535"),  # 2818: same module, line summaries
    ("c558dd2b8ce6e588", "8bd16b901b6e57ec"),  # 2781: follow-up variant, new title and code
]


@pytest.mark.parametrize(("new", "old"), REPOSTS)
def test_live_repost_continues_the_first_post(new: str, old: str) -> None:
    assert same_mechanism(f(new), f(old))
    assert canonical_fingerprints([f(new)], [f(old)]) == {new: old}


@pytest.mark.parametrize(("a", "b"), DISTINCT)
def test_live_distinct_findings_stay_apart(a: str, b: str) -> None:
    assert not same_mechanism(f(a), f(b))
    assert not same_mechanism(f(b), f(a))


def test_title_beats_shared_code_when_a_finding_is_re_anchored() -> None:
    # 809b14 quotes 17b0a657's lines verbatim but restates 57594a2f's finding.
    both = [f("57594a2fe633ba47"), f("17b0a6573d3d66ae")]
    assert canonical_fingerprints([f("809b140875f5fbab")], both) == {
        "809b140875f5fbab": "57594a2fe633ba47"
    }


def test_earlier_duplicates_collapse_onto_the_first_posted_row() -> None:
    # platform#1847 at d83f79a: three rows already exist for one finding. The old matcher saw
    # every candidate as ambiguous and posted a fourth copy.
    rows = [
        row("115d73c041f0d6f7", comment=2),
        row("8714d25d80f31b65", comment=1),
        row("7cdf0dc8d9cd64b6", comment=3),
        row("a5d3778c8c25ff12", comment=4),  # the other finding on the PR
    ]
    incoming = [f("fff9b09fd0b116b8"), f("f82aa50cdf2fdf94", fingerprint="conv-new")]
    assert canonical_fingerprints(incoming, rows) == {
        "fff9b09fd0b116b8": "8714d25d80f31b65",
        "conv-new": "a5d3778c8c25ff12",
    }
    # A posted row wins over an older row that never reached GitHub.
    rows[1] = row("8714d25d80f31b65", comment=None)
    assert canonical_fingerprints(incoming[:1], rows) == {"fff9b09fd0b116b8": "115d73c041f0d6f7"}


def test_full_pr_replay_never_posts_a_finding_twice() -> None:
    """Replay each PR's posts in order: every repost maps onto a row, nothing distinct does.

    Like ``ReviewRepository._upsert_finding``, a matched row keeps its fingerprint but takes the
    new sighting's content, so later heads are matched against the latest sighting.
    """
    first_post = dict(REPOSTS)
    for pr in sorted({r["pr"] for r in _ROWS}):
        rows: dict[str, dict] = {}
        for head in dict.fromkeys(r["head"] for r in _ROWS if r["pr"] == pr):
            run = [f(r["fingerprint"]) for r in _ROWS if r["pr"] == pr and r["head"] == head]
            mapped = canonical_fingerprints(run, list(rows.values()))
            expected = {x["fingerprint"]: first_post.get(x["fingerprint"]) for x in run}
            assert mapped == {k: v for k, v in expected.items() if v}, (pr, head)
            for x in run:
                fp = mapped.get(x["fingerprint"], x["fingerprint"])
                rows[fp] = {**x, "fingerprint": fp}


def sibling(fp: str, title: str, line: int, code: str) -> dict:
    return {
        "fingerprint": fp,
        "taxonomy_class": "missing-authz-check",
        "path": "apps/api/routes/admin.py",
        "side": "RIGHT",
        "start_line": line,
        "end_line": line + 1,
        "title": title,
        "existing_code": code,
        "mechanism_key": f"key-{fp}",
        "github_comment_id": int(line),
    }


TITLE = "Admin route skips the organization membership check"
R1 = sibling("r1", TITLE, 40, "    return await list_members(org_id)")
R2 = sibling("r2", TITLE, 95, "    return await export_members(org_id)")


def test_same_titled_siblings_each_continue_their_own_row() -> None:
    a = {**R1, "fingerprint": "a", "start_line": 42, "end_line": 43, "mechanism_key": "x"}
    b = {**R2, "fingerprint": "b", "start_line": 97, "end_line": 98, "mechanism_key": "y"}
    assert canonical_fingerprints([a, b], [R1, R2]) == {"a": "r1", "b": "r2"}
    # One sibling fixed: the survivor still continues its own row, not the fixed one.
    assert canonical_fingerprints([b], [R1, R2]) == {"b": "r2"}
    # Re-anchored onto neither sibling's code: the nearer row wins.
    moved = {**b, "existing_code": "    rows = await export_rows(org_id, limit)"}
    assert canonical_fingerprints([moved], [R1, R2]) == {"b": "r2"}
