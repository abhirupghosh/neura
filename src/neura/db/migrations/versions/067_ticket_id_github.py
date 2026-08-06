"""Rename linear_issue_id → ticket_id; add github trigger_source.

Revision ID: 067_ticket_id_github
Revises: 066_github_issues_cache
Create Date: 2026-08-05

Phase C of the GitHub Issues cutover (Linear → GitHub Issues):

* ``agent_orchestrator.ticket_*`` tables: rename ``linear_issue_id`` to
  ``ticket_id``. Values are preserved as-is (legacy Linear ids remain
  opaque strings until purge). Canonical new format is
  ``owner/repo#number`` (e.g. ``abhirupghosh/neura#42``).
* ``code_sessions.linear_issue_id`` → ``ticket_id``; index renamed.
* ``code_sessions.trigger_source`` CHECK widened to include ``github``
  (keep ``linear`` for the dual-path period).

Postgres-only. Indexes/constraints that reference the renamed column
follow automatically in PostgreSQL.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "067_ticket_id_github"
down_revision = "066_github_issues_cache"
branch_labels = None
depends_on = None

SCHEMA = "agent_orchestrator"

_ORCHESTRATOR_TABLES = (
    "ticket_claim",
    "ticket_repos",
    "ticket_progress",
    "ticket_question",
    "ticket_learning",
)

_TRIGGER_SOURCES_OLD = ("linear", "slack", "cron", "manual")
_TRIGGER_SOURCES_NEW = ("linear", "slack", "cron", "manual", "github")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _column_exists(schema: str | None, table: str, column: str) -> bool:
    bind = op.get_bind()
    row = bind.execute(
        sa.text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = :schema AND table_name = :table "
            "  AND column_name = :column"
        ),
        {"schema": schema or "public", "table": table, "column": column},
    ).first()
    return row is not None


def _rename_column(schema: str | None, table: str, old: str, new: str) -> None:
    if not _column_exists(schema, table, old):
        return
    if _column_exists(schema, table, new):
        return
    schema_prefix = f"{schema}." if schema else ""
    op.execute(sa.text(f'ALTER TABLE {schema_prefix}{table} RENAME COLUMN "{old}" TO "{new}"'))


def upgrade() -> None:
    if not _is_postgres():
        return

    for table in _ORCHESTRATOR_TABLES:
        _rename_column(SCHEMA, table, "linear_issue_id", "ticket_id")

    # Partial unique / BTREE index names still say "issue" — fine. The
    # column reference inside the index expression follows the rename.

    # code_sessions
    _rename_column(None, "code_sessions", "linear_issue_id", "ticket_id")

    # Rename the partial index if it still uses the old name.
    op.execute(
        sa.text(
            "ALTER INDEX IF EXISTS ix_code_sessions_linear_issue RENAME TO ix_code_sessions_ticket"
        )
    )
    # Recreate with correct column expression if the rename left an
    # empty/missing index (fresh envs that ran 050 then 067).
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_code_sessions_ticket "
            "ON code_sessions (ticket_id, created_at DESC) "
            "WHERE ticket_id IS NOT NULL"
        )
    )

    # Widen trigger_source CHECK to include "github".
    op.execute(
        sa.text(
            "ALTER TABLE code_sessions DROP CONSTRAINT IF EXISTS ck_code_sessions_trigger_source"
        )
    )
    allowed = ", ".join(f"'{v}'" for v in _TRIGGER_SOURCES_NEW)
    op.execute(
        sa.text(
            f"ALTER TABLE code_sessions ADD CONSTRAINT ck_code_sessions_trigger_source "
            f"CHECK (trigger_source IN ({allowed}))"
        )
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    # Drop github-triggered sessions before re-adding the narrower CHECK
    # so a production rollback after GitHub dispatches does not fail.
    op.execute(sa.text("DELETE FROM code_sessions WHERE trigger_source = 'github'"))
    op.execute(
        sa.text(
            "ALTER TABLE code_sessions DROP CONSTRAINT IF EXISTS ck_code_sessions_trigger_source"
        )
    )
    allowed = ", ".join(f"'{v}'" for v in _TRIGGER_SOURCES_OLD)
    op.execute(
        sa.text(
            f"ALTER TABLE code_sessions ADD CONSTRAINT ck_code_sessions_trigger_source "
            f"CHECK (trigger_source IN ({allowed}))"
        )
    )

    op.execute(sa.text("DROP INDEX IF EXISTS ix_code_sessions_ticket"))
    _rename_column(None, "code_sessions", "ticket_id", "linear_issue_id")
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_code_sessions_linear_issue "
            "ON code_sessions (linear_issue_id, created_at DESC) "
            "WHERE linear_issue_id IS NOT NULL"
        )
    )

    for table in reversed(_ORCHESTRATOR_TABLES):
        _rename_column(SCHEMA, table, "ticket_id", "linear_issue_id")
