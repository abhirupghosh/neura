"""Add the Neura To-Do Layer tables (project 016, v1).

Revision ID: 051
Revises: 050
Create Date: 2026-05-29

v1 of project 016 (Neura To-Do Layer). Per the project spec
``docs/projects/016-neura-todo-layer/spec.md`` §The schema (the "aha")
and the "v1 migration scope" block, this migration ships exactly four
tables — the event-sourced commitment spine, mirroring the
``code_session`` + ``code_session_events`` projection + append-only-log
pattern established by migration 050:

* ``todos`` — current-state projection (what reads hit). ``status`` is a
  ``TEXT`` + ``CHECK`` column over
  ``(suggested|active|snoozed|done|dismissed)``. ``priority_score`` is
  deliberately **absent**: it is computed at read time as a fold over
  ``todo_priority_factors`` so the time-dependent deadline-proximity input
  never goes stale. ``completed_at`` / ``completed_by`` ARE columns on the
  projection but are written by the repository as a derivation of the
  terminal ``completed`` / ``dismissed`` event. ``parent_todo_id`` and
  ``project_id`` are nullable forward-compat columns (sub-tasks / projects
  are deferred); ``parent_todo_id`` self-FKs ``todos.id``.
* ``todo_events`` — append-only per-todo event log = source of truth.
  ``seq`` is a monotonic 0-based counter scoped to ``todo_id`` (assigned by
  the repository inside the SAME transaction as the projection write, so
  log and projection never drift); ``uq_todo_events_seq`` is the DB-side
  backstop guaranteeing one row per ``(todo_id, seq)``. ``actor`` is
  ``TEXT`` + ``CHECK`` over ``(user|neura|system)``; ``payload`` is JSONB.
* ``todo_sources`` — MANY per todo → multi-source merge + dedup (dedup
  deferred). ``source_type`` is ``TEXT`` + ``CHECK``; ``raw_excerpt`` is
  owner-scoped.
* ``todo_priority_factors`` — recomputable urgency × importance inputs.
  v1 populates only ``deadline_proximity``; ``factor_type`` is ``TEXT`` +
  ``CHECK``. ``value`` / ``weight`` are ``NUMERIC`` Decimals.

``todo_links`` / ``todo_tags`` / ``todo_tag_links`` / ``todo_projects``
are deferred to later additive migrations and intentionally NOT shipped
here.

Interpretation notes (documented per "make a reasonable choice and
document it"):

1. **Enum encoding.** ``status`` / ``kind`` / ``actor`` / ``source_type``
   / ``factor_type`` are ``TEXT`` + ``CHECK`` constraints, NOT native
   Postgres ``ENUM`` types — mirroring ``automations.scope`` (041) and
   ``code_sessions.status`` (050). Adding a value is a one-line constraint
   swap, not a transactional ``ALTER TYPE``.
2. **owner_user_id type / FK.** ``users.id`` is ``VARCHAR(36)`` (migration
   004) so ``owner_user_id`` is ``String(36)`` with a real FK to
   ``users.id`` — privacy is owner-scoped at the data layer and the
   to-do's owner must be a real Neura user (unlike ``code_sessions``,
   whose actor is an external trigger identity, so it carried no FK).
3. **UUID PKs / FKs.** ``todos.id`` and the three child PKs are real
   ``UUID`` columns with ``gen_random_uuid()`` server defaults. Child
   tables FK ``todos.id`` ``ON DELETE CASCADE``. ``parent_todo_id`` is a
   nullable self-FK ``ON DELETE SET NULL`` (deferred sub-tasks).

Postgres-only — guarded by ``_is_postgres()``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "051"
down_revision = "050"
branch_labels = None
depends_on = None

_STATUSES = ("suggested", "active", "snoozed", "done", "dismissed")
_EVENT_KINDS = (
    "captured",
    "inferred",
    "confirmed",
    "edited",
    "due_set",
    "reprioritized",
    "snoozed",
    "factor_observed",
    "attachment_added",
    "promoted_to_linear",
    "action_taken",
    "completed",
    "dismissed",
)
_ACTORS = ("user", "neura", "system")
_SOURCE_TYPES = ("slack", "notion", "linear", "manual", "gmail", "calendar")
_FACTOR_TYPES = (
    "deadline_proximity",
    "requester_seniority",
    "explicit_urgency",
    "blocking_others",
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
    # todos — current-state projection
    # ------------------------------------------------------------------
    op.create_table(
        "todos",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("owner_user_id", sa.String(36), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'suggested'"),
        ),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "due_is_inferred",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("defer_until", sa.DateTime(timezone=True), nullable=True),
        # NOTE: priority_score is intentionally NOT a column — it is a
        # read-time fold over todo_priority_factors (deadline-proximity is
        # time-dependent and must never be stored stale).
        sa.Column("confidence", sa.Numeric(4, 3), nullable=True),
        sa.Column(
            "parent_todo_id",
            postgresql.UUID(as_uuid=False),
            nullable=True,
        ),
        # project_id forward-compat (todo_projects deferred) — plain UUID,
        # no FK target table exists yet.
        sa.Column("project_id", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_by", sa.String(36), nullable=True),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_todos_owner",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_todo_id"],
            ["todos.id"],
            name="fk_todos_parent",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            _in_list("status", _STATUSES),
            name="ck_todos_status",
        ),
    )
    # Owner-scoped open-list lookup (the default read): owner + status,
    # freshest first.
    op.create_index(
        "ix_todos_owner_status",
        "todos",
        ["owner_user_id", "status", "created_at"],
    )
    # Due-date ordering for the overdue/upcoming brief blocks; only rows
    # that carry a due date participate.
    op.execute(
        "CREATE INDEX ix_todos_owner_due ON todos (owner_user_id, due_at) WHERE due_at IS NOT NULL"
    )

    # ------------------------------------------------------------------
    # todo_events — append-only log (source of truth)
    # ------------------------------------------------------------------
    op.create_table(
        "todo_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "todo_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("actor_user_id", sa.String(36), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            _in_list("kind", _EVENT_KINDS),
            name="ck_todo_events_kind",
        ),
        sa.CheckConstraint(
            _in_list("actor", _ACTORS),
            name="ck_todo_events_actor",
        ),
        sa.UniqueConstraint("todo_id", "seq", name="uq_todo_events_seq"),
    )
    op.create_foreign_key(
        "fk_todo_events_todo",
        "todo_events",
        "todos",
        ["todo_id"],
        ["id"],
        ondelete="CASCADE",
    )
    # Replay order — list_events orders by seq within a todo.
    op.create_index(
        "ix_todo_events_todo_seq",
        "todo_events",
        ["todo_id", "seq"],
    )

    # ------------------------------------------------------------------
    # todo_sources — many per todo (multi-source merge)
    # ------------------------------------------------------------------
    op.create_table(
        "todo_sources",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "todo_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=True),
        sa.Column("raw_excerpt", sa.Text(), nullable=True),
        sa.Column("captured_via", sa.Text(), nullable=True),
        sa.Column(
            "captured_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            _in_list("source_type", _SOURCE_TYPES),
            name="ck_todo_sources_source_type",
        ),
    )
    op.create_foreign_key(
        "fk_todo_sources_todo",
        "todo_sources",
        "todos",
        ["todo_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_todo_sources_todo",
        "todo_sources",
        ["todo_id"],
    )

    # ------------------------------------------------------------------
    # todo_priority_factors — recomputable urgency × importance inputs
    # ------------------------------------------------------------------
    op.create_table(
        "todo_priority_factors",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "todo_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column("factor_type", sa.Text(), nullable=False),
        sa.Column("value", sa.Numeric(12, 6), nullable=False),
        sa.Column(
            "weight",
            sa.Numeric(12, 6),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            _in_list("factor_type", _FACTOR_TYPES),
            name="ck_todo_priority_factors_factor_type",
        ),
    )
    op.create_foreign_key(
        "fk_todo_priority_factors_todo",
        "todo_priority_factors",
        "todos",
        ["todo_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_todo_priority_factors_todo",
        "todo_priority_factors",
        ["todo_id"],
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_index(
        "ix_todo_priority_factors_todo",
        table_name="todo_priority_factors",
    )
    op.drop_constraint(
        "fk_todo_priority_factors_todo",
        "todo_priority_factors",
        type_="foreignkey",
    )
    op.drop_table("todo_priority_factors")

    op.drop_index("ix_todo_sources_todo", table_name="todo_sources")
    op.drop_constraint(
        "fk_todo_sources_todo",
        "todo_sources",
        type_="foreignkey",
    )
    op.drop_table("todo_sources")

    op.drop_index("ix_todo_events_todo_seq", table_name="todo_events")
    op.drop_constraint(
        "fk_todo_events_todo",
        "todo_events",
        type_="foreignkey",
    )
    op.drop_table("todo_events")

    op.execute("DROP INDEX IF EXISTS ix_todos_owner_due")
    op.drop_index("ix_todos_owner_status", table_name="todos")
    op.drop_table("todos")
