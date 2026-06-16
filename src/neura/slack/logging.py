"""Slack logging helpers for metadata-only observability."""

from __future__ import annotations

import hashlib


def content_log_fields(value: object, *, prefix: str = "message") -> dict[str, int | str | None]:
    """Return length and fingerprint fields without exposing the source content."""
    text = str(value or "")
    return {
        f"{prefix}_length": len(text),
        f"{prefix}_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None,
    }
