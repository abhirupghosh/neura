"""Compiled-truth regeneration policy."""

from __future__ import annotations

from typing import Any

COMPILED_TRUTH_REGEN_DEBOUNCE_SECONDS = 60

PHASE_1_COMPILED_TRUTH_REGEN_SOURCES = frozenset(
    {
        "teams",
        "outlook_calendar",
        "outlook_mailbox",
        "figma",
        "railway",
    }
)

COMPILED_TRUTH_REGEN_SOURCES = frozenset(
    {
        "slack",
        "linear",
        "github",
        "notion",
        *PHASE_1_COMPILED_TRUTH_REGEN_SOURCES,
    }
)


def compiled_truth_regen_metadata(source: str) -> dict[str, Any]:
    """Return the regen policy downstream enrichment workers must preserve."""
    enabled = source in COMPILED_TRUTH_REGEN_SOURCES
    return {
        "enabled": enabled,
        "source": source,
        "debounce_seconds": COMPILED_TRUTH_REGEN_DEBOUNCE_SECONDS if enabled else None,
    }
