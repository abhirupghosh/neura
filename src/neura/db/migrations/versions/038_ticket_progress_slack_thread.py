"""Add Slack/Linear mirror columns to agent_orchestrator.ticket_progress.

Revision ID: 038_ticket_progress_slack_thread
Revises: 037_agent_orchestrator
Create Date: 2026-05-26

Phase 3 of project 013 (MCP Ticket Orchestration / NEU-4). Each
``ticket_progress`` row gains optional mirror-state columns so the
fan-out coroutine in :mod:`neura.agent_orchestrator.orchestrator_mcp`
can record where the row landed in Linear (comment id) and Slack
(channel + thread_ts), plus boolean flags for at-a-glance mirroring
state.

Columns added (all on ``agent_orchestrator.ticket_progress``):

* ``slack_thread_ts TEXT NULL`` — the ``message_ts`` of the first DM
  posted for ``(linear_issue_id, claim_token)`` within a 60s
  coalescing window. Follow-up progress within the same window threads
  under this ts.
* ``slack_channel TEXT NULL`` — DM channel id resolved from the
  Linear assignee's email (``conversations.open``).
* ``linear_comment_id TEXT NULL`` — the Linear comment id returned by
  ``commentCreate``. Stored so we can update / delete in later phases.
* ``mirrored_to_linear BOOLEAN NOT NULL DEFAULT false`` — flips true
  iff the Linear comment write succeeded.
* ``mirrored_to_slack BOOLEAN NOT NULL DEFAULT false`` — flips true
  iff the Slack DM post succeeded.

All columns are reversible — ``downgrade()`` drops them in the inverse
order. The schema-creation block is guarded on dialect so the module
can be imported by SQLite-shaped unit tests without raising.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "038_ticket_progress_slack_thread"
down_revision = "037_agent_orchestrator"
branch_labels = None
depends_on = None


SCHEMA = "agent_orchestrator"
TABLE = "ticket_progress"


def _is_postgres() -> bool:
    """Return True iff the active dialect is Postgres.

    Mirrors migration 037's defense-in-depth gate so the module imports
    cleanly under SQLite-shaped unit tests.
    """
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.add_column(
        TABLE,
        sa.Column("slack_thread_ts", sa.Text(), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        TABLE,
        sa.Column("slack_channel", sa.Text(), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        TABLE,
        sa.Column("linear_comment_id", sa.Text(), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        TABLE,
        sa.Column(
            "mirrored_to_linear",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        schema=SCHEMA,
    )
    op.add_column(
        TABLE,
        sa.Column(
            "mirrored_to_slack",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    # Drop in inverse order of upgrade so the catalog mirrors the
    # add_column sequence.
    op.drop_column(TABLE, "mirrored_to_slack", schema=SCHEMA)
    op.drop_column(TABLE, "mirrored_to_linear", schema=SCHEMA)
    op.drop_column(TABLE, "linear_comment_id", schema=SCHEMA)
    op.drop_column(TABLE, "slack_channel", schema=SCHEMA)
    op.drop_column(TABLE, "slack_thread_ts", schema=SCHEMA)
