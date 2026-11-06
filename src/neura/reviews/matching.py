"""Conservative identity reconciliation for incremental findings, independent of judge labels."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from neura.reviews.fingerprint import normalize_code, normalize_path


def same_mechanism(new: Mapping[str, Any], old: Mapping[str, Any]) -> bool:
    if not new.get("taxonomy_class") or new["taxonomy_class"] != old.get("taxonomy_class"):
        return False
    if not new.get("path") or normalize_path(new["path"]) != normalize_path(old.get("path", "")):
        return False
    if new.get("side") != old.get("side"):
        return False
    ns, os = int(new.get("start_line") or 0), int(old.get("start_line") or 0)
    ne, oe = int(new.get("end_line") or ns), int(old.get("end_line") or os)
    if min(ns, os) <= 0 or ne < ns or oe < os or ns > oe + 5 or os > ne + 5:
        return False
    nc, oc = (
        normalize_code(new.get("existing_code") or ""),
        normalize_code(old.get("existing_code") or ""),
    )
    if min(len(nc), len(oc)) < 12 or not (nc in oc or oc in nc):
        return False
    nw = set(re.findall(r"[a-z0-9]+", (new.get("mechanism_key") or "").lower()))
    ow = set(re.findall(r"[a-z0-9]+", (old.get("mechanism_key") or "").lower()))
    return bool(nw and ow) and len(nw & ow) / len(nw | ow) >= 0.5


def canonical_fingerprints(
    incoming: Sequence[Mapping[str, Any]], existing: Sequence[Mapping[str, Any]]
) -> dict[str, str]:
    """Match only unique pairs; exact identities reserve their existing row first."""
    known = {f["fingerprint"] for f in existing}
    reserved = {f["fingerprint"] for f in incoming if f["fingerprint"] in known}
    candidates = {
        f["fingerprint"]: [
            old["fingerprint"]
            for old in existing
            if old["fingerprint"] not in reserved and same_mechanism(f, old)
        ]
        for f in incoming
        if f["fingerprint"] not in known
    }
    counts = Counter(fp for matches in candidates.values() for fp in matches)
    return {
        new: matches[0]
        for new, matches in candidates.items()
        if len(matches) == 1 and counts[matches[0]] == 1
    }
