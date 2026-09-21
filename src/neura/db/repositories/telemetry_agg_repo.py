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

Security: the ``user_id`` filter is *resolved by the route layer*, never
by this repo. ``api_telemetry._resolve_read_scope`` turns the requested
``scope`` (self / user / org) plus the caller's identity plus a
server-side ``users.role`` lookup into either a concrete user id or
``None`` (org-wide, no user predicate). This repo applies whatever it
is handed: a string adds a ``user_id = %s`` predicate, ``None`` omits
it. Passing ``None`` from a route that has not run that check is a
cross-user data leak — don't.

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
        metrics=(
            "hook_blocks",
            # Split out of ``hook_blocks`` by telemetry migration 014 —
            # a hook that warns without blocking is a different signal.
            "hook_non_blocking_errors",
            "tool_denials",
            "interruptions",
            "tool_errors",
        ),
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


def _drop_partial_leading_group(
    rows: list[Any],
    probe: Any,
    key: str,
) -> list[Any]:
    """Drop the trailing group of ``rows`` when the cut landed inside it.

    ``rows`` is the kept slice of a ``ORDER BY <key> DESC LIMIT n+1``
    read and ``probe`` is the ``n+1``-th row that proved the result was
    truncated. Both are ordered newest-first, so the *last* element of
    ``rows`` is the oldest surviving group.

    A ``LIMIT`` counts rows, but a chart bucket (or a parallelism day)
    is a *group* of rows — one per dimension value. When ``probe``
    shares its ``key`` with the last kept row, the cut fell in the
    middle of that group: some of its rows made the limit and the rest
    did not, so its totals are understated by an arbitrary, ordering-
    dependent amount. Returning it would make a truncation flag that
    promises "the oldest groups were dropped" false — the oldest
    *surviving* group is wrong too, which is worse, because nothing
    marks it.

    So it is removed whole. When the probe starts a new group the cut
    was already aligned and ``rows`` is returned unchanged.

    Shared by :meth:`TelemetryAggregateRepository.query` (``key="bucket"``)
    and ``TelemetryParallelismRepository.list_parallelism``
    (``key="day"``) so the two read paths truncate identically.
    """
    if not rows:
        return rows
    boundary = probe[key]
    if rows[-1][key] != boundary:
        return rows
    return [r for r in rows if r[key] != boundary]


