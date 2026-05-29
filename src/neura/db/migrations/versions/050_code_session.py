"""Add the Background Coding Harness tables (project 015, P1).

Revision ID: 050
Revises: 049
Create Date: 2026-05-29

P1 (vertical slice) of project 015 (Background Coding Harness). Per the
project spec ``docs/projects/015-background-coding-harness/spec.md``
§Scope (the Data layer row) and the governing ADR-0022 (Modal data plane
+ orchestrator-as-control-plane), this migration ships:

* ``code_sessions`` — one row per background coding session. Tracks the
  triggering actor (``actor_user_id`` — sessions run on the actor's Codex
  subscription, PRs attributed to them; spec §Per-user Codex
  credentials), the trigger source, the target repo/branch, the selected
  in-sandbox runtime, the lifecycle status, the Modal sandbox/snapshot
  handles, the orchestrator ``claim_token``, the resulting ``pr_url``, the
  per-task model selection (``model_config``), the cost signal
  (``cost_usd``), and a structured ``error`` payload.
* ``code_session_events`` — append-only per-session event log. ``seq`` is
  a monotonic 0-based counter scoped to ``session_id`` (assigned by the
  repository inside a transaction); ``uq_code_session_events_seq`` is the
  DB-side backstop guaranteeing one row per ``(session_id, seq)``.

Interpretation notes (documented per "make a reasonable choice and
document it"):

1. **Enum encoding.** ``trigger_source`` / ``runtime`` / ``status`` are
   stored as ``TEXT`` + ``CHECK`` constraints rather than native
   Postgres ``ENUM`` types — mirroring ``automations.scope`` (migration
   041). This keeps adding a value (e.g. a new runtime in P2) a one-line
   constraint swap rather than a transactional ``ALTER TYPE``.
2. **UUID FKs.** ``actor_user_id`` references ``users.id``, which is
   ``VARCHAR(36)`` (migration 004) — so ``actor_user_id`` is
   ``String(36)`` to match, exactly as ``automations.owner_user_id``
   does. ``code_sessions.id`` and ``code_session_events.id`` are real
   ``UUID`` columns with ``gen_random_uuid()`` server defaults.
3. **linear_issue_id type.** Stored as ``TEXT`` (Linear issue identifiers
   are opaque strings, e.g. ``NEURA-638``); indexed for ``get_by_linear_issue``.

Postgres-only — guarded by ``_is_postgres()``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "050"
down_revision = "049"
branch_labels = None
depends_on = None

_TRIGGER_SOURCES = ("linear", "slack", "cron", "manual")
_RUNTIMES = ("codex", "opencode", "pi", "claude")
_STATUSES = (
    "pending",
    "dispatched",
    "running",
    "pushed",
    "in_review",
    "failed",
    "released",
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


def upgrade() -> None:
    if not _is_postgres():
        return

    # ------------------------------------------------------------------
    # code_sessions
    # ------------------------------------------------------------------
    op.create_table(
        "code_sessions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("actor_user_id", sa.String(36), nullable=False),
        sa.Column("trigger_source", sa.Text(), nullable=False),
        sa.Column("linear_issue_id", sa.Text(), nullable=True),
        sa.Column("repo_full_name", sa.Text(), nullable=False),
        sa.Column("branch", sa.Text(), nullable=True),
        sa.Column(
            "runtime",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'codex'"),
        ),
        sa.Column(
            "status",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("sandbox_id", sa.Text(), nullable=True),
        sa.Column("snapshot_id", sa.Text(), nullable=True),
        sa.Column("claim_token", sa.Text(), nullable=True),
        sa.Column("pr_url", sa.Text(), nullable=True),
        sa.Column("model_config", postgresql.JSONB(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("error", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            _in_list("trigger_source", _TRIGGER_SOURCES),
            name="ck_code_sessions_trigger_source",
        ),
        sa.CheckConstraint(
            _in_list("runtime", _RUNTIMES),
            name="ck_code_sessions_runtime",
        ),
        sa.CheckConstraint(
            _in_list("status", _STATUSES),
            name="ck_code_sessions_status",
        ),
    )
    # NOTE: actor_user_id holds the *trigger identity*, which in P1 is an
    # EXTERNAL id (Linear assignee UUID, Slack user id, …), NOT a Neura
    # users.id. So there is intentionally no FK to users here — a FK would
    # reject every Linear-triggered insert. Mapping the external identity to a
    # Neura user (for per-user Codex spend / attribution) is P2 work (NEURA-639).
    op.create_index(
        "ix_code_sessions_actor",
        "code_sessions",
        ["actor_user_id"],
    )
    op.create_index(
        "ix_code_sessions_status",
        "code_sessions",
        ["status"],
    )
    # Latest-session-per-issue lookup (get_by_linear_issue); only rows that
    # carry an issue id participate.
    op.execute(
        "CREATE INDEX ix_code_sessions_linear_issue "
        "ON code_sessions (linear_issue_id, created_at DESC) "
        "WHERE linear_issue_id IS NOT NULL"
    )

    # ------------------------------------------------------------------
    # code_session_events
    # ------------------------------------------------------------------
    op.create_table(
        "code_session_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "ts",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint(
            "session_id",
            "seq",
            name="uq_code_session_events_seq",
        ),
    )
    op.create_foreign_key(
        "fk_code_session_events_session",
        "code_session_events",
        "code_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )
    # Replay order — list_events orders by seq within a session.
    op.create_index(
        "ix_code_session_events_session_seq",
        "code_session_events",
        ["session_id", "seq"],
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_index(
        "ix_code_session_events_session_seq",
        table_name="code_session_events",
    )
    op.drop_constraint(
        "fk_code_session_events_session",
        "code_session_events",
        type_="foreignkey",
    )
    op.drop_table("code_session_events")

    op.execute("DROP INDEX IF EXISTS ix_code_sessions_linear_issue")
    op.drop_index("ix_code_sessions_status", table_name="code_sessions")
    op.drop_index("ix_code_sessions_actor", table_name="code_sessions")
    op.drop_table("code_sessions")
