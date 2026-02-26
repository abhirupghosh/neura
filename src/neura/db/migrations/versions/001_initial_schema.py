"""Initial database schema.

Revision ID: 001
Create Date: 2025-02-26
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # agent_sessions
    op.create_table(
        "agent_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("agent_name", sa.String(100), nullable=False),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="running"),
        sa.Column("repo_owner", sa.String(100), nullable=True),
        sa.Column("repo_name", sa.String(100), nullable=True),
        sa.Column("pr_number", sa.Integer, nullable=True),
        sa.Column("branch_name", sa.String(200), nullable=True),
        sa.Column("worktree_path", sa.String(500), nullable=True),
        sa.Column("parent_session", sa.String(36), nullable=True),
        sa.Column("task_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column(
            "updated_at", sa.DateTime, server_default=sa.func.now(), onupdate=sa.func.now()
        ),
    )

    # agent_actions
    op.create_table(
        "agent_actions",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.String(36), nullable=False, index=True),
        sa.Column("action_type", sa.String(50), nullable=False),
        sa.Column("tool_name", sa.String(100), nullable=True),
        sa.Column("input_summary", sa.Text, nullable=True),
        sa.Column("output_summary", sa.Text, nullable=True),
        sa.Column("tokens_in", sa.Integer, nullable=True),
        sa.Column("tokens_out", sa.Integer, nullable=True),
        sa.Column("duration_ms", sa.Integer, nullable=True),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
    )

    # memories
    op.create_table(
        "memories",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("scope", sa.String(20), nullable=False),  # user, chat, repo
        sa.Column("scope_key", sa.String(200), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("metadata_json", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column(
            "updated_at", sa.DateTime, server_default=sa.func.now(), onupdate=sa.func.now()
        ),
        sa.Index("idx_memories_scope", "scope", "scope_key"),
    )

    # tool_definitions
    op.create_table(
        "tool_definitions",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("source", sa.String(50), nullable=False),  # mcp, builtin, skill
        sa.Column("server_name", sa.String(100), nullable=True),
        sa.Column("tier", sa.String(20), nullable=False, server_default="deferred"),
        sa.Column("category", sa.String(50), nullable=True),
        sa.Column("input_schema_json", sa.Text, nullable=True),
        sa.Column("token_estimate", sa.Integer, nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column(
            "updated_at", sa.DateTime, server_default=sa.func.now(), onupdate=sa.func.now()
        ),
    )

    # skills
    op.create_table(
        "skills",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("version", sa.String(20), nullable=True),
        sa.Column("content_md", sa.Text, nullable=True),
        sa.Column("metadata_json", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column(
            "updated_at", sa.DateTime, server_default=sa.func.now(), onupdate=sa.func.now()
        ),
    )

    # tasks
    op.create_table(
        "tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source", sa.String(20), nullable=False),  # slack, linear, api
        sa.Column("source_id", sa.String(200), nullable=True),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("repo_owner", sa.String(100), nullable=True),
        sa.Column("repo_name", sa.String(100), nullable=True),
        sa.Column("assignee", sa.String(100), nullable=True),
        sa.Column("priority", sa.Integer, nullable=True),
        sa.Column("labels_json", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column(
            "updated_at", sa.DateTime, server_default=sa.func.now(), onupdate=sa.func.now()
        ),
    )

    # repositories
    op.create_table(
        "repositories",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("owner", sa.String(100), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("default_branch", sa.String(100), server_default="main"),
        sa.Column("default_provider", sa.String(50), nullable=True),
        sa.Column("auto_merge", sa.Boolean, server_default=sa.text("0")),
        sa.Column("config_json", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime, server_default=sa.func.now()),
        sa.Column(
            "updated_at", sa.DateTime, server_default=sa.func.now(), onupdate=sa.func.now()
        ),
        sa.UniqueConstraint("owner", "name", name="uq_repo_owner_name"),
    )


def downgrade() -> None:
    op.drop_table("repositories")
    op.drop_table("tasks")
    op.drop_table("skills")
    op.drop_table("tool_definitions")
    op.drop_table("memories")
    op.drop_table("agent_actions")
    op.drop_table("agent_sessions")
