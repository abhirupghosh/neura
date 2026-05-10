"""Add durable LLM usage events.

Revision ID: 026_llm_usage_events
Revises: 025_artifacts
Create Date: 2026-05-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "026_llm_usage_events"
down_revision = "025_artifacts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "llm_usage_events",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=True),
        sa.Column("conversation_id", sa.BigInteger, nullable=True),
        sa.Column("message_id", sa.BigInteger, nullable=True),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("provider_request_id", sa.String(128), nullable=True),
        sa.Column("prompt_tokens", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("reasoning_tokens", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("cached_tokens", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("cache_write_tokens", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("total_tokens", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("cost_credits", sa.Numeric(18, 10), nullable=True),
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
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_foreign_key("fk_llm_usage_user", "llm_usage_events", "users", ["user_id"], ["id"])
    op.create_foreign_key(
        "fk_llm_usage_project",
        "llm_usage_events",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_llm_usage_conversation",
        "llm_usage_events",
        "conversations",
        ["conversation_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_llm_usage_message",
        "llm_usage_events",
        "conversation_messages",
        ["message_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_llm_usage_user_created", "llm_usage_events", ["user_id", "created_at"])
    op.create_index(
        "idx_llm_usage_project_created",
        "llm_usage_events",
        ["project_id", "created_at"],
    )
    op.create_index(
        "idx_llm_usage_conversation",
        "llm_usage_events",
        ["conversation_id", "created_at"],
    )
    op.create_index("idx_llm_usage_model", "llm_usage_events", ["model", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_llm_usage_model", table_name="llm_usage_events")
    op.drop_index("idx_llm_usage_conversation", table_name="llm_usage_events")
    op.drop_index("idx_llm_usage_project_created", table_name="llm_usage_events")
    op.drop_index("idx_llm_usage_user_created", table_name="llm_usage_events")
    op.drop_constraint("fk_llm_usage_message", "llm_usage_events", type_="foreignkey")
    op.drop_constraint("fk_llm_usage_conversation", "llm_usage_events", type_="foreignkey")
    op.drop_constraint("fk_llm_usage_project", "llm_usage_events", type_="foreignkey")
    op.drop_constraint("fk_llm_usage_user", "llm_usage_events", type_="foreignkey")
    op.drop_table("llm_usage_events")
