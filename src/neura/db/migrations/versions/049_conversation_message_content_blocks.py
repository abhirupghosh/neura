"""Add ordered ``content_blocks`` to conversation messages.

Revision ID: 049
Revises: 048
Create Date: 2026-05-28

Background
----------

Assistant chat messages persist their visible output as two flattened
columns: ``content`` (a single joined markdown string) and ``tool_calls``
(a flat ordered list of ``tool.start`` / ``tool.result`` dicts). That
flattening loses the *relative position* of text versus tool calls, so the
UI cannot faithfully re-render an interleaved turn after a page reload.

This migration adds a NULLABLE ``content_blocks`` JSON column that stores an
ordered, one-entry-per-segment representation in model-emission order:

* text block:  ``{"type": "text", "text": "<markdown>"}``
* tool block:  ``{"type": "tool_call", "call_id": ..., "tool_name": ...,
  "arguments": {...}, "result": <any|null>, "error": {...}|null}``

The column is purely additive — ``content`` and ``tool_calls`` are unchanged
(grounding/brief extraction and Slack still depend on them). Messages that
predate this feature keep ``content_blocks IS NULL`` for backward compat.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "049"
down_revision = "048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_messages",
        sa.Column(
            "content_blocks",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("conversation_messages", "content_blocks")
