"""Read-only repository over the Phase 5 fact tables (NEURA-651).

Backs the three new ``/api/telemetry/*`` endpoints:

* ``GET /parallelism`` — per-user-per-day overlap rollups, returns
  rows ordered ``day DESC``.
* ``GET /transitions`` — per-session adjacent-event edges, returns
  rows ordered ``occurred_at ASC`` so the UI can render a Gantt
  without re-sorting.
* ``GET /transitions/aggregated`` — group-by ``(from_node, to_node)``
  with COUNT, AVG(gap_seconds), and SUM of identical-repeat edges,
  scoped via a JOIN to ``telemetry_fact_events.user_id``.

Scope: ``list_parallelism`` and ``aggregate_transitions`` take
``user_id: str | None``. A string adds the user predicate; ``None``
means org-wide (no user predicate at all). Which of the two applies is
decided at the route layer by ``api_telemetry._resolve_read_scope``,
which only yields ``None`` after a server-side ``users.role ==
'admin'`` check. This repo does not re-derive scope.

Why a dedicated repo (vs. extending ``TelemetryAggregateRepository``):

* These tables are NOT continuous aggregates. The agg repo's
  ``time_bucket`` + ``SUM(...)`` reshape doesn't apply. Mixing the
  two would force every method to branch on "is this a CAGG or a
  regular table".
* The transitions table's user filter requires a JOIN to fact_events.
  Carrying that JOIN inside the agg repo (which is otherwise
  CAGG-only) would muddy the contract.
* Adding a new repo keeps the route + repo split clean — each
  ``api_telemetry.py`` getter (``_parallelism_repo`` /
  ``_transitions_repo``) resolves a single attribute on AppContext.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from neura.db.repositories.base import BaseRepository
from neura.db.repositories.telemetry_agg_repo import _drop_partial_leading_group


def _where_clause(where_parts: list[str]) -> str:
    """Render ``where_parts`` as a trailing-spaced WHERE clause, or ``""``.

    Org-wide reads (``user_id=None``) with no other filter leave the
    list empty; emitting a bare ``WHERE`` would be a syntax error and
    padding it with ``1=1`` would hide the empty case from review.
    """
    if not where_parts:
        return ""
    return f"WHERE {' AND '.join(where_parts)} "


class TelemetryParallelismRepository(BaseRepository):
    """Read API over ``telemetry_fact_parallelism`` + ``telemetry_fact_transitions``."""

    # ---------------------------------------------------------------------
    # Parallelism
    # ---------------------------------------------------------------------

    async def list_parallelism(
        self,
        *,
        user_id: str | None,
        from_day: date | None,
        to_day: date | None,
        limit: int,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Return ``(rows, truncated)`` for ``user_id`` in ``[from_day, to_day]``.

        Inclusive bounds — the daily grain is a date column, so the
        most natural read is a closed range. Returns rows ordered by
        ``day DESC`` (newest first) for the dashboard's default view.
        Both bounds are optional; an open bound means "no filter on
        that side". ``user_id=None`` is the org-wide scope: no user
        predicate, rows for every user.

        ``limit`` is mandatory and always emitted. Under ``user_id=None``
        the user predicate — the only bound this query used to have —
        is gone, so an unbounded read would be one row per (user, day)
        for all history. The route pairs it with a default day window;
        the LIMIT is the backstop that survives a caller who widens
        that window.

        Truncation contract — identical to
        :meth:`TelemetryAggregateRepository.query`, because the failure
        mode is identical. Org-wide cardinality is days × users (90d ×
        12 engineers already exceeds the default 1000), and the caller
        cannot tell a capped response from a complete one unless we say
        so. We read ``limit + 1`` rows, return ``truncated=True`` when
        the probe comes back, and drop the oldest day whole when the cut
        landed inside it — otherwise that day holds an arbitrary subset
        of its users and "top parallel days" would rank a partial day
        against complete ones.
        """
        where_parts: list[str] = []
        args: list[Any] = []
        if user_id is not None:
            where_parts.append("user_id = %s")
            args.append(user_id)
        if from_day is not None:
            where_parts.append("day >= %s")
            args.append(from_day)
        if to_day is not None:
            where_parts.append("day <= %s")
            args.append(to_day)

        sql = (
            "SELECT user_id, day, peak_concurrent_sessions, total_overlap_minutes, "
            "longest_overlap_minutes, sessions_with_overlap, sessions_total, "
            "computed_at "
            "FROM telemetry_fact_parallelism "
            f"{_where_clause(where_parts)}"
            # user_id is a no-op tiebreak on a self-scoped read (one
            # user) but keeps the org-wide read deterministic — and
            # therefore keeps *which* rows the LIMIT keeps deterministic.
            "ORDER BY day DESC, user_id ASC "
            "LIMIT %s"
        )
        args.append(limit + 1)
        rows = await self._execute(sql, tuple(args))
        truncated = len(rows) > limit
        if not truncated:
            return [dict(r) for r in rows], False
        kept = _drop_partial_leading_group(rows[:limit], rows[limit], "day")
        return [dict(r) for r in kept], True

    # ---------------------------------------------------------------------
    # Per-session transitions
    # ---------------------------------------------------------------------

    async def get_session_owner(self, session_id: str) -> str | None:
        """Return the ``user_id`` that owns ``session_id``, or None if absent.

        Used by the ``/transitions`` route to enforce "user must own
        the session". Reads from ``telemetry_sessions`` (the source-of-
        truth for session ownership) rather than ``fact_events`` so a
        session with zero fact rows yet still resolves to its owner.
        """
        sql = "SELECT user_id FROM telemetry_sessions WHERE id = %s"
        rows = await self._execute(sql, (session_id,))
        if not rows:
            return None
        return rows[0]["user_id"]

    async def list_transitions_for_session(
        self,
        *,
        session_id: str,
    ) -> list[dict[str, Any]]:
        """Return every transition row for ``session_id``, ``occurred_at ASC``."""
        sql = (
            "SELECT session_id, from_event_id, to_event_id, "
            "from_node_type, from_node, to_node_type, to_node, "
            "gap_seconds, is_identical_repeat, occurred_at "
            "FROM telemetry_fact_transitions "
            "WHERE session_id = %s "
            "ORDER BY occurred_at ASC, from_event_id ASC"
        )
        rows = await self._execute(sql, (session_id,))
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------------
    # Aggregated Markov view
    # ---------------------------------------------------------------------

    async def aggregate_transitions(
        self,
        *,
        user_id: str | None,
        from_node: str | None,
        to_node: str | None,
        from_ts: datetime | None,
        to_ts: datetime | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Group-by ``(from_node, to_node)`` with COUNT, AVG gap, and repeat-count.

        The user scope is applied via a JOIN to
        ``telemetry_fact_events`` on ``to_event_id = event_id`` so we
        only return edges whose target event belongs to the requested
        user. ``user_id=None`` is the org-wide scope — the JOIN stays
        (it is what makes the time filter meaningful) but the user
        predicate is dropped. (The source event is in the same session,
        which is in turn owned by the same user — joining on either
        side gives the same scope, but joining on the `to` side keeps
        the time filter and the user filter on the same row.)

        Returns rows ordered by ``count DESC`` (most-traversed edges
        first) with a hard ``limit`` cap so a pathological caller can't
        ask for "every edge ever".
        """
        where_parts: list[str] = []
        args: list[Any] = []
        if user_id is not None:
            where_parts.append("fe.user_id = %s")
            args.append(user_id)
        if from_node is not None:
            where_parts.append("t.from_node = %s")
            args.append(from_node)
        if to_node is not None:
            where_parts.append("t.to_node = %s")
            args.append(to_node)
        if from_ts is not None:
            where_parts.append("t.occurred_at >= %s")
            args.append(from_ts)
        if to_ts is not None:
            where_parts.append("t.occurred_at < %s")
            args.append(to_ts)

        # AVG returns numeric; cast to float at the SQL layer so the
        # Python side gets a primitive number, not a Decimal. The
        # repeat-count uses ``COUNT(*) FILTER`` so we don't have to do
        # a second pass.
        sql = (
            "SELECT t.from_node AS from_node, "
            "       t.to_node AS to_node, "
            "       COUNT(*)::int AS count, "
            "       (AVG(t.gap_seconds))::float AS mean_gap_seconds, "
            "       (COUNT(*) FILTER (WHERE t.is_identical_repeat = true))::int "
            "         AS identical_repeat_count "
            "FROM telemetry_fact_transitions t "
            "JOIN telemetry_fact_events fe "
            "  ON fe.event_id = t.to_event_id "
            f"{_where_clause(where_parts)}"
            "GROUP BY t.from_node, t.to_node "
            "ORDER BY count DESC, t.from_node ASC, t.to_node ASC "
            "LIMIT %s"
        )
        args.append(limit)
        rows = await self._execute(sql, tuple(args))
        return [dict(r) for r in rows]
