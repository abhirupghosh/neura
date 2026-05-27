"""Add ``parent_id`` column to ``linear_issues``.

Revision ID: 039_linear_issues_parent_id
Revises: 038_ticket_progress_slack_thread
Create Date: 2026-05-27

Linear epics have sub-issues. The ``linear_issues`` cache had no way to
record that relationship, so ``GET /api/tickets/{id}/board`` always
returned an empty ``sub_issues`` list — even for an epic with five
visible children on Linear. The endpoint already runs
``SELECT * FROM linear_issues WHERE parent_id = %s`` (with a defensive
try/except), so the column it expects just needs to exist + be
populated by the webhook.

This migration is additive and reversible:

* Add ``parent_id VARCHAR(100) NULL`` (no FK — Linear can return a
  parent reference before the parent row is cached, so a hard FK would
  reject otherwise-valid upserts).
* Index on ``parent_id`` to keep the sub-issue lookup fast.

Postgres-only — alembic env rejects non-Postgres URLs, but we guard
on dialect for unit-test parity with sibling migrations.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "039_linear_issues_parent_id"
down_revision = "038_ticket_progress_slack_thread"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    op.add_column("linear_issues", sa.Column("parent_id", sa.String(100), nullable=True))
    op.create_index("idx_li_parent_id", "linear_issues", ["parent_id"])


def downgrade() -> None:
    if not _is_postgres():
        return
    op.drop_index("idx_li_parent_id", table_name="linear_issues")
    op.drop_column("linear_issues", "parent_id")
