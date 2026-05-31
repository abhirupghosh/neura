"""Pydantic schemas for the ``/api/telemetry/agg/*`` endpoints (NEURA-649).

The five aggregate endpoints (sessions / tools / skills / tokens /
failures) all share one query-parameter envelope (:class:`AggQuery`)
and one response envelope (:class:`AggResponse`). The per-CAGG row
shape is the open-ended ``dict[str, Any]`` payload inside
:class:`AggBucketRow` — each CAGG carries a different set of
dimension + metric columns, but the envelope around them is constant.

Why an open-ended row payload instead of one Pydantic class per CAGG.

* The frontend already groups the five endpoints into one
  ``useAgg(kind, query)`` hook; treating the rows as ``Record<string,
  unknown>`` on the TS side keeps that hook generic without a
  discriminated union per CAGG.
* Adding a metric column to a CAGG (Phase 5 will likely add
  ``unique_files_touched`` to sessions) becomes a one-line migration
  edit + frontend column add — no schema rev to the Python contract.
* The envelope (``rows`` / ``bucket`` / ``from_`` / ``to_`` /
  ``total_buckets`` / ``total_dimensions``) is what callers need for
  pagination + chart axis setup. The per-row shape is opaque from the
  envelope's POV.

Type-narrowing on the TS side happens via the `kind` literal on the
URL — if you call ``/api/telemetry/agg/tokens`` you know which columns
to expect. That contract is documented in the route handler
docstrings; codifying it here as five Pydantic classes adds churn
without adding safety.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# Bucket grain literal — what the user asked for, projected onto the
# hour-grained CAGG via a second-pass ``time_bucket``. ``hour`` is a
# pass-through (no rollup, raw CAGG row); ``day`` and ``week`` are
# computed at query time. Anything finer than ``hour`` would need a
# different CAGG (sub-hour rollups aren't useful for the dashboards we
# ship in Phase 5).
BucketGrain = Literal["hour", "day", "week"]

# group_by literal — the dimension column the rollup pivots on.
# ``none`` collapses every dimension into a single bucket per time
# slot. ``user`` / ``repo`` are common to all five CAGGs; ``tool`` /
# ``skill`` / ``model`` are only meaningful on the CAGG that carries
# the matching column (tools / skills / tokens). The route handler
# validates the (kind, group_by) pair and 422s on a mismatch.
GroupByKey = Literal["user", "repo", "tool", "skill", "model", "none"]


class AggQuery(BaseModel):
    """Shared query-parameter envelope for ``GET /api/telemetry/agg/*``.

    All five endpoints accept the same parameters. Defaults are tuned
    for the "show me the last week" dashboard query: 7d window,
    ``day`` rollup, no group-by collapse.
    """

    bucket: BucketGrain = Field(
        default="day",
        description="Output bucket grain. Rolls the underlying hourly CAGG up to day or week.",
    )
    from_: datetime | None = Field(
        default=None,
        alias="from",
        description="Lower bound (inclusive) on ``bucket``. Defaults to ``to - 7d``.",
    )
    to: datetime | None = Field(
        default=None,
        description="Upper bound (exclusive) on ``bucket``. Defaults to ``now``.",
    )
    user_id: str | None = Field(default=None)
    repo_name: str | None = Field(default=None)
    group_by: GroupByKey | None = Field(
        default=None,
        description=(
            "Optional pivot dimension. ``none`` collapses every "
            "dimension column into one row per bucket; null preserves "
            "the CAGG's natural group key set."
        ),
    )
    limit: int = Field(default=1000, ge=1, le=10000)

    # ``populate_by_name=True`` so the ``from`` query-string alias
    # works even when FastAPI binds the field by attribute name.
    # ``str_strip_whitespace`` keeps trailing-newline copy-paste DSNs
    # from sneaking into ``user_id`` / ``repo_name`` filters.
    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)


class AggBucketRow(BaseModel):
    """One CAGG row after roll-up + filter pass.

    The dimension columns vary per CAGG, so they live in
    ``dimensions``; the metric columns (integer counters, token sums)
    live in ``metrics``. ``bucket`` is the time slot the row covers.

    Putting dimensions / metrics on separate keys keeps the TS side's
    chart code generic — series are constructed from ``metrics`` and
    legend / facet keys from ``dimensions``, instead of teaching the
    chart what "tool_name_canonical" means vs "tool_calls".
    """

    bucket: datetime
    dimensions: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, int | float] = Field(default_factory=dict)


class AggResponse(BaseModel):
    """Envelope returned by every ``/api/telemetry/agg/*`` endpoint.

    ``total_buckets`` / ``total_dimensions`` are cheap O(rows) counts
    server-side — useful for dashboards that want to size a viewport
    before fetching another page.
    """

    rows: list[AggBucketRow]
    bucket: BucketGrain
    from_: datetime = Field(alias="from")
    to: datetime
    total_buckets: int
    total_dimensions: int

    model_config = ConfigDict(populate_by_name=True)
