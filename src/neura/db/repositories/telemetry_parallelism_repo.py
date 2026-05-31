"""Read-only repository over the Phase 5 fact tables (NEURA-651).

Backs the three new ``/api/telemetry/*`` endpoints:

* ``GET /parallelism`` — per-user-per-day overlap rollups, returns
  rows ordered ``day DESC``.
* ``GET /transitions`` — per-session adjacent-event edges, returns
  rows ordered ``occurred_at ASC`` so the UI can render a Gantt
  without re-sorting.
* ``GET /transitions/aggregated`` — group-by ``(from_node, to_node)``
  with COUNT, AVG(gap_seconds), and SUM of identical-repeat edges,
  filtered to the authenticated user via a JOIN to
  ``telemetry_fact_events.user_id``.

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


class TelemetryParallelismRepository(BaseRepository):
    """Read API over ``telemetry_fact_parallelism`` + ``telemetry_fact_transitions``."""

    # ---------------------------------------------------------------------
    # Parallelism
    # ---------------------------------------------------------------------

    async def list_parallelism(
        self,
        *,
        user_id: str,
        from_day: date | None,
        to_day: date | None,
    ) -> list[dict[str, Any]]:
        """Return parallelism rows for ``user_id`` in ``[from_day, to_day]``.

        Inclusive bounds — the daily grain is a date column, so the
        most natural read is a closed range. Returns rows ordered by
        ``day DESC`` (newest first) for the dashboard's default view.
        Both bounds are optional; an open bound means "no filter on
        that side".
        """
        where_parts = ["user_id = %s"]
        args: list[Any] = [user_id]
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
            f"WHERE {' AND '.join(where_parts)} "
            "ORDER BY day DESC"
        )
        rows = await self._execute(sql, tuple(args))
        return [dict(r) for r in rows]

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
        user_id: str,
        from_node: str | None,
        to_node: str | None,
        from_ts: datetime | None,
        to_ts: datetime | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Group-by ``(from_node, to_node)`` with COUNT, AVG gap, and repeat-count.

        The user scope is enforced via a JOIN to
        ``telemetry_fact_events`` on ``to_event_id = event_id`` so we
        only return edges whose target event belongs to the
        authenticated user. (The source event is in the same session,
        which is in turn owned by the same user — joining on either
        side gives the same scope, but joining on the `to` side keeps
        the time filter and the user filter on the same row.)

        Returns rows ordered by ``count DESC`` (most-traversed edges
        first) with a hard ``limit`` cap so a pathological caller can't
        ask for "every edge ever".
        """
        where_parts = ["fe.user_id = %s"]
        args: list[Any] = [user_id]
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
            f"WHERE {' AND '.join(where_parts)} "
            "GROUP BY t.from_node, t.to_node "
            "ORDER BY count DESC, t.from_node ASC, t.to_node ASC "
            "LIMIT %s"
        )
        args.append(limit)
        rows = await self._execute(sql, tuple(args))
        return [dict(r) for r in rows]
