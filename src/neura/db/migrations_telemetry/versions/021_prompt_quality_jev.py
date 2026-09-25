"""jev ingestion scoring for prompt quality, failure modes and outcomes (project 033) — EXPAND.

Revision ID: 021
Revises: 020

Why. Validating the 020 rules against two raters (Sonnet + ``typesafe-ai/jev``) showed three prompt
rules are trustworthy (``path_ref``, ``error_trace``, ``constraint``; precision >= 0.75) while the
semantic ones are not (``vague`` 0.05) and most failure-mode rules are 0-0.26 precise. jev agreed
with Sonnet on 76-97% of labels per feature, at ~0.1 s and $0.042 / 1M input tokens, so the hourly
derivation now asks it (:mod:`neura.telemetry.jev_scoring`). The deterministic rows stay as they
are: they are the audit trail, and jev only adds columns / rows next to them.

Schema:

* ``telemetry_fact_prompt_jev`` — one row per scored human prompt (same key as
  ``telemetry_fact_prompt_features``): the ``prompt_semantic`` answers (JSONB), the probabilities
  as columns, ``spec_score`` (mean of five independent spec-criterion boolean probabilities,
  0..1), the per-criterion probabilities (``spec_criteria_probs``) and ``task_type``.
  ``input_hash`` fingerprints (question-set key, state): re-derivation reuses the row while it
  matches, so an unchanged prompt is never re-asked.
* ``telemetry_fact_session_failure_modes`` gains ``rule_fired`` (FALSE = a candidate from the
  widened thresholds in ``CANDIDATE_THRESHOLDS`` that the strict rule did not fire), ``jev_prob``,
  ``jev_question_set``, ``jev_input_hash``, ``jev_input_tokens`` and ``jev_evaluated_at``. All
  are nullable or carry a constant default, so each ``ADD COLUMN`` is a catalog-only change (no
  table rewrite) under a short ``lock_timeout``. ``confirmed = jev_prob >= 0.5`` (NULL until jev
  has answered) is **computed in** ``telemetry_session_failure_modes_effective``, not stored: a
  ``STORED`` generated column would rewrite the whole live table under ``ACCESS EXCLUSIVE``.
  Every row is a rule firing, strict (``rule_fired``) or widened, so ``confirmed`` means "a rule
  fired and jev agrees"; the widened candidates are what lift recall above the strict rules.
  Existing readers that count strict rule detections must filter ``rule_fired``.
* ``telemetry_fact_session_outcomes`` — one row per interactive session idle >= 2 h: the
  ``session_outcome`` choice, its probabilities, and ``beyond_ask_p``.
* ``telemetry_prompt_quality_sessions`` gains ``jev_question_sets`` (set name -> key of the last
  complete jev pass), ``jev_evaluated_at`` and ``jev_input_tokens``; ``--jev-only`` backfills pick
  the steered sessions whose keys are missing or stale.
* ``telemetry_prompt_quality_jev_retry`` — sessions whose jev pass failed (the deterministic rows
  were still written); re-run by the next incremental tick. Same shape as the 020 retry table.

Views (documented combined reads; see ``docs/projects/033-prompt-quality-and-rework/spec.md``):

* ``telemetry_prompt_quality_effective`` — per prompt: the rule for ``path_ref`` /
  ``error_trace`` / ``constraint`` (validated precise), ``jev p >= 0.5`` for the semantic features
  (NULL when jev has not scored the prompt — never a fallback to the imprecise rule).
* ``telemetry_session_failure_modes_effective`` — the rows that count: jev-confirmed detections,
  plus ``interruption`` / ``tool_denial`` (mechanical counts jev does not re-judge); carries
  ``rule_fired`` and the computed ``confirmed``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "021"
down_revision = "020"
branch_labels = None
depends_on = None

OUTCOMES = ("satisfied", "partial", "not_satisfied", "abandoned", "unclear")
PROMPT_PROBS = (
    "vague_p",
    "acceptance_criteria_p",
    "verification_p",
    "multiple_asks_p",
    "question_p",
    "identifier_ref_p",
    "example_p",
    "repro_steps_p",
)
_DDL_LOCK_TIMEOUT = "5s"
CONFIRM_THRESHOLD = 0.5


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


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


EFFECTIVE_PROMPTS_VIEW = f"""
CREATE VIEW telemetry_prompt_quality_effective AS
SELECT
    f.session_id,
    f.prompt_index,
    f.user_id,
    f.occurred_at,
    f.tool,
    f.repo_label,
    f.kind,
    f.path_refs > 0 AS effective_path_ref,
    f.has_error_trace AS effective_error_trace,
    f.constraints > 0 AS effective_constraint,
    (j.vague_p >= {CONFIRM_THRESHOLD}) AS effective_vague,
    (j.acceptance_criteria_p >= {CONFIRM_THRESHOLD}) AS effective_acceptance_criteria,
    (j.verification_p >= {CONFIRM_THRESHOLD}) AS effective_verification,
    (j.multiple_asks_p >= {CONFIRM_THRESHOLD}) AS effective_multiple_asks,
    (j.question_p >= {CONFIRM_THRESHOLD}) AS effective_question,
    (j.identifier_ref_p >= {CONFIRM_THRESHOLD}) AS effective_identifier_ref,
    (j.example_p >= {CONFIRM_THRESHOLD}) AS effective_example,
    (j.repro_steps_p >= {CONFIRM_THRESHOLD}) AS effective_repro_steps,
    j.spec_score,
    j.task_type,
    f.specificity_score AS rule_specificity_score,
    f.rule_version,
    j.question_set AS jev_question_set,
    j.evaluated_at AS jev_evaluated_at
