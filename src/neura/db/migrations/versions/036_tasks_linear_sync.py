"""Add Linear-sync columns and indexes to the tasks table.

Revision ID: 036_tasks_linear_sync
Revises: 035_files
Create Date: 2026-05-13

Foundation migration for the tasks + Linear bidirectional sync stack
(see docs/designs/tasks-linear-sync-stacked-prs.md). This revision is
schema-only: it adds the columns the project-scoped task CRUD (PR 2)
and the Linear sync module (PR 4) will populate. No data is rewritten —
existing rows keep ``sync_status='local'`` as the default.

Columns added
-------------
``linear_issue_id``
    Stable UUID Linear assigns to the issue. Unique when present; NULL
    while the task is purely local.
``linear_issue_identifier``
    Human-readable handle like ``ABC-123``. Indexed indirectly via the
    unique constraint on ``linear_issue_id``.
``linear_url``
    Full canonical URL into the Linear workspace. Up to 500 chars so we
    can hold deep links that include filters.
``linear_workflow_state_id`` / ``linear_workflow_state_type``
    The Linear workflow-state UUID **and** its denormalized type
    (``triage|backlog|unstarted|started|completed|canceled``). The type
    is denormalized intentionally so the kanban "hide canceled" filter
    runs without a JOIN against ``linear_workflow_states``.
``sync_status``
    Enum-in-code (``local|synced|syncing|sync_error``) tracking the
    Neura↔Linear sync lifecycle. Defaults to ``local`` so pre-existing
    rows do not look pending.
``sync_error_message``
    Free-form error string captured when the last push to Linear
    failed. Cleared by ``set_sync_state`` on the next success.
``linear_synced_at``
    Last successful sync timestamp. NULL for rows that never reached
    Linear.
``assignee_email`` / ``assignee_linear_user_id``
    Richer assignee tracking that the legacy ``assignee`` column cannot
    express. Email is the primary key for matching; the Linear user UUID
    is captured opportunistically when we have it.
``status_detail``
    Carries the precise Linear state (``canceled``, ``triage``, etc.)
    independent of the coarser Neura status. Used by the canceled
    toggle UX in the kanban.

Indexes added
-------------
``uq_tasks_linear_issue_id``
    UNIQUE — guarantees at most one Neura task mirrors any Linear issue.
``ix_tasks_project_status``
    Drives the project kanban query
    (``WHERE project_id=? AND status=?``).
``ix_tasks_sync_status``
    Drives the operator queue that surfaces tasks stuck in
    ``syncing`` / ``sync_error``.

Both Postgres and MySQL apply the same columns; ``sync_error_message``
uses dialect-aware text typing so MEDIUMTEXT is used on MySQL.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "036_tasks_linear_sync"
down_revision = "035_files"
branch_labels = None
depends_on = None


def _long_text() -> sa.Text:
    return sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql")


def upgrade() -> None:
    op.add_column("tasks", sa.Column("linear_issue_id", sa.String(36), nullable=True))
    op.add_column("tasks", sa.Column("linear_issue_identifier", sa.String(40), nullable=True))
    op.add_column("tasks", sa.Column("linear_url", sa.String(500), nullable=True))
    op.add_column("tasks", sa.Column("linear_workflow_state_id", sa.String(36), nullable=True))
    op.add_column("tasks", sa.Column("linear_workflow_state_type", sa.String(20), nullable=True))
    op.add_column(
        "tasks",
        sa.Column(
            "sync_status",
            sa.String(20),
            nullable=False,
            server_default="local",
        ),
    )
    op.add_column("tasks", sa.Column("sync_error_message", _long_text(), nullable=True))
    op.add_column("tasks", sa.Column("linear_synced_at", sa.DateTime, nullable=True))
    op.add_column("tasks", sa.Column("assignee_email", sa.String(255), nullable=True))
    op.add_column("tasks", sa.Column("assignee_linear_user_id", sa.String(36), nullable=True))
    op.add_column("tasks", sa.Column("status_detail", sa.String(40), nullable=True))

    op.create_index(
        "uq_tasks_linear_issue_id",
        "tasks",
        ["linear_issue_id"],
        unique=True,
    )
    op.create_index(
        "ix_tasks_project_status",
        "tasks",
        ["project_id", "status"],
    )
    op.create_index(
        "ix_tasks_sync_status",
        "tasks",
        ["sync_status"],
    )


def downgrade() -> None:
    op.drop_index("ix_tasks_sync_status", table_name="tasks")
    op.drop_index("ix_tasks_project_status", table_name="tasks")
    op.drop_index("uq_tasks_linear_issue_id", table_name="tasks")

    op.drop_column("tasks", "status_detail")
    op.drop_column("tasks", "assignee_linear_user_id")
    op.drop_column("tasks", "assignee_email")
    op.drop_column("tasks", "linear_synced_at")
    op.drop_column("tasks", "sync_error_message")
    op.drop_column("tasks", "sync_status")
    op.drop_column("tasks", "linear_workflow_state_type")
    op.drop_column("tasks", "linear_workflow_state_id")
    op.drop_column("tasks", "linear_url")
    op.drop_column("tasks", "linear_issue_identifier")
    op.drop_column("tasks", "linear_issue_id")
