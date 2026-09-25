"""Real-time prompt coach log (project 033) — EXPAND only.

Revision ID: 022_coach
Revises: 020

NOTE: chained onto 020 on purpose. A sibling branch adds telemetry revision 021; re-chain this
file's ``down_revision`` to "021" when both land.

One row per ``POST /api/telemetry/coach/prompt`` call, including skipped trivial prompts and jev
timeouts. Stores ``prompt_hash`` (SHA-256 hex) + ``prompt_chars``, never the prompt text.
No FK to the sessions table: the hook fires before the daemon has uploaded the session.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "022_coach"
down_revision = "020"
branch_labels = None
depends_on = None

TABLE = "telemetry_prompt_coach_events"
STATUSES = ("evaluated", "skipped", "timeout", "error", "disabled")
MODES = ("log_only", "nudge")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.create_table(
        TABLE,
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("session_external_id", sa.Text(), nullable=True),
        sa.Column("repo", sa.Text(), nullable=True),
        sa.Column("prompt_hash", sa.String(64), nullable=False),
        sa.Column("prompt_chars", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("question_set", sa.Text(), nullable=True),
        sa.Column(
            "answers", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("spec_score", sa.Float(), nullable=True),
        sa.Column("vague_p", sa.Float(), nullable=True),
        sa.Column("task_type", sa.Text(), nullable=True),
        sa.Column("nudge_text", sa.Text(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("hook_version", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(_in_list("status", STATUSES), name=f"ck_{TABLE}_status"),
        sa.CheckConstraint(_in_list("mode", MODES), name=f"ck_{TABLE}_mode"),
    )
    op.create_index(f"ix_{TABLE}_user_created", TABLE, ["user_id", sa.text("created_at DESC")])
    op.create_index(f"ix_{TABLE}_session", TABLE, ["session_external_id"])


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.drop_table(TABLE)
