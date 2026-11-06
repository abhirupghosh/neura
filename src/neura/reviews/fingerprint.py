"""Finding fingerprints, ported from ``neura_review.schema.fingerprint`` (recipe v1).

A fingerprint names "the same finding" across pushes: it hashes the taxonomy
class, the normalized anchor path, the anchor code with all whitespace removed,
and the normalized mechanism key. Line numbers, side, wording, severity and
confidence are excluded, so a finding that moves or is reworded keeps its row in
``review_findings``. Neura recomputes it on ingest so a producer cannot attach a
finding to another finding's history by sending a mismatched fingerprint.

Keep this byte-compatible with neura-review. ``tests/reviews`` pins known
vectors; the vendored ``VENDOR.json`` records which recipe version this is.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any

FINGERPRINT_VERSION = "v1"
FINGERPRINT_LENGTH = 16

_WHITESPACE = re.compile(r"\s+")
_NON_SLUG = re.compile(r"[^a-z0-9]+")


def normalize_code(code: str) -> str:
    """Remove every whitespace character."""
    return _WHITESPACE.sub("", code)


def normalize_path(path: str) -> str:
    """Forward slashes, no leading ``./`` or ``/``, no repeated slashes."""
    p = path.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    p = p.lstrip("/")
    return re.sub(r"/{2,}", "/", p)


def normalize_mechanism(key: str) -> str:
    """Lowercase kebab-case."""
    return _NON_SLUG.sub("-", key.lower()).strip("-")


def compute_fingerprint(
    *, taxonomy_class: str, path: str, existing_code: str, mechanism_key: str
) -> str:
    parts = (
        FINGERPRINT_VERSION,
        taxonomy_class.strip(),
        normalize_path(path),
        normalize_code(existing_code),
        normalize_mechanism(mechanism_key),
    )
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:FINGERPRINT_LENGTH]


def fingerprint(finding: Mapping[str, Any]) -> str:
    """Fingerprint of a canonical finding dict."""
    anchor = finding["anchor"]
    return compute_fingerprint(
        taxonomy_class=finding["taxonomy_class"],
        path=anchor["path"],
        existing_code=anchor.get("existing_code") or "",
        mechanism_key=finding["mechanism_key"],
    )
