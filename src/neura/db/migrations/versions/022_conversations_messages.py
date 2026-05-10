"""Add persisted chat conversations and messages.

Revision ID: 022_conversations_messages
Revises: 020
Create Date: 2026-05-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql, postgresql

from neura.db.migrations.dialect_helpers import (
    drop_updated_at_trigger,
    install_updated_at_trigger,
    updated_at_default,
)

revision = "022_conversations_messages"
down_revision = "020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=True),
        sa.Column("legacy_session_id", sa.String(64), nullable=True),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime,
            nullable=False,
            server_default=updated_at_default(),
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    install_updated_at_trigger("conversations")
    op.create_foreign_key(
        "fk_conversations_user",
        "conversations",
        "users",
        ["user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_conversations_project",
        "conversations",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_conversations_user", "conversations", ["user_id", "updated_at"])
    op.create_index("idx_conversations_project", "conversations", ["project_id", "updated_at"])
    op.create_index(
        "idx_conversations_legacy_session",
        "conversations",
        ["legacy_session_id"],
        unique=True,
    )

    op.create_table(
        "conversation_messages",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("conversation_id", sa.BigInteger, nullable=False),
        sa.Column("author_user_id", sa.String(36), nullable=True),
        sa.Column(
            "role",
            sa.Enum("user", "assistant", "tool", name="message_role"),
            nullable=False,
        ),
        sa.Column(
            "content",
            sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql"),
            nullable=False,
        ),
        sa.Column("model", sa.String(64), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "streaming",
                "complete",
                "interrupted",
                "errored",
                name="message_status",
            ),
            nullable=False,
            server_default="complete",
        ),
        sa.Column("finish_reason", sa.String(32), nullable=True),
        sa.Column("error_type", sa.String(64), nullable=True),
        sa.Column("error_message", sa.Text, nullable=True),
        sa.Column(
            "tool_calls",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
        sa.Column(
            "attachments",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime,
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_foreign_key(
        "fk_conversation_messages_conversation",
        "conversation_messages",
        "conversations",
        ["conversation_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_conversation_messages_author",
        "conversation_messages",
        "users",
        ["author_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_conversation_messages_conv",
        "conversation_messages",
        ["conversation_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("conversation_messages", if_exists=True)
    drop_updated_at_trigger("conversations")
    op.drop_table("conversations", if_exists=True)
    # Postgres-only: drop the named ENUM types created above. SQLAlchemy's
    # default DROP TABLE does not cascade to the ENUM definitions.
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TYPE IF EXISTS message_role")
        op.execute("DROP TYPE IF EXISTS message_status")