FROM telemetry_fact_prompt_features f
LEFT JOIN telemetry_fact_prompt_jev j
    ON j.session_id = f.session_id AND j.prompt_index = f.prompt_index
"""

EFFECTIVE_MODES_VIEW = f"""
CREATE VIEW telemetry_session_failure_modes_effective AS
SELECT session_id, mode, user_id, tool, repo_label, count, first_at, rule_version,
       rule_fired, jev_prob, jev_question_set,
       (jev_prob >= {CONFIRM_THRESHOLD}) AS confirmed
FROM telemetry_fact_session_failure_modes
WHERE jev_prob >= {CONFIRM_THRESHOLD}
   OR (rule_fired AND mode IN ('interruption', 'tool_denial'))
"""


def upgrade() -> None:
    if not _is_postgres():
        return
    uuid = postgresql.UUID(as_uuid=False)
    tstz = sa.DateTime(timezone=True)
    now = sa.text("CURRENT_TIMESTAMP")
    zero = sa.text("0")

    op.create_table(
        "telemetry_fact_prompt_jev",
        sa.Column("session_id", uuid, nullable=False),
        sa.Column("prompt_index", sa.Integer(), nullable=False),
        sa.Column("question_set", sa.Text(), nullable=False, comment="e.g. prompt_semantic.v2"),
        sa.Column("input_hash", sa.Text(), nullable=False),
        sa.Column("answers", postgresql.JSONB(), nullable=False),
        sa.Column(
            "spec_score",
            sa.REAL(),
            nullable=True,
            comment="Mean of the five spec-criterion probabilities, 0..1.",
        ),
        sa.Column(
            "spec_criteria_probs",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
            comment="spec criterion -> jev boolean probability.",
        ),
        sa.Column("task_type", sa.Text(), nullable=True),
        sa.Column("task_type_confidence", sa.REAL(), nullable=True),
        *(sa.Column(c, sa.REAL(), nullable=True) for c in PROMPT_PROBS),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("evaluated_at", tstz, nullable=False, server_default=now),
        sa.PrimaryKeyConstraint("session_id", "prompt_index", name="pk_telemetry_fact_prompt_jev"),
    )
    _session_fk("telemetry_fact_prompt_jev")

    op.execute(f"SET LOCAL lock_timeout = '{_DDL_LOCK_TIMEOUT}'")
    for col in (
        sa.Column("rule_fired", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("jev_prob", sa.REAL(), nullable=True),
        sa.Column("jev_question_set", sa.Text(), nullable=True),
        sa.Column("jev_input_hash", sa.Text(), nullable=True),
        sa.Column("jev_input_tokens", sa.Integer(), nullable=True),
        sa.Column("jev_evaluated_at", tstz, nullable=True),
    ):
        op.add_column("telemetry_fact_session_failure_modes", col)

    op.create_table(
        "telemetry_fact_session_outcomes",
        sa.Column("session_id", uuid, nullable=False),
        sa.Column("question_set", sa.Text(), nullable=False),
        sa.Column("input_hash", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("outcome_probs", postgresql.JSONB(), nullable=False),
        sa.Column("outcome_confidence", sa.REAL(), nullable=True),
        sa.Column("beyond_ask_p", sa.REAL(), nullable=True),
        sa.Column("session_last_event_at", tstz, nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("evaluated_at", tstz, nullable=False, server_default=now),
        sa.CheckConstraint(
            f"outcome IN ({', '.join(repr(o) for o in OUTCOMES)})",
            name="ck_telemetry_fact_session_outcomes_outcome",
        ),
        sa.PrimaryKeyConstraint("session_id", name="pk_telemetry_fact_session_outcomes"),
    )
    _session_fk("telemetry_fact_session_outcomes")

    op.execute(f"SET LOCAL lock_timeout = '{_DDL_LOCK_TIMEOUT}'")
    op.add_column(
        "telemetry_prompt_quality_sessions",
        sa.Column(
            "jev_question_sets",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
            comment="question-set name -> key of the last complete jev pass.",
        ),
    )
    op.add_column("telemetry_prompt_quality_sessions", sa.Column("jev_evaluated_at", tstz))
    op.add_column(
        "telemetry_prompt_quality_sessions",
        sa.Column("jev_input_tokens", sa.Integer(), nullable=False, server_default=zero),
    )

    op.create_table(
        "telemetry_prompt_quality_jev_retry",
        sa.Column("session_id", uuid, primary_key=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("first_failed_at", tstz, nullable=False, server_default=now),
        sa.Column("last_failed_at", tstz, nullable=False, server_default=now),
    )
    _session_fk("telemetry_prompt_quality_jev_retry")

    op.execute(EFFECTIVE_PROMPTS_VIEW)
    op.execute(EFFECTIVE_MODES_VIEW)


def downgrade() -> None:
    if not _is_postgres():
        return
    op.execute("DROP VIEW IF EXISTS telemetry_session_failure_modes_effective")
    op.execute("DROP VIEW IF EXISTS telemetry_prompt_quality_effective")
    op.drop_table("telemetry_prompt_quality_jev_retry")
    for col in ("jev_input_tokens", "jev_evaluated_at", "jev_question_sets"):
        op.drop_column("telemetry_prompt_quality_sessions", col)
    op.drop_table("telemetry_fact_session_outcomes")
    for col in (
        "jev_evaluated_at",
        "jev_input_tokens",
        "jev_input_hash",
        "jev_question_set",
        "jev_prob",
        "rule_fired",
    ):
        op.drop_column("telemetry_fact_session_failure_modes", col)
    op.drop_table("telemetry_fact_prompt_jev")
