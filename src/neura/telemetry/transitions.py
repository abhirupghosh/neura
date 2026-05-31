"""Per-session adjacent-event transitions (NEURA-651, ADR-0023 Decision 7).

One :func:`compute_session_transitions` call per session walks
``telemetry_fact_events`` in ``(seq, occurred_at)`` order and emits a
:class:`TransitionRow` per consecutive (prev, curr) pair. Re-derivation
is per-session-atomic: the cron driver DELETEs every row in
``telemetry_fact_transitions`` for the session_id and INSERTs the
fresh batch in the same transaction.

Why per-session full-rebuild instead of incremental tail-append:

* The transition row set is a function of the FULL event stream of the
  session — a new event landing rewrites the (last, new) edge that
  previously had no successor. An incremental "append the last edge"
  path would have to UPDATE the existing "trailing" row (or remember
  which row was trailing). The full rebuild is simpler and costs O(N)
  per session per night, which at typical 50-500 events/session is
  trivial.
* The PK ``(from_event_id, to_event_id)`` makes DELETE-then-INSERT
  idempotent under concurrent re-runs: two concurrent rebuilds will
  conflict on the PK insertion, not silently double-insert.

Node-type precedence (Decision 7):

For each event, we derive a ``(node_type, node)`` label using this
fixed priority:

1. ``skill`` — if ``skill_source IS NOT NULL`` and ``skill_name IS NOT NULL``,
   the node is the skill name. Skills sit *above* tool calls in the
   user-intent hierarchy ("/plan" is a skill that probably issues
   several tool calls underneath; we want the higher-level node in the
   transition graph).
2. ``tool`` — if ``tool_name_canonical IS NOT NULL``, the node is the
   canonical tool name. This is the most common case: an
   ``assistant_message`` that issues a tool_call lights up here.
3. ``event_type`` — fallback for everything else (user_message,
   system_message, plan_update, etc.).

The from-event's labels and the to-event's labels are computed
independently — a skill→tool transition is real (skill closed, tool
fires immediately after). We do NOT collapse same-skill repeats into a
single node; that's a presentation-layer decision.

``is_identical_repeat`` (the stuck-loop signal):

True iff BOTH events are tool calls AND they share the same
``(tool_name_canonical, tool_call_input_hash)`` AND both fields are
non-null on both sides. The same-tool-different-input case is False
(different work). The same-input-but-skill-not-tool case is False
(the skill might wrap different downstream work). Stuck-loop
detection in :mod:`neura.telemetry.session_shape` uses a different
3-consecutive rule; here we just expose the per-edge boolean so the
UI can highlight runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import asyncpg

NodeType = Literal["tool", "skill", "event_type"]


@dataclass(frozen=True)
class TransitionRow:
    """One row of ``telemetry_fact_transitions``.

    Returned in ``occurred_at ASC`` order by
    :func:`compute_session_transitions` so the cron driver can stream
    them straight into the INSERT.
    """

    session_id: str
    from_event_id: str
    to_event_id: str
    from_node_type: NodeType
    from_node: str
    to_node_type: NodeType
    to_node: str
    gap_seconds: int
    is_identical_repeat: bool
    occurred_at: datetime


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _resolve_node(
    *,
    skill_name: str | None,
    skill_source: str | None,
    tool_name_canonical: str | None,
    event_type: str,
) -> tuple[NodeType, str]:
    """Apply the (skill → tool → event_type) precedence and return the (type, name) pair.

    Pure function — tested in isolation by
    ``tests/test_telemetry_transitions.py::test_node_precedence_*``.
    """
    if skill_name is not None and skill_source is not None:
        return ("skill", skill_name)
    if tool_name_canonical is not None:
        return ("tool", tool_name_canonical)
    return ("event_type", event_type)


def _is_identical_repeat(prev: dict, curr: dict) -> bool:
    """Return True iff prev + curr are two tool calls with byte-identical args.

    Pure function — exposed for tests. Both sides must have
    ``tool_name_canonical`` AND ``tool_call_input_hash`` set, and the
    pair must match on both. Anything else returns False.
    """
    prev_tool = prev.get("tool_name_canonical")
    curr_tool = curr.get("tool_name_canonical")
    if prev_tool is None or curr_tool is None or prev_tool != curr_tool:
        return False
    prev_hash = prev.get("tool_call_input_hash")
    curr_hash = curr.get("tool_call_input_hash")
    if prev_hash is None or curr_hash is None:
        return False
    return prev_hash == curr_hash


# ---------------------------------------------------------------------------
# SQL
# ---------------------------------------------------------------------------


# Pull the per-event fields we need to derive the transition row.
# Ordered by source-event sequence so the in-Python walk emits one
# (prev, curr) pair per adjacent row. We order by ``occurred_at`` then
# fall back to ``ingested_at`` as a tiebreaker for events that share a
# timestamp (the daemon batches at second precision and several tool
# results inside one assistant turn often land at the same second).
_SELECT_EVENTS_SQL = """
SELECT
    fe.event_id::text          AS event_id,
    fe.event_type              AS event_type,
    fe.occurred_at             AS occurred_at,
    fe.ingested_at             AS ingested_at,
    fe.tool_name_canonical     AS tool_name_canonical,
    fe.tool_call_input_hash    AS tool_call_input_hash,
    fe.skill_name              AS skill_name,
    fe.skill_source            AS skill_source
