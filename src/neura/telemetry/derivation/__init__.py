"""Per-event derivation pipeline for the telemetry fact table (NEURA-647).

Pure, sync, dict-walking projection of a raw ``telemetry_events`` row
into a :class:`FactEvent` matching the ``telemetry_fact_events``
schema landed in migration ``002_fact_events``. No DB I/O, no async,
no external calls — see :mod:`neura.telemetry.derivation.event` for
the contract.

Re-exported as a flat surface so callers (the synchronous derivation
inside ``_insert_session_batch`` and the offline backfill script) can
import :class:`FactEvent` and :func:`derive` without traversing the
sub-module path.
"""

from __future__ import annotations

from neura.telemetry.derivation.event import (
    USAGE_FIELDS,
    FactEvent,
    TaxonomyEntry,
    UsageSeen,
    carry_usage_model,
    dedupe_usage,
    derive,
)

__all__ = [
    "USAGE_FIELDS",
    "FactEvent",
    "TaxonomyEntry",
    "UsageSeen",
    "carry_usage_model",
    "dedupe_usage",
    "derive",
]
