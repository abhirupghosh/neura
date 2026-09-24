"""Productivity dashboard fact tables (project 032) — EXPAND only.

Revision ID: 018
Revises: 017

Why. The productivity dashboard (``docs/projects/032-productivity-dashboard``)
reads "prompts a human actually typed", the agent work they caused, and the
questions agents asked back. Deriving any of that means reading raw
``telemetry_events.payload`` JSON and running the classifier in
:mod:`neura.telemetry.prompt_classifier`, which is far too slow per request.
The derivation job (:mod:`neura.telemetry.productivity_derivation`) writes the
result here once and the ``/api/productivity`` routes read only these tables.

Tables:

* ``telemetry_fact_productivity_sessions`` — one row per session: its
  productivity class (the classifier's six classes plus
  ``interactive_no_prompt`` for an interactive-looking session with no human
  prompt), repo label, the distinct UTC minutes with any event (``BIGINT[]``
  of epoch minutes: concurrency and agent minutes are re-derived from it),
  and the human-prompt totals. Replaced wholesale per session.
* ``telemetry_fact_prompts`` — one row per human prompt (``kind`` ``human`` or
  ``slash``): length, words, the agent run after it and the human wait before
  the next prompt in the same session, and a 160-character preview.
* ``telemetry_fact_agent_questions`` — one row per agent question tool call
  (``AskUserQuestion`` / ``request_user_input`` / ``ask_user_question`` / plan
  approvals), paired with its answer by ``tool_call_id``.
* ``telemetry_productivity_hourly`` — ``(user_id, hour)`` × the spec's
  telemetry metric set. Daily / weekly / org rollups are computed from it at
  query time. GitHub metrics are NOT stored: they are computed at query time
  from the main-DB ``github_prs`` / ``github_issues`` tables, which the
  GitHub sync already keeps current.
* ``telemetry_productivity_github_identities`` — admin overrides of the
  Neura user → GitHub login mapping (the default comes from the main-DB
  ``user_identity_links`` rows with ``provider='github'``). Kept separate so
  an admin-typed login is never mistaken for an OAuth-verified link.
* ``telemetry_productivity_state`` — tiny key/value table; the derivation job
  stamps ``computed_through`` here for the API's freshness field.

Plain tables, not hypertables — the same call migration 006 made for the
parallelism / transitions rollups. At current scale (~50k sessions, tens of
thousands of human prompts, a few thousand user-hours) a B-tree on
``(user_id, time)`` serves every read, and the derivation replaces rows per
session (DELETE by ``session_id``), which a plain table with a session index
does cheaply; on a hypertable the same delete would fan out across every
chunk because ``session_id`` is not the partitioning column.

Every per-session table cascades from ``telemetry_sessions`` so a purged
session takes its derived rows with it. ``kind`` / ``session_class`` columns
are ``TEXT`` + ``CHECK`` per the repo convention, not native enums.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "018"
down_revision = "017"
branch_labels = None
depends_on = None

SESSION_CLASSES = (
    "interactive",
    "interactive_no_prompt",
    "subagent_session",
    "claude_subagent_transcript",
    "headless_agent",
    "grok_agent",
    "guardian_review",
)

# (column, type, comment) for the hourly metric set. Counts are integers;
# minute totals are double precision because agent-run / wait / answer
# latencies are fractional minutes.
HOURLY_INT_METRICS = (
    "human_prompts",
    "slash_commands",
    "prompt_chars",
    "prompt_words",
    "distinct_sessions_steered",
    "sessions_started_steered",
    "engaged_minutes",
    "agent_minutes_steered",
    "agent_minutes_background",
    "peak_concurrent_steered",
    "parallel_minutes_2plus",
    "subagent_runs",
    "headless_runs",
    "agent_questions_asked",
    "agent_questions_answered",
)
HOURLY_FLOAT_METRICS = (
    "agent_run_minutes_after_prompts",
    "human_wait_minutes",
    "question_answer_minutes",
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _session_fk(table: str) -> None:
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

    # ------------------------------------------------------------------ sessions
    op.create_table(
        "telemetry_fact_productivity_sessions",
        sa.Column("session_id", uuid, nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("session_class", sa.Text(), nullable=False),
        sa.Column("originator", sa.Text(), nullable=True),
        sa.Column("repo_owner", sa.Text(), nullable=True),
        sa.Column("repo_name", sa.Text(), nullable=True),
        sa.Column(
            "repo_label",
            sa.Text(),
            nullable=False,
            comment="repo_name, else '(no repo) <cwd basename>' — the report's grouping key.",
        ),
        sa.Column("first_active_at", tstz, nullable=True),
        sa.Column("last_active_at", tstz, nullable=True),
        sa.Column("active_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "active_minute_list",
            postgresql.ARRAY(sa.BigInteger()),
            nullable=False,
            server_default=sa.text("'{}'::bigint[]"),
            comment="Sorted distinct epoch minutes (unix seconds / 60) with any event.",
        ),
        sa.Column("human_prompts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("prompt_chars", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("first_prompt_at", tstz, nullable=True),
        sa.Column("computed_at", tstz, nullable=False, server_default=now),
        sa.CheckConstraint(
            _in_list("session_class", SESSION_CLASSES),
            name="ck_telemetry_fact_productivity_sessions_class",
        ),
        sa.PrimaryKeyConstraint("session_id", name="pk_telemetry_fact_productivity_sessions"),
    )
    _session_fk("telemetry_fact_productivity_sessions")
    op.create_index(
        "ix_telemetry_fact_productivity_sessions_user_last",
        "telemetry_fact_productivity_sessions",
        ["user_id", sa.text("last_active_at DESC")],
    )

    # ------------------------------------------------------------------ prompts
    op.create_table(
        "telemetry_fact_prompts",
        sa.Column("session_id", uuid, nullable=False),
        sa.Column(
            "prompt_index",
            sa.Integer(),
            nullable=False,
            comment="1-based position among the session's human prompts.",
        ),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("occurred_at", tstz, nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("repo_owner", sa.Text(), nullable=True),
        sa.Column("repo_name", sa.Text(), nullable=True),
        sa.Column("repo_label", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("chars", sa.Integer(), nullable=False),
        sa.Column("words", sa.Integer(), nullable=False),
        sa.Column("length_bucket", sa.Text(), nullable=False),
        sa.Column(
            "agent_run_sec",
            sa.Float(),
            nullable=False,
            comment="Prompt -> end of the last activity minute before the next prompt.",
        ),
        sa.Column(
            "human_wait_sec",
            sa.Float(),
            nullable=True,
            comment="End of that agent run -> next prompt in the session; NULL for the last.",
        ),
        sa.Column("preview", sa.Text(), nullable=False, server_default=""),
        sa.CheckConstraint("kind IN ('human', 'slash')", name="ck_telemetry_fact_prompts_kind"),
        sa.PrimaryKeyConstraint("session_id", "prompt_index", name="pk_telemetry_fact_prompts"),
    )
    _session_fk("telemetry_fact_prompts")
    op.create_index(
        "ix_telemetry_fact_prompts_user_time",
        "telemetry_fact_prompts",
        ["user_id", sa.text("occurred_at DESC")],
    )
    op.create_index(
        "ix_telemetry_fact_prompts_time",
        "telemetry_fact_prompts",
        [sa.text("occurred_at DESC")],
    )

    # ------------------------------------------------------------------ questions
    op.create_table(
        "telemetry_fact_agent_questions",
        sa.Column("session_id", uuid, nullable=False),
        sa.Column("source_event_id", uuid, nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("occurred_at", tstz, nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("tool_name", sa.Text(), nullable=False),
        sa.Column("tool_call_id", sa.Text(), nullable=True),
        sa.Column("is_plan_approval", sa.Boolean(), nullable=False),
        sa.Column("in_subagent", sa.Boolean(), nullable=False),
        sa.Column("session_class", sa.Text(), nullable=False),
        sa.Column("repo_label", sa.Text(), nullable=False),
        sa.Column("questions", sa.Integer(), nullable=False),
        sa.Column("options", sa.Integer(), nullable=False),
        sa.Column("answered", sa.Boolean(), nullable=False),
        sa.Column("answered_at", tstz, nullable=True),
        sa.Column("answer_latency_sec", sa.Float(), nullable=True),
        sa.Column("rejected", sa.Boolean(), nullable=False),
        sa.Column("answer_chars", sa.Integer(), nullable=False),
        sa.Column("picked_first_option", sa.Boolean(), nullable=False),
        sa.Column("custom_answer", sa.Boolean(), nullable=False),
        sa.Column("question_preview", sa.Text(), nullable=False, server_default=""),
        sa.Column("answer_preview", sa.Text(), nullable=False, server_default=""),
        sa.CheckConstraint(
            _in_list("session_class", SESSION_CLASSES),
            name="ck_telemetry_fact_agent_questions_class",
        ),
        sa.PrimaryKeyConstraint(
            "session_id", "source_event_id", name="pk_telemetry_fact_agent_questions"
        ),
    )
    _session_fk("telemetry_fact_agent_questions")
    op.create_index(
        "ix_telemetry_fact_agent_questions_user_time",
        "telemetry_fact_agent_questions",
        ["user_id", sa.text("occurred_at DESC")],
    )

    # ------------------------------------------------------------------ hourly
    op.create_table(
        "telemetry_productivity_hourly",
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("hour", tstz, nullable=False, comment="UTC hour start."),
        *[
            sa.Column(m, sa.Integer(), nullable=False, server_default="0")
            for m in HOURLY_INT_METRICS
        ],
        *[
            sa.Column(m, sa.Float(), nullable=False, server_default="0")
            for m in HOURLY_FLOAT_METRICS
        ],
        sa.Column("computed_at", tstz, nullable=False, server_default=now),
        sa.PrimaryKeyConstraint("user_id", "hour", name="pk_telemetry_productivity_hourly"),
    )
    op.create_index(
        "ix_telemetry_productivity_hourly_hour",
        "telemetry_productivity_hourly",
        [sa.text("hour DESC")],
    )

    # ------------------------------------------------------------------ identities
    op.create_table(
        "telemetry_productivity_github_identities",
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("github_login", sa.Text(), nullable=False),
        sa.Column("updated_by", sa.String(36), nullable=True),
        sa.Column("updated_at", tstz, nullable=False, server_default=now),
        sa.PrimaryKeyConstraint("user_id", name="pk_telemetry_productivity_github_identities"),
    )

    # ------------------------------------------------------------------ state
    op.create_table(
        "telemetry_productivity_state",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("value_at", tstz, nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=True),
        sa.Column("updated_at", tstz, nullable=False, server_default=now),
        sa.PrimaryKeyConstraint("key", name="pk_telemetry_productivity_state"),
    )


def downgrade() -> None:
    if not _is_postgres():
        return
    op.drop_table("telemetry_productivity_state")
    op.drop_table("telemetry_productivity_github_identities")
    op.drop_index(
        "ix_telemetry_productivity_hourly_hour", table_name="telemetry_productivity_hourly"
    )
    op.drop_table("telemetry_productivity_hourly")
    for table in (
        "telemetry_fact_agent_questions",
        "telemetry_fact_prompts",
        "telemetry_fact_productivity_sessions",
    ):
        op.drop_constraint(f"fk_{table}_session", table, type_="foreignkey")
        op.drop_table(table)