class TelemetryAggregateRepository(BaseRepository):
    """Read-only repository over the five continuous aggregates.

    Queries are user-scoped when the route handler hands down a
    ``user_id`` and org-wide when it hands down ``None``. Which of the
    two happens is decided entirely at the route layer by
    ``api_telemetry._resolve_read_scope``, which only yields ``None``
    after a server-side ``users.role == 'admin'`` check. The repo does
    not re-derive scope.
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
        user_id: str | None,
        repo_name: str | None,
        group_by: str | None,
        limit: int,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Run the rollup query and return ``(rows, truncated)``.

        Rows are one dict each with keys ``bucket`` + every dimension
        + every metric, ordered ``bucket`` ASC. The route handler is
        responsible for splitting dimensions vs. metrics into the
        :class:`AggBucketRow` envelope.

        Truncation contract. Row cardinality is buckets × dimensions,
        and ``scope=org`` multiplies the dimension side by the number
        of users, so ``limit`` is reachable on an ordinary org read.
        Two things follow:

        * The SQL orders ``bucket DESC`` and we reverse in Python, so
          the rows that fall off the end are the **oldest**. Ordering
          ASC in SQL silently amputated the right-hand edge of every
          chart — the newest buckets — which reads as "activity
          stopped" rather than "we sent you a prefix".
        * We ask for ``limit + 1`` rows and return ``truncated=True``
          when the extra one comes back, so the caller can say so out
          loud instead of letting a short response pass for a complete
          one. The extra row is dropped before returning: the caller
          still gets at most ``limit`` rows.
        * The cut is then aligned to a **bucket boundary**. ``LIMIT``
          counts rows, not buckets, and row cardinality is buckets ×
          dimensions, so on any ``group_by`` with more than one
          dimension value the cut lands *inside* a bucket: that
          bucket comes back holding an arbitrary subset of its
          dimension rows and its totals are silently understated.
          ``truncated=True`` would then mean "older buckets are
          missing" while the oldest surviving bucket was also a lie.
          :func:`_drop_partial_leading_group` removes it whole, so
          every bucket we return is complete and ``truncated`` means
          exactly one thing: the series starts later than you asked.
          A ``limit`` smaller than a single bucket's dimension count
          therefore returns zero rows with ``truncated=True`` — an
          empty honest answer rather than a populated dishonest one.

        Parameter shape (all ``%s`` for the asyncpg adapter):

        1. ``from_`` (timestamptz)
        2. ``to`` (timestamptz)
        3. ``user_id`` (text) — bound only when non-None. ``None``
           means the route layer resolved an org-wide scope
           (``scope=org`` + admin), so no ``user_id`` predicate is
           emitted at all and rows for every user survive.
        4. ``repo_name`` (text or NULL) — when non-None we add an ``=
           %s`` clause; when None we add no clause so rows with
           ``repo_name IS NULL`` survive the filter.
        5. ``limit + 1`` (int) — the probe row, see above.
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

        # WHERE clause — time range + optional user + optional repo.
        # ``user_id is None`` is the org-wide scope: omit the predicate
        # rather than binding NULL (``user_id = NULL`` matches nothing).
        where_parts: list[str] = [
            "bucket >= %s",
            "bucket < %s",
        ]
        args: list[Any] = [from_, to]
        if user_id is not None:
            where_parts.append("user_id = %s")
            args.append(user_id)
        if repo_name is not None:
            where_parts.append("repo_name = %s")
            args.append(repo_name)

        sql = (
            f"SELECT {', '.join(select_parts)} "
            f"FROM {spec.name} "
            f"WHERE {' AND '.join(where_parts)} "
            f"GROUP BY {', '.join(group_by_parts)} "
            # DESC + reverse-in-Python: truncation must cost the oldest
            # buckets, never the newest ones. See the docstring.
            f"ORDER BY bucket DESC "
            f"LIMIT %s"
        )
        args.append(limit + 1)

        rows = await self._execute(sql, tuple(args))
        truncated = len(rows) > limit
        if not truncated:
            return [dict(r) for r in reversed(rows)], False
        # ``rows[limit]`` is the probe. Align the cut to a whole bucket
        # so no returned bucket is a partial sum — see the docstring.
        kept = _drop_partial_leading_group(rows[:limit], rows[limit], "bucket")
        return [dict(r) for r in reversed(kept)], True

    # ------------------------------------------------------------------
    # Phase 7 health snapshot (NEURA-653)
    # ------------------------------------------------------------------

    async def get_substrate_health(self) -> dict[str, Any]:
        """Return a single snapshot of the analytics substrate's freshness.

        Backs ``GET /api/telemetry/health``. Reads, in order, against the
        same Timescale instance the analytics endpoints already hit:

        1. Row counts for the four primitive tables we own
           (``telemetry_events``, ``telemetry_fact_events``,
           ``telemetry_fact_sessions``, ``telemetry_fact_parallelism``,
           ``telemetry_fact_transitions``).
        2. Derivation lag — ``now() - max(ingested_at)`` on
           ``telemetry_fact_events``. Drives the alarm "the derivation
           pipeline has stopped advancing".
        3. Derivation gap — count of raw ``telemetry_events`` rows that
           do not yet have a matching ``telemetry_fact_events`` row by
           ``source_event_id``. A non-zero value is the NEURA-647
           backfill-script signal.
        4. Per-CAGG ``latest_bucket`` + lag in minutes. Read straight
           off the materialised view; if Timescale's continuous-
           aggregate refresh policy stalls, this lag grows monotonically.

        Returns a flat dict the route handler shapes into the response
        model. Counts are cast to ``int``; timestamps stay
        ``datetime``. Missing CAGGs return ``{latest_bucket: None,
        lag_minutes: None}``.

        Single round-trip-per-query: each statement is cheap (``count(*)``
        on a hypertable is O(chunks), ``max()`` is O(1) via index, the
        CAGG ``max()`` is O(1) too). Total wall-time stays sub-second
        even at hundreds of millions of rows.
        """
        # Raw + derived row counts. ``count(*)`` on a Timescale
        # hypertable uses the chunk catalog so it's bounded by chunk
        # count, not row count — fine for a /health probe.
        counts_rows = await self._execute(
            "SELECT "
            "  (SELECT count(*) FROM telemetry_events) AS events_count, "
            "  (SELECT count(*) FROM telemetry_fact_events) AS fact_events_count, "
            "  (SELECT count(*) FROM telemetry_fact_sessions) "
            "    AS fact_sessions_count, "
            "  (SELECT count(*) FROM telemetry_fact_parallelism) "
            "    AS fact_parallelism_count, "
            "  (SELECT count(*) FROM telemetry_fact_transitions) "
            "    AS fact_transitions_count"
        )
        counts_row = counts_rows[0] if counts_rows else {}

        # Derivation lag (seconds since the last derived row landed).
        # ``EXTRACT(EPOCH FROM …)`` returns a numeric; cast to double so
        # the JSON serializer stays float-clean.
        lag_rows = await self._execute(
            "SELECT "
            "  EXTRACT(EPOCH FROM (now() - max(ingested_at)))::float8 "
            "    AS derivation_lag_seconds, "
            "  max(ingested_at) AS last_fact_ingested_at "
            "FROM telemetry_fact_events"
        )
        lag_row = lag_rows[0] if lag_rows else {}

        # Derivation gap — raw rows without a paired fact row by
        # ``source_event_id``. LEFT JOIN keeps it index-friendly; the
        # WHERE filter limits the scan to the trailing 24h so a
        # pathological pre-Phase-2 backlog doesn't dominate the count.
        # ADR-0023 Decision 3: the raw insert always wins; the backfill
        # script catches up anything older.
        gap_rows = await self._execute(
            "SELECT count(*)::bigint AS derivation_gap_count "
            "FROM telemetry_events e "
            "LEFT JOIN telemetry_fact_events f ON f.source_event_id = e.id "
            "WHERE e.occurred_at >= now() - INTERVAL '24 hours' "
            "  AND f.source_event_id IS NULL"
        )
        gap_row = gap_rows[0] if gap_rows else {}

        # Per-CAGG latest bucket + lag. The route handler walks
        # ``_CAGG_SPECS`` to build the per-CAGG dict so a future CAGG
        # addition lands here without a code change.
        caggs: dict[str, dict[str, Any]] = {}
        for spec in _CAGG_SPECS.values():
            cagg_rows = await self._execute(
                f"SELECT max(bucket) AS latest_bucket, "  # noqa: S608
                "       EXTRACT(EPOCH FROM (now() - max(bucket)))::float8 / 60.0 "
                "         AS lag_minutes "
                f"FROM {spec.name}"
            )
            cagg_row = cagg_rows[0] if cagg_rows else {}
            caggs[spec.name] = {
                "latest_bucket": cagg_row.get("latest_bucket"),
                "lag_minutes": (
                    float(cagg_row["lag_minutes"])
                    if cagg_row.get("lag_minutes") is not None
                    else None
                ),
            }

        return {
            "events_count": int(counts_row.get("events_count") or 0),
            "fact_events_count": int(counts_row.get("fact_events_count") or 0),
            "fact_sessions_count": int(counts_row.get("fact_sessions_count") or 0),
            "fact_parallelism_count": int(counts_row.get("fact_parallelism_count") or 0),
            "fact_transitions_count": int(counts_row.get("fact_transitions_count") or 0),
            "derivation_lag_seconds": (
                float(lag_row["derivation_lag_seconds"])
                if lag_row.get("derivation_lag_seconds") is not None
                else None
            ),
            "last_fact_ingested_at": lag_row.get("last_fact_ingested_at"),
            "derivation_gap_count": int(gap_row.get("derivation_gap_count") or 0),
            "caggs": caggs,
        }
