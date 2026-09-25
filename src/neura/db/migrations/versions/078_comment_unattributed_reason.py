"""Why a review comment has no originating session (Project 033, commit attribution).

Revision ID: 078_comment_unattributed_reason
Revises: 077_github_pr_comment_objective
Create Date: 2026-09-25

``github_pr_comment_objective_queue.unattributed_reason`` — set on
``state='no_session'`` rows by
:func:`neura.telemetry.originating_sessions.explain_unattributed`:
``written_by_hand`` (the ``post-commit`` hook saw the commit made with no
agent), ``author_no_telemetry``, ``bot``, ``tool_not_captured`` (an agent made
the commit but none of its human-steered sessions is in telemetry) or
``no_match``. ``NULL`` on ``retry`` rows and on rows queued before this
migration (the daily ``no_session`` recheck fills them in).

``github_pr_comment_objective.link_rule`` keeps its free-text column: the new
rules (``trailer``, ``commit_log``, ``sha_output`` — each optionally ``@line`` —
and ``fuzzy``) need no DDL.

Nullable ``ADD COLUMN`` + ``CHECK ... NOT VALID`` are catalog-only; the queue
is written by the hourly job only, but the upgrade still runs under a short
``lock_timeout`` like ``077``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "078_comment_unattributed_reason"
down_revision = "077_github_pr_comment_objective"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT = "5s"
_TABLE = "github_pr_comment_objective_queue"
_REASONS = ("written_by_hand", "author_no_telemetry", "bot", "tool_not_captured", "no_match")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    op.add_column(_TABLE, sa.Column("unattributed_reason", sa.Text(), nullable=True))
    reasons = ", ".join(f"'{r}'" for r in _REASONS)
    op.execute(
        sa.text(
            f"ALTER TABLE {_TABLE} ADD CONSTRAINT ck_{_TABLE}_reason "
            f"CHECK (unattributed_reason IS NULL OR unattributed_reason IN ({reasons})) NOT VALID"
        )
    )
    op.execute(sa.text(f"ALTER TABLE {_TABLE} VALIDATE CONSTRAINT ck_{_TABLE}_reason"))


def downgrade() -> None:
    if not _is_postgres():
        return
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    op.execute(sa.text(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS ck_{_TABLE}_reason"))
    op.drop_column(_TABLE, "unattributed_reason")
