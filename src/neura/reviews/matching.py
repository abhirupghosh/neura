"""Conservative identity reconciliation for re-reviewed findings, independent of judge labels.

A finding's fingerprint hashes model-written text (the mechanism key and the quoted code), so
an independent re-review of the same defect at a new head often produces a new fingerprint.
Without reconciliation the poster treats it as new and posts the finding again (live, Nov
2026: one finding posted at five heads of one PR). These rules link a new finding to an
existing row of the same PR, on the same path and side, when either:

* **Restated title.** The normalized titles are equal (at least four words) and the anchors
  are within :data:`TITLE_WINDOW` lines. The taxonomy class may differ: live re-reviews kept
  the title verbatim while relabelling the class or re-anchoring a few dozen lines away.
* **Same code, same mechanism.** The taxonomy class is equal, the anchors are within
  :data:`CODE_WINDOW` lines, one quoted code block contains the other (at least 12
  non-whitespace characters), and the mechanism keys or the titles share most of their words.

Two distinct defects in one function differ in title and mechanism, so they stay apart even
when their quoted code overlaps. A match must also be unambiguous (see
:func:`canonical_fingerprints`).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from neura.reviews.fingerprint import normalize_code, normalize_path

TITLE_WINDOW = 80
"""Max line gap between anchors for a restated-title match."""
CODE_WINDOW = 20
"""Max line gap between anchors for a same-code match (lines inserted above the anchor)."""
MIN_TITLE_WORDS = 4
MIN_CODE_CHARS = 12
MECHANISM_JACCARD = 0.5
TITLE_JACCARD = 0.6

_WORD = re.compile(r"[a-z0-9]+")
_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def _words(text: str | None) -> list[str]:
    return _WORD.findall((text or "").translate(_QUOTES).lower().replace("'", ""))


def normalize_title(title: str | None) -> str:
    """Lowercase words only: punctuation, quote style and spacing do not count."""
    return " ".join(_words(title))


def _jaccard(a: str | None, b: str | None) -> float:
    wa, wb = set(_words(a)), set(_words(b))
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


def _span(f: Mapping[str, Any]) -> tuple[int, int] | None:
    start = int(f.get("start_line") or 0)
    end = int(f.get("end_line") or start)
    return (start, end) if start > 0 and end >= start else None


def _within(new: tuple[int, int], old: tuple[int, int], window: int) -> bool:
    return new[0] <= old[1] + window and old[0] <= new[1] + window


def same_title(new: Mapping[str, Any], old: Mapping[str, Any]) -> bool:
    title = normalize_title(new.get("title"))
    return len(title.split()) >= MIN_TITLE_WORDS and title == normalize_title(old.get("title"))


def same_mechanism(new: Mapping[str, Any], old: Mapping[str, Any]) -> bool:
    """True when ``new`` is a re-review of the finding ``old`` (see the module docstring)."""
    if not new.get("path") or normalize_path(new["path"]) != normalize_path(old.get("path", "")):
        return False
    if new.get("side") != old.get("side"):
        return False
    ns, os = _span(new), _span(old)
    if ns is None or os is None:
        return False
    if same_title(new, old) and _within(ns, os, TITLE_WINDOW):
        return True
    if not new.get("taxonomy_class") or new["taxonomy_class"] != old.get("taxonomy_class"):
        return False
    if not _within(ns, os, CODE_WINDOW):
        return False
    nc = normalize_code(new.get("existing_code") or "")
    oc = normalize_code(old.get("existing_code") or "")
    if min(len(nc), len(oc)) < MIN_CODE_CHARS or not (nc in oc or oc in nc):
        return False
    return (
        _jaccard(new.get("mechanism_key"), old.get("mechanism_key")) >= MECHANISM_JACCARD
        or _jaccard(new.get("title"), old.get("title")) >= TITLE_JACCARD
    )


def _closest(new: Mapping[str, Any]) -> Any:
    """Sort key: shared code, then nearest anchor, then the earliest posted row."""
    nc = normalize_code(new.get("existing_code") or "")
    ns = _span(new) or (0, 0)

    def key(row: Mapping[str, Any]) -> tuple[bool, int, bool, float, str]:
        oc = normalize_code(row.get("existing_code") or "")
        shares = min(len(nc), len(oc)) >= MIN_CODE_CHARS and (nc in oc or oc in nc)
        os = _span(row) or (0, 0)
        gap = max(0, os[0] - ns[1], ns[0] - os[1])
        created = row.get("created_at")
        when = created.timestamp() if isinstance(created, datetime) else float("inf")
        return (
            not shares,
            gap,
            row.get("github_comment_id") is None,
            when,
            str(row["fingerprint"]),
        )

    return key


def _pick(new: Mapping[str, Any], matches: Sequence[Mapping[str, Any]]) -> str | None:
    """The one existing row ``new`` continues, or None when that is ambiguous.

    Several matches that all carry ``new``'s title are either earlier reposts of one finding
    (the failure this module repairs) or sibling findings that share a title, so the closest
    one wins: shared code first, then the nearest anchor, then the earliest posted row. Any
    other multiple match could be two distinct findings and stays unresolved.
    """
    if len(matches) == 1:
        return str(matches[0]["fingerprint"])
    titled = [m for m in matches if same_title(new, m)]
    if len(titled) != len(matches):
        titled = titled if len(titled) == 1 else []
    if not titled:
        return None
    return str(min(titled, key=_closest(new))["fingerprint"])


def canonical_fingerprints(
    incoming: Sequence[Mapping[str, Any]], existing: Sequence[Mapping[str, Any]]
) -> dict[str, str]:
    """Map each drifted incoming fingerprint to the existing row it continues.

    Exact identities reserve their existing row first, and two incoming findings that pick
    the same row both stay unmapped, so one run never folds two of its findings together.
    """
    known = {f["fingerprint"] for f in existing}
    reserved = {f["fingerprint"] for f in incoming if f["fingerprint"] in known}
    picks: dict[str, str] = {}
    for f in incoming:
        if f["fingerprint"] in known:
            continue
        matches = [
            old for old in existing if old["fingerprint"] not in reserved and same_mechanism(f, old)
        ]
        chosen = _pick(f, matches) if matches else None
        if chosen is not None:
            picks[f["fingerprint"]] = chosen
    counts = Counter(picks.values())
    return {new: old for new, old in picks.items() if counts[old] == 1}
