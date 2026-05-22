"""Add Langfuse correlation IDs to conversation messages.

Revision ID: 033_msg_langfuse_ids
Revises: 032_edges_pr_linear_lookup_index
Create Date: 2026-05-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "033_msg_langfuse_ids"
down_revision = "032_edges_pr_linear_lookup_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_messages",
        sa.Column("langfuse_trace_id", sa.String(32), nullable=True),
    )
    op.add_column(
        "conversation_messages",
        sa.Column("langfuse_observation_id", sa.String(16), nullable=True),
    )
    op.create_index(
        "idx_conversation_messages_langfuse_trace",
        "conversation_messages",
        ["langfuse_trace_id"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = {ix["name"] for ix in inspector.get_indexes("conversation_messages")}
    if "idx_conversation_messages_langfuse_trace" in existing:
        op.drop_index(
            "idx_conversation_messages_langfuse_trace",
            table_name="conversation_messages",
        )
    op.drop_column("conversation_messages", "langfuse_observation_id")
    op.drop_column("conversation_messages", "langfuse_trace_id")
