"""Phase 5 fact tables: ``telemetry_fact_parallelism`` + ``telemetry_fact_transitions`` (NEURA-651).

Two derived tables that complete the Phase 2-5 fact set: per-user-per-day
session-overlap rollups (Decision 6 — "how many agents is this person
running in parallel?") and per-session event-to-event transitions
(Decision 7 — "what does this agent's tool stream look like as a graph?").

Both are plain Postgres tables, **NOT** Timescale hypertables.

Why no hypertables:

* ``telemetry_fact_parallelism`` is keyed on ``(user_id, day)`` — one row
  per user per day. Current prod scale is ~3 active users × 365 days
  = ~1000 rows/year. Way below the chunking threshold. A regular table
  with the natural composite PK + a ``(day DESC)`` index serves every
  read pattern (per-user timeline, day-range scans) cleanly.
* ``telemetry_fact_transitions`` is moderately large but still query-
  able as a regular table. At ~437k fact_events today and an average
  transition count slightly under one-per-event (the first event of
  a session emits no transition), we land on the same order: a few
  hundred thousand transition rows. Indexes on ``(session_id,
  occurred_at)`` for Gantt-style reads and ``(from_node, to_node,
  occurred_at DESC)`` for aggregated-Markov reads carry the read
  shapes. If volume crosses the ~10M-row threshold, the migration
  promotion path is documented inline (see ``occurred_at`` column
  comment).

Design notes locked by ADR 0023 / Decision 6 + Decision 7:

* **Parallelism is computed nightly, not live.** A session's overlap
  with siblings is a function of the FULL day's session table, not the
  per-batch ingest. We don't have the full day's data on any single
  batch, so the rollup is a separate cron job (see
  ``src/neura/telemetry/parallelism.py`` + the arq registration in
  ``src/neura/queue/worker.py``).
* **Transitions are computed nightly per session.** They could be
  computed live (per-batch, walking the in-flight tail), but the
  guarantee we want is "every consecutive (prev, curr) pair in the
  session is represented once" — easier to enforce with a single
  per-session full-rebuild than to merge per-batch tails. The
  rebuild is cheap: even at 1000 events/session it's a single SELECT
  + per-row INSERT chunk.
* **Composite PK on ``(from_event_id, to_event_id)``** lets transitions
  be re-derived idempotently: DELETE-then-INSERT per session_id
  refreshes the row set; a partial backfill that races with the live
  ingest can't double-insert the same pair.
* **``occurred_at`` denormalised onto transitions** so the time-range
  index (``(from_node, to_node, occurred_at DESC)``) doesn't need a
  JOIN to ``fact_events`` for aggregated Markov queries. We pay one
  TIMESTAMPTZ per row to skip the JOIN at query time.
* **``is_identical_repeat`` denormalised** so the partial index
  ``WHERE is_identical_repeat = true`` stays cheap to maintain and
  lookup is O(matching rows) without a JOIN.

The companion compute services live in:

* ``src/neura/telemetry/parallelism.py`` — ``compute_user_parallelism``
* ``src/neura/telemetry/transitions.py`` — ``compute_session_transitions``

The nightly cron registrations live in
``src/neura/queue/worker.py`` and the operator backfill paths in
``scripts/backfill_fact_parallelism.py`` + ``scripts/backfill_fact_transitions.py``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "006"
down_revision = "005"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    # ------------------------------------------------------------------
    # telemetry_fact_parallelism — per-user-per-day overlap rollup.
    # ------------------------------------------------------------------
    op.create_table(
        "telemetry_fact_parallelism",
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column(
            "peak_concurrent_sessions",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
            comment=(
                "Max number of overlapping sessions observed on the day; "
                "1 means the user only ever ran one agent at a time."
            ),
        ),
        sa.Column(
            "total_overlap_minutes",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
            comment=(
                "Sum of pairwise overlap durations across all session pairs "
                "(double-counts a 3-way overlap as 3 pair-overlaps; not "
                "wall-clock time the user was multi-tasking)."
            ),
        ),
        sa.Column(
            "longest_overlap_minutes",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
            comment="Longest single pairwise overlap duration on the day.",
        ),
        sa.Column(
            "sessions_with_overlap",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
            comment="Count of sessions on the day that overlap at least one sibling.",
        ),
        sa.Column(
            "sessions_total",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
            comment="Total sessions on the day (denominator for sessions_with_overlap).",
        ),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.PrimaryKeyConstraint("user_id", "day", name="pk_telemetry_fact_parallelism"),
    )
    op.create_index(
        "ix_telemetry_fact_parallelism_day",
        "telemetry_fact_parallelism",
        [sa.text("day DESC")],
    )

    # ------------------------------------------------------------------
    # telemetry_fact_transitions — per-session adjacent-event edges.
    # ------------------------------------------------------------------
    #
    # Each row is one (prev_event, curr_event) pair from one session,
    # ordered by ``(seq, occurred_at)``. The pair is the natural primary
    # key — re-deriving a session's transitions is a DELETE + bulk
    # INSERT and the PK enforces "each adjacent pair appears once".
    op.create_table(
        "telemetry_fact_transitions",
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column(
            "from_event_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column(
            "to_event_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column(
            "from_node_type",
            sa.Text(),
            nullable=False,
            comment="'tool' | 'skill' | 'event_type'",
        ),
        sa.Column("from_node", sa.Text(), nullable=False),
        sa.Column(
            "to_node_type",
            sa.Text(),
            nullable=False,
            comment="'tool' | 'skill' | 'event_type'",
        ),
        sa.Column("to_node", sa.Text(), nullable=False),
        sa.Column(
            "gap_seconds",
            sa.Integer(),
            nullable=False,
            comment="to.occurred_at - from.occurred_at, floored to whole seconds.",
        ),
        sa.Column(
            "is_identical_repeat",
            sa.Boolean(),
            nullable=False,
            comment=(
                "True iff from + to share the same tool_name_canonical AND "
                "tool_call_input_hash, both non-NULL. Used for stuck-loop UI."
            ),
        ),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment=(
                "to_event.occurred_at — denormalised so time-range filters "
                "can skip the JOIN to fact_events on aggregated reads."
            ),
        ),
        sa.CheckConstraint(
            "from_node_type IN ('tool', 'skill', 'event_type')",
            name="ck_telemetry_fact_transitions_from_node_type",
        ),
        sa.CheckConstraint(
            "to_node_type IN ('tool', 'skill', 'event_type')",
            name="ck_telemetry_fact_transitions_to_node_type",
        ),
        sa.PrimaryKeyConstraint(
            "from_event_id",
            "to_event_id",
            name="pk_telemetry_fact_transitions",
        ),
    )

    # FK to telemetry_sessions for the cascade-delete contract — if a
    # session is purged, its transitions follow. No FK to fact_events on
    # the per-event columns: the derivation walks fact_events at compute
    # time and we don't want an orphan-transition crash if a single
    # fact row is retroactively re-derived between the SELECT and INSERT.
    op.create_foreign_key(
        "fk_telemetry_fact_transitions_session",
        "telemetry_fact_transitions",
        "telemetry_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )

    # ------------------------------------------------------------------
    # Indexes.
    # ------------------------------------------------------------------
    #
    # 1. Per-session Gantt read: ``WHERE session_id = ? ORDER BY occurred_at``.
    op.create_index(
        "ix_telemetry_fact_transitions_session_time",
        "telemetry_fact_transitions",
        ["session_id", "occurred_at"],
    )
    # 2. Aggregated Markov read:
    #    ``WHERE from_node = ? AND to_node = ? AND occurred_at >= ?``.
    op.create_index(
        "ix_telemetry_fact_transitions_node_pair_time",
        "telemetry_fact_transitions",
        ["from_node", "to_node", sa.text("occurred_at DESC")],
    )
    # 3. Stuck-loop probe — only indexes the (vast minority) of repeat
    #    rows, so the partial keeps the index small + cache-friendly.
    op.create_index(
        "ix_telemetry_fact_transitions_repeat_time",
        "telemetry_fact_transitions",
        ["is_identical_repeat", sa.text("occurred_at DESC")],
        postgresql_where=sa.text("is_identical_repeat = true"),
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    # Indexes drop with the tables, but listing them keeps the
    # downgrade explicit and grep-able.
    op.drop_index(
        "ix_telemetry_fact_transitions_repeat_time",
        table_name="telemetry_fact_transitions",
    )
    op.drop_index(
        "ix_telemetry_fact_transitions_node_pair_time",
        table_name="telemetry_fact_transitions",
    )
    op.drop_index(
        "ix_telemetry_fact_transitions_session_time",
        table_name="telemetry_fact_transitions",
    )
    op.drop_constraint(
        "fk_telemetry_fact_transitions_session",
        "telemetry_fact_transitions",
        type_="foreignkey",
    )
    op.drop_table("telemetry_fact_transitions")

    op.drop_index(
        "ix_telemetry_fact_parallelism_day",
        table_name="telemetry_fact_parallelism",
    )
    op.drop_table("telemetry_fact_parallelism")
