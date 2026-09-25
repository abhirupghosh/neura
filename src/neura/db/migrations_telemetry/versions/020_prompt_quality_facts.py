"""Prompt-quality features + session failure modes (project 033 §2-3) — EXPAND only.

Revision ID: 020
Revises: 019

Why. Project 033 measures, without LLM spend, how specific each human prompt
is and which failure modes each interactive agent session shows. The rules
live in :mod:`neura.telemetry.prompt_features` and
:mod:`neura.telemetry.session_failure_modes`; the hourly derivation
(:mod:`neura.telemetry.prompt_quality_derivation`) writes the results here.
Nothing reads these tables from the API yet — they feed the hand-labelled
validation sample first (spec "Validation").

Tables:

* ``telemetry_fact_prompt_features`` — one row per human prompt, keyed like
  ``telemetry_fact_prompts`` (``session_id`` + ``prompt_index``). Counts per
  feature, the 0..100 ``specificity_score``, the ``rule_version`` that
  produced the row, and ``matches`` (JSONB: up to five matched snippets per
  feature, for labelling and audit).
* ``telemetry_fact_session_failure_modes`` — one row per ``(session, mode)``
  that fired: ``count``, ``first_at``, up to 20 ``evidence_event_ids``
  (``telemetry_events.id``; no FK — events are a hypertable and the ids are
  audit pointers), ``details`` JSONB and ``rule_version``.
* ``telemetry_prompt_quality_sessions`` — one stamp per derived session
  (any class), so "evaluated with no detections" is distinguishable from
  "not evaluated yet", and reruns are traceable by rule versions.
* ``telemetry_prompt_quality_retry`` — sessions whose derivation failed;
  written before the watermark / backfill cursor moves past them (same
  contract as ``telemetry_session_pr_retry``, migration 019).

Every table cascades from ``telemetry_sessions``. Plain tables (same reasoning
as 018): rows are replaced per session.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "020"
down_revision = "019"
branch_labels = None
depends_on = None

MODES = (
    "correction_loop",
    "retry_spiral",
    "search_loop",
    "thrashing",
    "false_progress",
    "post_compaction_loss",
    "scope_creep",
    "avoidable_question",
    "interruption",
    "tool_denial",
    "stuck_loop",
    "bad_outcome",
    "rewound_branch",
)
MOODS = ("question", "imperative", "mixed", "statement")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


#: Adding a FOREIGN KEY takes SHARE ROW EXCLUSIVE on ``telemetry_sessions``,
#: which live ingest writes continuously. Unbounded, the ALTER would queue
#: behind an in-flight ingest transaction and every ingest query would queue
#: behind the ALTER until the boot's ``timeout 90`` killed the deploy. A short,
#: transaction-local ``lock_timeout`` fails fast and retryably instead (same
#: mitigation as 014 / 016). ``SET LOCAL`` ends with the migration transaction.
_DDL_LOCK_TIMEOUT = "5s"


def _session_fk(table: str) -> None:
    op.execute(f"SET LOCAL lock_timeout = '{_DDL_LOCK_TIMEOUT}'")
    op.create_foreign_key(
        f"fk_{table}_session",
        table,
        "telemetry_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )


def upgrade() -> None:
    if not _is_postgres():
        return
    uuid = postgresql.UUID(as_uuid=False)
    tstz = sa.DateTime(timezone=True)
    now = sa.text("CURRENT_TIMESTAMP")
    zero = sa.text("0")

    op.create_table(
        "telemetry_fact_prompt_features",
        sa.Column("session_id", uuid, nullable=False),
        sa.Column("prompt_index", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("occurred_at", tstz, nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("repo_label", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("rule_version", sa.Text(), nullable=False),
        sa.Column("chars", sa.Integer(), nullable=False),
        sa.Column("words", sa.Integer(), nullable=False),
        sa.Column("length_bin", sa.Text(), nullable=False),
        sa.Column("mood", sa.Text(), nullable=False),
        sa.Column("path_refs", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("identifier_refs", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("has_error_trace", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("acceptance_criteria", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("verification", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("constraints", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("code_fences", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("example_markers", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("has_repro_steps", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("link_refs", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("vague_hits", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("asks", sa.Integer(), nullable=False, server_default=zero),
        sa.Column(
            "specificity_score",
            sa.SmallInteger(),
            nullable=False,
            comment="0..100, weights in neura.telemetry.prompt_features.SCORE_WEIGHTS.",
        ),
        sa.Column(
            "matches",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
            comment="feature -> up to 5 matched snippets (audit / labelling).",
        ),
        sa.Column("computed_at", tstz, nullable=False, server_default=now),
        sa.CheckConstraint(_in_list("mood", MOODS), name="ck_telemetry_fact_prompt_features_mood"),
        sa.CheckConstraint(
            "specificity_score BETWEEN 0 AND 100",
            name="ck_telemetry_fact_prompt_features_score",
        ),
        sa.PrimaryKeyConstraint(
            "session_id", "prompt_index", name="pk_telemetry_fact_prompt_features"
        ),
    )
    _session_fk("telemetry_fact_prompt_features")
    op.create_index(
        "ix_telemetry_fact_prompt_features_user_time",
        "telemetry_fact_prompt_features",
        ["user_id", sa.text("occurred_at DESC")],
    )

    op.create_table(
        "telemetry_fact_session_failure_modes",
        sa.Column("session_id", uuid, nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("rule_version", sa.Text(), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("repo_label", sa.Text(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("first_at", tstz, nullable=True, comment="NULL for session-level signals."),
        sa.Column(
            "evidence_event_ids",
            postgresql.ARRAY(uuid),
            nullable=False,
            server_default=sa.text("'{}'::uuid[]"),
            comment="Up to 20 telemetry_events.id, time order (no FK: audit pointers).",
        ),
        sa.Column(
            "details",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("computed_at", tstz, nullable=False, server_default=now),
        sa.CheckConstraint(
            _in_list("mode", MODES), name="ck_telemetry_fact_session_failure_modes_mode"
        ),
        sa.CheckConstraint("count > 0", name="ck_telemetry_fact_session_failure_modes_count"),
        sa.PrimaryKeyConstraint(
            "session_id", "mode", name="pk_telemetry_fact_session_failure_modes"
        ),
    )
    _session_fk("telemetry_fact_session_failure_modes")
    op.create_index(
        "ix_telemetry_fact_session_failure_modes_mode",
        "telemetry_fact_session_failure_modes",
        ["mode", "user_id"],
    )

    op.create_table(
        "telemetry_prompt_quality_sessions",
        sa.Column("session_id", uuid, nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("session_class", sa.Text(), nullable=False),
        sa.Column("prompts", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("detections", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("feature_rule_version", sa.Text(), nullable=False),
        sa.Column(
            "mode_rule_versions",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
            comment="mode -> rule version in force when the session was derived.",
        ),
        sa.Column("computed_at", tstz, nullable=False, server_default=now),
        sa.PrimaryKeyConstraint("session_id", name="pk_telemetry_prompt_quality_sessions"),
    )
    _session_fk("telemetry_prompt_quality_sessions")

    op.create_table(
        "telemetry_prompt_quality_retry",
        sa.Column("session_id", uuid, primary_key=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("first_failed_at", tstz, nullable=False, server_default=now),
        sa.Column("last_failed_at", tstz, nullable=False, server_default=now),
    )
    _session_fk("telemetry_prompt_quality_retry")


def downgrade() -> None:
    if not _is_postgres():
        return
    op.drop_table("telemetry_prompt_quality_retry")
    op.drop_table("telemetry_prompt_quality_sessions")
    op.drop_table("telemetry_fact_session_failure_modes")
    op.drop_table("telemetry_fact_prompt_features")
