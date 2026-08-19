"""Persist speaker on telemetry_fact_events (P1 / #350).

Revision ID: 010
Revises: 009

* ``telemetry_fact_events.speaker`` is nullable so assistant / tool
  rows stay unmarked. user_message facts get
  ``human|parent_agent|teammate|injected|system|tool_result|unknown``.
* Session ``first_speaker`` CHECK is intentionally *not* widened —
  that column still only accepts the 008 vocabulary.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None

_SPEAKERS = (
    "human",
    "parent_agent",
    "teammate",
    "injected",
    "system",
    "tool_result",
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

    op.add_column("telemetry_fact_events", sa.Column("speaker", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_telemetry_fact_events_speaker",
        "telemetry_fact_events",
        f"speaker IS NULL OR {_in_list('speaker', _SPEAKERS)}",
    )
    op.create_index(
        "ix_fact_events_speaker",
        "telemetry_fact_events",
        ["event_type", "speaker"],
        postgresql_where=sa.text("speaker IS NOT NULL"),
    )


def downgrade() -> None:
    if not _is_postgres():
        return
    op.drop_index("ix_fact_events_speaker", table_name="telemetry_fact_events")
    op.drop_constraint("ck_telemetry_fact_events_speaker", "telemetry_fact_events", type_="check")
    op.drop_column("telemetry_fact_events", "speaker")