FROM telemetry_fact_events fe
WHERE fe.session_id = $1
ORDER BY fe.occurred_at ASC, fe.ingested_at ASC, fe.event_id ASC
"""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def compute_session_transitions(
    conn: asyncpg.Connection,
    session_id: str,
) -> list[TransitionRow]:
    """Walk the session's fact events and emit one row per adjacent pair.

    Returns an empty list when the session has zero or one event
    (no adjacent pair to emit).
    """
    rows = await conn.fetch(_SELECT_EVENTS_SQL, session_id)
    if len(rows) < 2:
        return []

    transitions: list[TransitionRow] = []
    prev = rows[0]
    for curr in rows[1:]:
        from_type, from_name = _resolve_node(
            skill_name=prev["skill_name"],
            skill_source=prev["skill_source"],
            tool_name_canonical=prev["tool_name_canonical"],
            event_type=prev["event_type"],
        )
        to_type, to_name = _resolve_node(
            skill_name=curr["skill_name"],
            skill_source=curr["skill_source"],
            tool_name_canonical=curr["tool_name_canonical"],
            event_type=curr["event_type"],
        )

        gap = (curr["occurred_at"] - prev["occurred_at"]).total_seconds()
        # Clamp negative gaps to 0 — a same-second pair where the
        # ingested_at tiebreaker reordered them shouldn't underflow.
        gap_seconds = max(0, int(gap))

        transitions.append(
            TransitionRow(
                session_id=session_id,
                from_event_id=prev["event_id"],
                to_event_id=curr["event_id"],
                from_node_type=from_type,
                from_node=from_name,
                to_node_type=to_type,
                to_node=to_name,
                gap_seconds=gap_seconds,
                is_identical_repeat=_is_identical_repeat(dict(prev), dict(curr)),
                occurred_at=curr["occurred_at"],
            )
        )
        prev = curr

    return transitions


# ---------------------------------------------------------------------------
# Write helpers (used by cron + backfill)
# ---------------------------------------------------------------------------


_DELETE_SESSION_SQL = "DELETE FROM telemetry_fact_transitions WHERE session_id = $1"


_INSERT_TRANSITION_SQL = """
INSERT INTO telemetry_fact_transitions (
    session_id,
    from_event_id,
    to_event_id,
    from_node_type,
    from_node,
    to_node_type,
    to_node,
    gap_seconds,
    is_identical_repeat,
    occurred_at
) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
ON CONFLICT (from_event_id, to_event_id) DO NOTHING
"""


async def replace_session_transitions(
    conn: asyncpg.Connection,
    session_id: str,
    transitions: list[TransitionRow],
) -> None:
    """Atomically replace every transition row for ``session_id``.

    DELETE-then-INSERT inside the caller's transaction. The cron
    driver wraps this in ``async with conn.transaction()`` so a mid-
    batch error rolls back to the pre-call state. Each per-row INSERT
    uses ``ON CONFLICT DO NOTHING`` so a backfill that races with the
    live derivation doesn't crash on a duplicate edge.
    """
    await conn.execute(_DELETE_SESSION_SQL, session_id)
    for t in transitions:
        await conn.execute(
            _INSERT_TRANSITION_SQL,
            t.session_id,
            t.from_event_id,
            t.to_event_id,
            t.from_node_type,
            t.from_node,
            t.to_node_type,
            t.to_node,
            t.gap_seconds,
            t.is_identical_repeat,
            t.occurred_at,
        )


# ---------------------------------------------------------------------------
# Driver helper — list session_ids to recompute
# ---------------------------------------------------------------------------


_SESSIONS_UPDATED_SINCE_SQL = """
SELECT s.id::text AS session_id
FROM telemetry_sessions s
WHERE s.last_event_at >= $1
ORDER BY s.id
"""


async def list_sessions_updated_since(
    conn: asyncpg.Connection,
    since: datetime,
) -> list[str]:
    """Return session_ids whose ``last_event_at`` advanced since ``since``.

    Used by the nightly cron to scope the rebuild to sessions that
    actually changed. A None last_event_at row is excluded (never had
    activity), as is a session whose last_event_at predates ``since``.
    """
    rows = await conn.fetch(_SESSIONS_UPDATED_SINCE_SQL, since)
    return [r["session_id"] for r in rows]
