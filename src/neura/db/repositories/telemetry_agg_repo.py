"""Read-only repository over the five telemetry continuous aggregates (NEURA-649).

The CAGGs (``agg_sessions_hourly`` / ``agg_tool_calls_hourly`` /
``agg_skill_invocations_hourly`` / ``agg_tokens_hourly`` /
``agg_failures_hourly``) materialise the hourly rollup; this repo
projects them onto the user-requested bucket grain (hour / day / week)
and applies the dimension filters from the request.

Why one repo for all five CAGGs.

* They share the (bucket, from, to, user_id, repo_name) filter
  envelope. One ``_apply_filters`` helper keeps every query consistent.
* Time-bucket roll-up is a pure SQL transform that doesn't depend on
  which CAGG you're reading from — ``time_bucket(:grain, bucket)`` is
  the same expression in all five queries.
* Each CAGG carries its own dimension columns (tool_name_canonical /
  skill_name+skill_source / gen_ai_request_model / nothing). The repo
  keeps the per-CAGG dimension list as a class attribute so the
  ``group_by`` collapse + dimension projection stay declarative.

Security: ``user_id`` filter is required for every query. The route
layer pulls ``user_id`` from ``request.state.user`` (per-user identity
required) and passes it down; this repo never trusts a caller-supplied
``user_id`` without that auth context.

Time-bucket caveat: ``time_bucket(INTERVAL '1 day', bucket)`` cannot
take a parameterised interval (it must be a literal). We resolve the
grain at the API layer by mapping the ``BucketGrain`` literal to one
of three pre-built SQL strings; ``user_id`` / ``repo_name`` /
timestamps still go through asyncpg parameter substitution as normal.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from neura.db.repositories.base import BaseRepository

# Map from the API's ``BucketGrain`` literal to the SQL interval literal
# we splice into ``time_bucket``. Kept as a constant so a typo doesn't
# silently produce a different bucket size — the lookup raises KeyError
# on anything unrecognised before SQL is ever assembled.
_BUCKET_INTERVAL: dict[str, str] = {
    "hour": "INTERVAL '1 hour'",
    "day": "INTERVAL '1 day'",
    "week": "INTERVAL '1 week'",
}


# Per-CAGG metadata. ``dimensions`` lists the columns that GROUP BY
# preserves at the natural (no group_by) rollup. ``metrics`` lists the
# integer / bigint columns the SELECT projects. The order of
# ``dimensions`` matches the migration's GROUP BY so the rollup SQL
# stays deterministic.
@dataclass(frozen=True)
class _CaggSpec:
    """Static metadata for one continuous aggregate."""

    name: str
    dimensions: tuple[str, ...]
    metrics: tuple[str, ...]


_CAGG_SPECS: dict[str, _CaggSpec] = {
    "sessions": _CaggSpec(
        name="agg_sessions_hourly",
        dimensions=("user_id", "repo_name"),
        metrics=("sessions", "distinct_users"),
    ),
    "tools": _CaggSpec(
        name="agg_tool_calls_hourly",
        dimensions=("user_id", "repo_name", "tool_name_canonical"),
        metrics=("tool_calls", "tool_errors"),
    ),
    "skills": _CaggSpec(
        name="agg_skill_invocations_hourly",
        dimensions=("user_id", "repo_name", "skill_name", "skill_source"),
        metrics=("invocations",),
    ),
    "tokens": _CaggSpec(
        name="agg_tokens_hourly",
        dimensions=("user_id", "repo_name", "gen_ai_request_model"),
        metrics=(
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_create_tokens",
        ),
    ),
    "failures": _CaggSpec(
        name="agg_failures_hourly",
        dimensions=("user_id", "repo_name"),
        metrics=("hook_blocks", "tool_denials", "interruptions", "tool_errors"),
    ),
}


# group_by literal → CAGG dimension column. ``user`` and ``repo`` are
# valid on every CAGG; ``tool`` / ``skill`` / ``model`` are only valid
# on the matching CAGG. ``none`` collapses every dimension (the SELECT
# projects only the bucket + summed metrics).
_GROUP_BY_COLUMN: dict[str, str] = {
    "user": "user_id",
    "repo": "repo_name",
    "tool": "tool_name_canonical",
    "skill": "skill_name",
    "model": "gen_ai_request_model",
}


CaggKind = Literal["sessions", "tools", "skills", "tokens", "failures"]
GroupByKey = Literal["user", "repo", "tool", "skill", "model", "none"]


class TelemetryAggregateRepository(BaseRepository):
    """Read-only repository over the five continuous aggregates.

    All queries are explicitly user-scoped — the route handler must
    pass the authenticated ``user_id`` even on the "everyone" case
    (callers can pass ``user_id=None`` only when the route handler has
    already enforced an org-admin scope, which the current Phase 4
    routes do not).
    """

    def kind_supports_group_by(self, kind: CaggKind, group_by: str | None) -> bool:
        """Return True if ``group_by`` is one of the CAGG's natural dimensions.

        Used by the route handler to 422 on an unsupported combination
        (e.g. ``group_by=tool`` on ``/agg/sessions``).
        """
        if group_by is None or group_by == "none":
            return True
        column = _GROUP_BY_COLUMN.get(group_by)
        if column is None:
            return False
        return column in _CAGG_SPECS[kind].dimensions

    def spec(self, kind: CaggKind) -> _CaggSpec:
        return _CAGG_SPECS[kind]

    async def query(
        self,
        *,
        kind: CaggKind,
        bucket: str,
        from_: datetime,
        to: datetime,
        user_id: str,
        repo_name: str | None,
        group_by: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Run the rollup query and return raw rows.

        Returns one dict per row with keys ``bucket`` + every dimension
        + every metric. The route handler is responsible for splitting
        dimensions vs. metrics into the :class:`AggBucketRow` envelope.

        Parameter shape (all ``%s`` for the asyncpg adapter):

        1. ``from_`` (timestamptz)
        2. ``to`` (timestamptz)
        3. ``user_id`` (text) — always bound; the CAGG always carries
           ``user_id`` so a per-user filter is always valid.
        4. ``repo_name`` (text or NULL) — when non-None we add an ``=
           %s`` clause; when None we add no clause so rows with
           ``repo_name IS NULL`` survive the filter.
        5. ``limit`` (int)
        """
        spec = self.spec(kind)
        interval = _BUCKET_INTERVAL[bucket]

        # Build the projected dimension columns. ``group_by=None`` →
        # all natural dimensions; ``group_by='none'`` → no dimensions
        # (collapse); ``group_by=<key>`` → just that one dimension.
        projected_dims: tuple[str, ...]
        if group_by is None:
            projected_dims = spec.dimensions
        elif group_by == "none":
            projected_dims = ()
        else:
            col = _GROUP_BY_COLUMN[group_by]
            projected_dims = (col,)

        # Metrics use SUM. For ``sessions`` / ``distinct_users`` the
        # SUM-of-CAGG-row is not strictly the same as a fresh
        # COUNT(DISTINCT …) over the underlying hypertable — it
        # over-counts users active across multiple hourly buckets. We
        # accept that approximation in exchange for the speed of
        # reading from a pre-rolled view; the dashboard labels this
        # column "active user-hours" instead of "distinct active
        # users" so the semantics stay honest.
        metric_select = ", ".join(f"SUM({m}) AS {m}" for m in spec.metrics)

        # SELECT list.
        select_parts: list[str] = [
            f"time_bucket({interval}, bucket) AS bucket",
            *projected_dims,
            metric_select,
        ]

        # GROUP BY list — always carries the rolled-up bucket; carries
        # every projected dimension (so ``group_by='none'`` collapses
        # to just the bucket).
        group_by_parts: list[str] = [
            f"time_bucket({interval}, bucket)",
            *projected_dims,
        ]

        # WHERE clause — time range + user + optional repo.
        where_parts: list[str] = [
            "bucket >= %s",
            "bucket < %s",
            "user_id = %s",
        ]
        args: list[Any] = [from_, to, user_id]
        if repo_name is not None:
            where_parts.append("repo_name = %s")
            args.append(repo_name)

        sql = (
            f"SELECT {', '.join(select_parts)} "
            f"FROM {spec.name} "
            f"WHERE {' AND '.join(where_parts)} "
            f"GROUP BY {', '.join(group_by_parts)} "
            f"ORDER BY bucket ASC "
            f"LIMIT %s"
        )
        args.append(limit)

        rows = await self._execute(sql, tuple(args))
        return [dict(r) for r in rows]
