"""Add chat response feedback storage.

Revision ID: 034_msg_feedback
Revises: 033_msg_langfuse_ids
Create Date: 2026-05-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "034_msg_feedback"
down_revision = "033_msg_langfuse_ids"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_messages",
        sa.Column("slack_channel", sa.String(32), nullable=True),
    )
    op.add_column(
        "conversation_messages",
        sa.Column("slack_message_ts", sa.String(32), nullable=True),
    )
    op.add_column(
        "conversation_messages",
        sa.Column("slack_thread_ts", sa.String(32), nullable=True),
    )
    op.create_index(
        "idx_conversation_messages_slack",
        "conversation_messages",
        ["slack_channel", "slack_message_ts"],
    )

    op.create_table(
        "conversation_message_feedback",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("conversation_id", sa.BigInteger, nullable=False),
        sa.Column("message_id", sa.BigInteger, nullable=False),
        sa.Column("user_id", sa.String(36), nullable=True),
        sa.Column("external_user_id", sa.String(128), nullable=True),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("value", sa.String(16), nullable=False),
        sa.Column("score", sa.SmallInteger, nullable=False),
        sa.Column("comment", sa.Text, nullable=True),
        sa.Column("slack_channel", sa.String(32), nullable=True),
        sa.Column("slack_message_ts", sa.String(32), nullable=True),
        sa.Column("slack_thread_ts", sa.String(32), nullable=True),
        sa.Column("slack_reaction", sa.String(64), nullable=True),
        sa.Column("langfuse_trace_id", sa.String(64), nullable=True),
        sa.Column("langfuse_observation_id", sa.String(64), nullable=True),
        sa.Column("langfuse_score_id", sa.String(128), nullable=True),
        sa.Column(
            "metadata",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name="fk_cmf_conversation",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["conversation_messages.id"],
            name="fk_cmf_message",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_cmf_user",
            ondelete="SET NULL",
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_index(
        "idx_cmf_message_created",
        "conversation_message_feedback",
        ["message_id", "created_at"],
    )
    op.create_index(
        "idx_cmf_langfuse_trace",
        "conversation_message_feedback",
        ["langfuse_trace_id"],
    )
    op.create_index(
        "idx_cmf_slack_message",
        "conversation_message_feedback",
        ["slack_channel", "slack_message_ts"],
    )

    _ensure_slack_reactions_read_scope()


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("conversation_message_feedback"):
        feedback_indexes = {
            ix["name"] for ix in inspector.get_indexes("conversation_message_feedback")
        }
        for name in (
            "idx_cmf_slack_message",
            "idx_cmf_langfuse_trace",
            "idx_cmf_message_created",
        ):
            if name in feedback_indexes:
                op.drop_index(name, table_name="conversation_message_feedback")
        op.drop_table("conversation_message_feedback")

    message_indexes = {ix["name"] for ix in inspector.get_indexes("conversation_messages")}
    if "idx_conversation_messages_slack" in message_indexes:
        op.drop_index("idx_conversation_messages_slack", table_name="conversation_messages")
    op.drop_column("conversation_messages", "slack_thread_ts")
    op.drop_column("conversation_messages", "slack_message_ts")
    op.drop_column("conversation_messages", "slack_channel")


def _ensure_slack_reactions_read_scope() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("slack_oauth_config"):
        return
    if bind.dialect.name == "mysql":
        op.execute(
            "UPDATE slack_oauth_config "
            "SET bot_scopes = CONCAT(bot_scopes, ',reactions:read') "
            "WHERE bot_scopes NOT LIKE '%reactions:read%'"
        )
    else:
        op.execute(
            "UPDATE slack_oauth_config "
            "SET bot_scopes = bot_scopes || ',reactions:read' "
            "WHERE bot_scopes NOT LIKE '%reactions:read%'"
        )
