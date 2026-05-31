"""Phase 3 fact table: ``telemetry_fact_sessions`` (NEURA-648).

One row per session — the per-session rollup that sits between the
raw event log + per-event ``telemetry_fact_events`` (migration ``002``)
and the continuous aggregates Phase 4 will land. Forward-fed inside
``_insert_session_batch`` via the SessionShapeService; rebuildable
end-to-end from ``telemetry_events`` via ``scripts/backfill_fact_sessions.py``.

Design notes locked by ADR 0023:

* **Plain table, NOT a hypertable.** One row per
  ``telemetry_sessions.id`` — current prod volume ~1.4k rows, projected
  ~100k in a year. Way below the threshold where Timescale chunking
  pays for itself. The session_id PK + a couple of secondary indexes
  carry the query patterns we care about (per-user list, per-repo
  filter, anomaly buckets) without compounding on the time-series
  machinery.
* **Composite-PK avoidance.** Because this isn't a hypertable we can
  use a single-column PK on ``session_id`` (matches the parent's PK
  shape) — no ``occurred_at`` partition column to compose into the
  uniqueness constraint, unlike ``telemetry_fact_events``.
* **FK to telemetry_sessions with CASCADE.** If a session is deleted
  (admin endpoint, retention reaper down the road), the rollup row
  follows. The session is the source of truth for the rollup's
  existence.
* **Counter columns NOT NULL DEFAULT 0** so the UPSERT in
  ``SessionShapeService.upsert_session_shape`` doesn't have to
  COALESCE every increment expression. The DB enforces the
  non-negative invariant for free.
* **``session_outcome`` is nullable.** A live session has no
  outcome yet — null means "still running, no signal observed". The
  CHECK constraint allows null + one of the five outcome literals.
* **``stuck_loop_detected``** is the sticky flag (true once the
  detector trips, never reset) and ``stuck_loop_tool`` carries the
  canonical name where the loop was first detected so the UI can
  attribute "Bash" vs "Skill" vs "search" without a fact_events join
  at presentation time.
* **Indexes pick partial coverage** to keep them small on the
  always-zero / always-null cases — the ``stuck_loop_detected``
  index only indexes rows where the flag is true (an even smaller
  subset of the session population than the full table).

Companion writes:

* :class:`neura.telemetry.session_shape.SessionShapeService` (Commit B)
  computes the per-batch delta + stuck-loop check.
* :meth:`TelemetryEventRepository._insert_session_batch` (Commit C)
  wires the UPSERT into the same transaction that lands the raw
  events + fact events.
* ``scripts/backfill_fact_sessions.py`` (Commit D) seeds the table
  for the existing 1356 prod sessions and is the canonical
  re-derivation path after a SessionShapeService logic change.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "004"
down_revision = "003"
branch_labels = None
depends_on = None


_SESSION_OUTCOMES = (
    "completed",
    "abandoned",
    "stuck_loop_terminated",
    "error_exit",
    "unknown",
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        "telemetry_fact_sessions",
        # Identity. One row per session — single-column PK matches the
        # parent's shape. ON DELETE CASCADE means a session purge takes
        # the rollup with it.
        sa.Column(
            "session_id",
            sa.dialects.postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("repo_name", sa.Text(), nullable=True),
        sa.Column("branch", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), nullable=False),
        # Timeline.
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "duration_sec",
            sa.Integer(),
            nullable=True,
            comment="ended_at - started_at; null while session active.",
        ),
        # ----------------------------------------------------------------
        # Shape counters. NOT NULL DEFAULT 0 so per-batch increments
        # don't have to COALESCE on the missing-row case (UPSERT INSERT
        # path) or on the existing-row case (UPDATE += delta).
        # ----------------------------------------------------------------
        sa.Column("total_events", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("user_msgs", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("user_turn_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("asst_msgs", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("tool_calls", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("tool_results", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "files_touched_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "lines_edited_total",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "distinct_tools_used",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "distinct_skills_used",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("subagent_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("hook_block_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("tool_denial_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("interruption_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("plan_update_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "slash_commands_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        # ----------------------------------------------------------------
        # Token rollups. BIGINT because cache_read totals on a multi-day
        # session can easily clear the INT range.
        # ----------------------------------------------------------------
        sa.Column(
            "total_input_tokens",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "total_output_tokens",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "total_cache_read_tokens",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "total_cache_create_tokens",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("dominant_model", sa.Text(), nullable=True),
        sa.Column(
            "context_window_utilization",
            sa.REAL(),
            nullable=True,
            comment="0.0-1.0 advisory; null when model context size unknown.",
        ),
        # ----------------------------------------------------------------
        # Outcome + anomaly flags (ADR-0023 Decision 5).
        # ----------------------------------------------------------------
        sa.Column("session_outcome", sa.Text(), nullable=True),
        sa.Column(
            "stuck_loop_detected",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "stuck_loop_tool",
            sa.Text(),
            nullable=True,
            comment="Canonical tool name where the loop was first detected.",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "provider IN ('claude','codex')",
            name="ck_telemetry_fact_sessions_provider",
        ),
        sa.CheckConstraint(
            ("session_outcome IS NULL OR " + _in_list("session_outcome", _SESSION_OUTCOMES)),
            name="ck_telemetry_fact_sessions_outcome",
        ),
        sa.PrimaryKeyConstraint(
            "session_id",
            name="pk_telemetry_fact_sessions",
        ),
    )

    # FK to telemetry_sessions for the cascade-delete contract — keeps
    # the rollup tied to the source-of-truth row. No FK on user_id;
    # the substrate carries user_id as a logical reference per ADR-0023
    # Decision 1 (no cross-DB FK to ``users``).
    op.create_foreign_key(
        "fk_telemetry_fact_sessions_session",
        "telemetry_fact_sessions",
        "telemetry_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )

    # ------------------------------------------------------------------
    # Indexes. ``started_at DESC`` to match the read pattern — newest
    # sessions surface first in the UI. Partial indexes on the anomaly
    # columns so they stay small on the (vast majority) of clean sessions.
    # ------------------------------------------------------------------
    op.create_index(
        "ix_telemetry_fact_sessions_user_started",
        "telemetry_fact_sessions",
        ["user_id", sa.text("started_at DESC")],
    )
    op.create_index(
        "ix_telemetry_fact_sessions_repo_started",
        "telemetry_fact_sessions",
        ["repo_name", sa.text("started_at DESC")],
        postgresql_where=sa.text("repo_name IS NOT NULL"),
    )
    op.create_index(
        "ix_telemetry_fact_sessions_stuck_loop",
        "telemetry_fact_sessions",
        ["stuck_loop_detected"],
        postgresql_where=sa.text("stuck_loop_detected = true"),
    )
    op.create_index(
        "ix_telemetry_fact_sessions_outcome_started",
        "telemetry_fact_sessions",
        ["session_outcome", sa.text("started_at DESC")],
        postgresql_where=sa.text("session_outcome IS NOT NULL"),
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_index(
        "ix_telemetry_fact_sessions_outcome_started",
        table_name="telemetry_fact_sessions",
    )
    op.drop_index(
        "ix_telemetry_fact_sessions_stuck_loop",
        table_name="telemetry_fact_sessions",
    )
    op.drop_index(
        "ix_telemetry_fact_sessions_repo_started",
        table_name="telemetry_fact_sessions",
    )
    op.drop_index(
        "ix_telemetry_fact_sessions_user_started",
        table_name="telemetry_fact_sessions",
    )

    op.drop_constraint(
        "fk_telemetry_fact_sessions_session",
        "telemetry_fact_sessions",
        type_="foreignkey",
    )
    op.drop_table("telemetry_fact_sessions")
