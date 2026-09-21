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

# Read scope literal — who the returned rows are allowed to be about.
#
# * ``self`` (default) — the authenticated user's own rows. Needs no
#   role. A ``user_id`` other than the caller's is a 403, never a
#   silent downgrade to self.
# * ``user`` — one named user's rows, via a required ``user_id``. Free
#   when it is the caller's own id; otherwise org-admin only.
# * ``org`` — every user's rows (no ``user_id`` predicate at all).
#   Org-admin only, and ``user_id`` must be absent.
#
# The admin role is resolved server-side from ``users.role`` (see
# ``api_telemetry._is_org_admin``), never from the unsigned
# ``X-User-Role`` proxy header.
ReadScope = Literal["self", "user", "org"]


class TelemetryCapabilities(BaseModel):
    """Answer to ``GET /api/telemetry/capabilities``.

    Tells the caller which read scopes it is allowed to ask for, so
    the UI stops guessing. Without it the dashboard presets assert
    ``scope=org`` unconditionally and render a flat-zero ghost line
    for every non-admin.

    ``can_read_org`` is deliberately a separate field from
    ``is_admin`` even though the two always agree today: the first is
    the *policy* answer a client should branch on, the second is the
    *role* fact. A future "admins, but not org-wide reads" policy is
    then a server-side change, not a client rev.
    """

    user_id: str
    is_admin: bool
    can_read_org: bool
    # Echoed so a client never has to hardcode the safe default.
    default_scope: Literal["self"] = "self"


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
    scope: ReadScope = Field(
        default="self",
        description=(
            "Who the rows are about. ``self`` (default) is the "
            "authenticated user. ``user`` reads one ``user_id`` "
            "(org-admin unless it is the caller's own). ``org`` reads "
            "every user and requires an org-admin role plus an absent "
            "``user_id``. A cross-user read without the role is 403, "
            "never a silent fall back to ``self``."
        ),
    )
    user_id: str | None = Field(
        default=None,
        description=(
            "The user whose rows to read. Required with "
            "``scope=user``; rejected with ``scope=org``; must equal "
            "the caller under ``scope=self``."
        ),
    )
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

    ``rows`` are ordered ``bucket`` ascending. When ``truncated`` is
    true the *oldest* buckets were dropped to fit ``limit`` (the SQL
    sorts descending and the repo reverses), so the series starts
    later than the requested window — it never ends early.
    """

    rows: list[AggBucketRow]
    bucket: BucketGrain
    from_: datetime = Field(alias="from")
    to: datetime
    total_buckets: int
    total_dimensions: int
    # True when the query hit ``limit`` and older buckets were
    # dropped. ``scope=org`` multiplies row cardinality by the number
    # of users, so the 1000-row default is reachable on an ordinary
    # org read; without this flag a short response is indistinguishable
    # from a complete one. Defaulted, so a client that predates it
    # still deserialises.
    truncated: bool = False

    model_config = ConfigDict(populate_by_name=True)


# ---------------------------------------------------------------------------
# Batch envelope (NEURA-655)
# ---------------------------------------------------------------------------
#
# ``POST /api/telemetry/agg/batch`` lets a preset fan multiple telemetry
# queries out in one round trip instead of N sequential SWR hooks. The
# request is a list of (primitive, params) sub-queries; the response is
# a parallel list of (response | error) items in the *same order*.
#
# Per-item error isolation: a single sub-query failing (invalid params,
# 404 session, etc.) doesn't fail the whole batch — only the auth /
# shared-state setup can do that, because there's nothing useful to
# return without an authenticated user. This mirrors GraphQL's
# "partial-success" envelope: the dispatcher catches each sub-query's
# exception and slots an ``{error: {code, message}}`` into the matching
# response position.
#
# MAX_BATCH=10 enforced by Pydantic ``max_length=10`` on
# :class:`BatchAggRequest.queries`. Exceeding it returns 422 (Pydantic
# validation error), not 413 — the batch ceiling is a contract
# violation, not a "request entity too large" payload-size concern.
#
# ``primitive`` mirrors the GET endpoints already shipping under
# ``/api/telemetry/agg/*`` plus the NEURA-651 parallelism / transitions
# endpoints. ``params`` is loose ``dict[str, Any]`` here — the
# dispatcher validates it against the matching per-primitive schema
# (via Pydantic ``model_validate``) at dispatch time. Validating up
# front would require a discriminated union, which adds two layers of
# Pydantic indirection for no gain over the per-item error envelope.


BatchPrimitive = Literal[
    "sessions",
    "tools",
    "skills",
    "tokens",
    "failures",
    "parallelism",
    "transitions",
    "transitions_aggregated",
]


# Cap chosen to match the largest preset's fan-out (per-engineer
# coaching: sessions + tools + org-tools + parallelism + transitions =
# 5 queries) with headroom. Going past 10 sub-queries from one preset
# is the cue to redesign the preset, not raise the cap.
MAX_BATCH_QUERIES = 10


class BatchAggQuery(BaseModel):
    """One sub-query in a batch request.

    ``params`` is intentionally untyped at the envelope level — the
    dispatcher routes ``primitive`` to a handler-specific Pydantic
    schema and revalidates ``params`` against it. A discriminated union
    here would require a per-primitive schema duplication that buys no
    additional safety over the per-item error envelope.
    """

    primitive: BatchPrimitive
    params: dict[str, Any] = Field(default_factory=dict)


class BatchAggRequest(BaseModel):
    """Batch envelope for ``POST /api/telemetry/agg/batch``."""

    queries: list[BatchAggQuery] = Field(..., min_length=1, max_length=MAX_BATCH_QUERIES)


class BatchAggError(BaseModel):
    """Per-item failure surface.

    ``code`` is a short machine-readable string (``invalid_params`` /
    ``not_found`` / ``unsupported`` / ``internal``); ``message`` is a
    human-readable detail.
    """

    code: str
    message: str


class BatchAggResponseItem(BaseModel):
    """One slot in the batch response.

    Exactly one of ``response`` / ``error`` is set on a successful
    return. ``primitive`` echoes the request's primitive for ergonomic
    client-side dispatch (``selectFromBatch`` doesn't need it but
    debugging traces do).
    """

    primitive: BatchPrimitive
    response: Any | None = None
    error: BatchAggError | None = None


class BatchAggResponse(BaseModel):
    """Top-level response — one item per input query, in input order."""

    responses: list[BatchAggResponseItem]
