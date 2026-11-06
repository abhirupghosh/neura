"""Efficiency-score inputs: digest effort fields and self-reported calibration. EXPAND only.

Revision ID: 033_efficiency_inputs
Revises: 032_fact_event_response_id

Project 035 phase 2.

* ``telemetry_session_digests`` gains ``useful_work`` (bool), ``useful_work_reason``,
  ``complexity`` (``trivial|small|medium|large``) and ``human_equiv_hours``. They are
  written by digest prompt version 3 and NULL on rows from earlier versions. They're
  nullable with no default, so this is a catalog-only change.
* ``telemetry_effort_calibration`` holds an engineer's own estimate of how long a
  family's work would have taken without an agent. One row per family, written
  only by the family's owner. Calibration compares it with the digest estimate.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "033_efficiency_inputs"
down_revision = "032_fact_event_response_id"
branch_labels = None
depends_on = None

#: Frozen copy of ``neura.telemetry.session_digest.COMPLEXITIES``.
COMPLEXITIES = ("trivial", "small", "medium", "large")

_LOCK_TIMEOUT = "5s"
_STATEMENT_TIMEOUT = "60s"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(f"SET lock_timeout = '{_LOCK_TIMEOUT}'")
    op.execute(f"SET statement_timeout = '{_STATEMENT_TIMEOUT}'")
    complexity_in = ", ".join(repr(c) for c in COMPLEXITIES)
    op.execute(
        sa.text(
            "ALTER TABLE telemetry_session_digests "
            "ADD COLUMN IF NOT EXISTS useful_work BOOLEAN, "
            "ADD COLUMN IF NOT EXISTS useful_work_reason TEXT, "
            "ADD COLUMN IF NOT EXISTS complexity TEXT, "
            "ADD COLUMN IF NOT EXISTS human_equiv_hours DOUBLE PRECISION, "
            "ADD CONSTRAINT ck_telemetry_session_digests_complexity "
            f"CHECK (complexity IS NULL OR complexity IN ({complexity_in})), "
            "ADD CONSTRAINT ck_telemetry_session_digests_hours "
            "CHECK (human_equiv_hours IS NULL OR human_equiv_hours >= 0)"
        )
    )
    op.create_table(
        "telemetry_effort_calibration",
        sa.Column("family_root_session_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False, comment="The family's owner."),
        sa.Column(
            "self_reported_hours",
            sa.Float(),
            nullable=False,
            comment="Hours the owner says the work would take without an agent.",
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "reported_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.PrimaryKeyConstraint("family_root_session_id", name="pk_telemetry_effort_calibration"),
        sa.ForeignKeyConstraint(
            ["family_root_session_id"],
            ["telemetry_sessions.id"],
            name="fk_telemetry_effort_calibration_session",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "self_reported_hours >= 0 AND self_reported_hours <= 400",
            name="ck_telemetry_effort_calibration_hours",
        ),
    )
    op.create_index(
        "ix_telemetry_effort_calibration_user",
        "telemetry_effort_calibration",
        ["user_id", sa.text("reported_at DESC")],
    )
    op.execute("SET lock_timeout = DEFAULT")
    op.execute("SET statement_timeout = DEFAULT")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.drop_table("telemetry_effort_calibration")
    op.execute(
        "ALTER TABLE telemetry_session_digests "
        "DROP CONSTRAINT IF EXISTS ck_telemetry_session_digests_hours, "
        "DROP CONSTRAINT IF EXISTS ck_telemetry_session_digests_complexity, "
        "DROP COLUMN IF EXISTS human_equiv_hours, "
        "DROP COLUMN IF EXISTS complexity, "
        "DROP COLUMN IF EXISTS useful_work_reason, "
        "DROP COLUMN IF EXISTS useful_work"
    )
