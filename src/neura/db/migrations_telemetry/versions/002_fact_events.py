"""Phase 2 fact table: ``telemetry_fact_events`` (NEURA-647).

Lands the first derived table on the Timescale substrate established
by migration ``001_initial`` (NEURA-646) and ADR 0023. One row per
``telemetry_events`` row with the GenAI-OTEL aligned signals extracted
out of the raw payload — tokens, tool name + canonicalized form, file
paths, bash command class, skill use, subagent lineage, error flags.

Design notes locked by ADR 0023 / Decision 3 + Decision 4:

* **Derivation is synchronous.** Phase 2's per-event derivation runs
  inside the same asyncpg transaction that ingests the raw event (see
  ``TelemetryEventRepository._insert_session_batch``). If derivation
  raises, the raw insert still lands; the failed fact row is
  recomputable on-demand via the backfill script (this PR ships that
  script as ``scripts/backfill_fact_events.py``).
* **Hypertable on ``occurred_at``** with a 7-day chunk window. Matches
  Phase 2's expected query shape (per-session timeline + per-user /
  per-repo / per-tool rollups over the last N days). 7 days strikes a
  balance between chunk count (one per week per user) and chunk size
  (~3 events/5s/user × 7d ≈ 360k rows — well inside Timescale's
  recommended chunk size guidance).
* **OTEL alignment.** ``gen_ai_system`` / ``gen_ai_operation_name`` /
  ``gen_ai_request_model`` / ``gen_ai_response_model`` follow the
  OpenTelemetry GenAI semantic conventions (ADR 0023 mapping table) so
  downstream exporters (Sentry tracing, Honeycomb, Langfuse) can
  project the columns onto the convention without rewriting the ETL.
* **``is_error`` is a generated stored column** (``error_type IS NOT
  NULL``). Cheap to query, single source of truth (mutating the
  derivation has to update one column, not two).
* **``source_event_id`` UNIQUE** is the backfill idempotency key —
  re-running the backfill script with ``ON CONFLICT (source_event_id)
  DO NOTHING`` is a no-op on already-derived events.

The companion lookup table ``tool_taxonomy`` (provider → raw tool name
→ canonical class) lives in migration ``003_tool_taxonomy``. Splitting
the two migrations keeps the schema-creation commit (this one) free of
seed data churn — when the taxonomy needs an update (a new built-in
tool, an MCP server we want to bucket separately), the seed migration
moves forward without touching this table.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "002"
down_revision = "001"
branch_labels = None
depends_on = None

_EVENT_TYPES = (
    "user_message",
    "assistant_message",
    "system_message",
    "tool_call",
    "tool_result",
    "subagent_spawn",
    "permission_mode_change",
    "plan_update",
    "interruption",
    "agent_question",
    "hook_event",
    "tool_denial",
)

_SKILL_SOURCES = ("tool", "slash", "preload")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    if not _is_postgres():
        return

    # ------------------------------------------------------------------
    # telemetry_fact_events — derived per-event signal table.
    # ------------------------------------------------------------------
    op.create_table(
        "telemetry_fact_events",
        # ``event_id`` is the logical PK, but Timescale requires the
        # partitioning column (``occurred_at``) to be part of every
        # UNIQUE / PRIMARY KEY constraint on a hypertable — so the
        # actual PK is the ``(event_id, occurred_at)`` composite,
        # added explicitly below. Callers still treat ``event_id`` as
        # the row identity; the ``occurred_at`` half of the composite
        # only exists to satisfy Timescale's chunk-routing invariant.
        sa.Column(
            "event_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("repo_name", sa.Text(), nullable=True),
        sa.Column("branch", sa.Text(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "ingested_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        # OTEL GenAI columns.
        sa.Column("gen_ai_system", sa.Text(), nullable=True),
        sa.Column("gen_ai_operation_name", sa.Text(), nullable=True),
        sa.Column("gen_ai_request_model", sa.Text(), nullable=True),
        sa.Column("gen_ai_response_model", sa.Text(), nullable=True),
        # Token usage.
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=True),
        sa.Column("cache_create_tokens", sa.Integer(), nullable=True),
        # Tool-call columns.
        sa.Column("tool_call_id", sa.Text(), nullable=True),
        sa.Column("tool_name_raw", sa.Text(), nullable=True),
        sa.Column("tool_name_canonical", sa.Text(), nullable=True),
        sa.Column("tool_call_input_hash", sa.CHAR(8), nullable=True),
        # Skill detection.
        sa.Column("skill_name", sa.Text(), nullable=True),
        sa.Column("skill_source", sa.Text(), nullable=True),
        # Error tracking. ``is_error`` is a GENERATED STORED column so
        # the boolean is always in sync with ``error_type`` without an
        # update trigger.
        sa.Column("error_type", sa.Text(), nullable=True),
        # File path (extracted from file_read / file_edit / file_write
        # / search tool input).
        sa.Column("file_path", sa.Text(), nullable=True),
        # Bash command classification (first-token bucket).
        sa.Column("bash_command_class", sa.Text(), nullable=True),
        # Subagent rollup.
        sa.Column("subagent_type", sa.Text(), nullable=True),
        # Slash command + hook signals.
        sa.Column("slash_command", sa.Text(), nullable=True),
        sa.Column("hook_outcome", sa.Text(), nullable=True),
        sa.Column("denied_reason", sa.Text(), nullable=True),
        # Lineage. ``parent_event_id`` is logical (no FK) so a
        # parent-after-child arrival order doesn't fail the insert; the
        # ``ix_parent`` index keeps lineage rollups fast.
        sa.Column(
            "parent_event_id",
            postgresql.UUID(as_uuid=False),
            nullable=True,
        ),
        sa.Column(
            "is_sidechain",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        # Backfill idempotency key — UNIQUE so re-running the backfill
        # script with ``ON CONFLICT (source_event_id) DO NOTHING`` is a
        # no-op for already-derived events.
        sa.Column(
            "source_event_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.CheckConstraint(
            _in_list("event_type", _EVENT_TYPES),
            name="ck_telemetry_fact_events_event_type",
        ),
        sa.CheckConstraint(
            "provider IN ('claude','codex')",
            name="ck_telemetry_fact_events_provider",
        ),
        sa.CheckConstraint(
            f"skill_source IS NULL OR {_in_list('skill_source', _SKILL_SOURCES)}",
            name="ck_telemetry_fact_events_skill_source",
        ),
        sa.PrimaryKeyConstraint(
            "event_id",
            "occurred_at",
            name="pk_telemetry_fact_events",
        ),
        # ``source_event_id`` carries the backfill idempotency contract.
        # Timescale forces the partitioning column into every UNIQUE
        # constraint, so the natural-key is ``(source_event_id,
        # occurred_at)`` — both columns are NOT NULL and ``occurred_at``
        # is copied straight from ``telemetry_events.occurred_at``, so
        # the pair stays unique iff ``source_event_id`` is unique.
        sa.UniqueConstraint(
            "source_event_id",
            "occurred_at",
            name="uq_telemetry_fact_events_source",
        ),
    )

    # ``is_error`` as a generated stored column — Postgres 12+. Added
    # via raw DDL because SQLAlchemy's ``Computed()`` for boolean +
    # ``STORED`` is finicky with the column ordering we want, and the
    # column belongs adjacent to ``error_type`` anyway.
    op.execute(
        "ALTER TABLE telemetry_fact_events "
        "ADD COLUMN is_error BOOLEAN GENERATED ALWAYS AS "
        "(error_type IS NOT NULL) STORED"
    )

    # FK to telemetry_events for the backfill cascade — if a raw event
    # gets purged (retention reaper down the road), the derived row
    # follows. session_id FK ensures we never carry an orphan fact row
    # past a session delete either.
    op.create_foreign_key(
        "fk_telemetry_fact_events_session",
        "telemetry_fact_events",
        "telemetry_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_telemetry_fact_events_source",
        "telemetry_fact_events",
        "telemetry_events",
        ["source_event_id"],
        ["id"],
        ondelete="CASCADE",
    )

    # Convert to a Timescale hypertable. ``migrate_data=>true`` is
    # harmless on the empty fresh table; including it means a
    # re-run-against-partially-populated DB (e.g. someone ran the
    # backfill before this migration finished) still succeeds.
    op.execute(
        "SELECT create_hypertable("
        "'telemetry_fact_events', 'occurred_at', "
        "chunk_time_interval => INTERVAL '7 days', "
        "if_not_exists => TRUE, "
        "migrate_data => TRUE"
        ")"
    )

    # ------------------------------------------------------------------
    # Indexes. All ``occurred_at DESC`` to match the read pattern:
    # newest-first per (session|user|repo|tool|skill).
    # ------------------------------------------------------------------
    op.create_index(
        "ix_telemetry_fact_events_session_time",
        "telemetry_fact_events",
        ["session_id", sa.text("occurred_at DESC")],
    )
    op.create_index(
        "ix_telemetry_fact_events_user_time",
        "telemetry_fact_events",
        ["user_id", sa.text("occurred_at DESC")],
    )
    op.create_index(
        "ix_telemetry_fact_events_repo_time",
        "telemetry_fact_events",
        ["repo_name", sa.text("occurred_at DESC")],
        postgresql_where=sa.text("repo_name IS NOT NULL"),
    )
    op.create_index(
        "ix_telemetry_fact_events_tool_time",
        "telemetry_fact_events",
        ["tool_name_canonical", sa.text("occurred_at DESC")],
        postgresql_where=sa.text("tool_name_canonical IS NOT NULL"),
    )
    op.create_index(
        "ix_telemetry_fact_events_skill_time",
        "telemetry_fact_events",
        ["skill_name", sa.text("occurred_at DESC")],
        postgresql_where=sa.text("skill_name IS NOT NULL"),
    )
    op.create_index(
        "ix_telemetry_fact_events_parent",
        "telemetry_fact_events",
        ["parent_event_id"],
        postgresql_where=sa.text("parent_event_id IS NOT NULL"),
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    # Indexes drop with the table, but listing them keeps the
    # downgrade explicit and grep-able.
    op.drop_index(
        "ix_telemetry_fact_events_parent",
        table_name="telemetry_fact_events",
    )
    op.drop_index(
        "ix_telemetry_fact_events_skill_time",
        table_name="telemetry_fact_events",
    )
    op.drop_index(
        "ix_telemetry_fact_events_tool_time",
        table_name="telemetry_fact_events",
    )
    op.drop_index(
        "ix_telemetry_fact_events_repo_time",
        table_name="telemetry_fact_events",
    )
    op.drop_index(
        "ix_telemetry_fact_events_user_time",
        table_name="telemetry_fact_events",
    )
    op.drop_index(
        "ix_telemetry_fact_events_session_time",
        table_name="telemetry_fact_events",
    )

    op.drop_constraint(
        "fk_telemetry_fact_events_source",
        "telemetry_fact_events",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_telemetry_fact_events_session",
        "telemetry_fact_events",
        type_="foreignkey",
    )
    op.drop_table("telemetry_fact_events")
