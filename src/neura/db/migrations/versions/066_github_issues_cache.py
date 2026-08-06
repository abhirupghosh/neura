"""Add GitHub Issues + comment cache tables.

Revision ID: 066_github_issues_cache
Revises: 065_agent_workbench_home
Create Date: 2026-08-05

Phase A of the GitHub Issues tracker (Linear replacement, project 028 D5):

* ``github_issues`` — one row per plain GitHub issue (not PR) linked to a
  Neura project, plus unlinked org-wide rows (``project_id NULL``). Natural
  key linked: ``(project_id, repo_full_name, issue_number)``. Unlinked
  idempotency via partial unique index on ``(repo_full_name, issue_number)
  WHERE project_id IS NULL`` (same pattern as migration ``048`` for PRs).
* ``github_issue_comments`` — conversation comments on plain issues only.
  PR conversation stays in ``github_pr_comments``.

Postgres-only.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from neura.db.migrations.dialect_helpers import (
    drop_updated_at_trigger,
    install_updated_at_trigger,
)

revision = "066_github_issues_cache"
down_revision = "065_agent_workbench_home"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.create_table(
        "github_issues",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("project_id", sa.String(36), nullable=True),
        sa.Column("repo_full_name", sa.Text(), nullable=False),
        sa.Column("issue_number", sa.Integer(), nullable=False),
        sa.Column("github_id", sa.BigInteger(), nullable=True),
        sa.Column("node_id", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False, server_default="open"),
        sa.Column("state_reason", sa.Text(), nullable=True),
        sa.Column("locked", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("author_login", sa.Text(), nullable=True),
        sa.Column("author_avatar_url", sa.Text(), nullable=True),
        sa.Column("assignees_json", sa.Text(), nullable=True),
        sa.Column("labels_json", sa.Text(), nullable=True),
        sa.Column("milestone_json", sa.Text(), nullable=True),
        sa.Column("issue_type", sa.Text(), nullable=True),
        sa.Column("parent_github_id", sa.BigInteger(), nullable=True),
        sa.Column("parent_issue_number", sa.Integer(), nullable=True),
        sa.Column("comments_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("url", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at_remote", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at_remote", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at_remote", sa.DateTime(timezone=True), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint(
            "project_id",
            "repo_full_name",
            "issue_number",
            name="uq_github_issues_project_repo_number",
        ),
    )
    op.create_foreign_key(
        "fk_github_issues_project",
        "github_issues",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_github_issues_project_state",
        "github_issues",
        ["project_id", "state"],
    )
    op.create_index(
        "idx_github_issues_repo_number",
        "github_issues",
        ["repo_full_name", "issue_number"],
    )
    op.create_index(
        "idx_github_issues_updated_remote",
        "github_issues",
        [sa.text("updated_at_remote DESC")],
    )
    op.create_index(
        "idx_github_issues_parent_number",
        "github_issues",
        ["parent_issue_number"],
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_github_issues_unlinked_repo_number
        ON github_issues (repo_full_name, issue_number)
        WHERE project_id IS NULL
        """
    )
    install_updated_at_trigger("github_issues")

    op.create_table(
        "github_issue_comments",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("issue_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("github_comment_id", sa.BigInteger(), nullable=False),
        sa.Column("author_login", sa.Text(), nullable=True),
        sa.Column("author_avatar_url", sa.Text(), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("url", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at_remote", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at_remote", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint(
            "github_comment_id",
            name="uq_github_issue_comments_github_id",
        ),
    )
    op.create_foreign_key(
        "fk_github_issue_comments_issue",
        "github_issue_comments",
        "github_issues",
        ["issue_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "idx_github_issue_comments_issue",
        "github_issue_comments",
        ["issue_id"],
    )
    install_updated_at_trigger("github_issue_comments")


def downgrade() -> None:
    if not _is_postgres():
        return

    drop_updated_at_trigger("github_issue_comments")
    op.drop_index("idx_github_issue_comments_issue", table_name="github_issue_comments")
    op.drop_constraint(
        "fk_github_issue_comments_issue",
        "github_issue_comments",
        type_="foreignkey",
    )
    op.drop_table("github_issue_comments")

    drop_updated_at_trigger("github_issues")
    op.execute("DROP INDEX IF EXISTS uq_github_issues_unlinked_repo_number")
    op.drop_index("idx_github_issues_parent_number", table_name="github_issues")
    op.drop_index("idx_github_issues_updated_remote", table_name="github_issues")
    op.drop_index("idx_github_issues_repo_number", table_name="github_issues")
    op.drop_index("idx_github_issues_project_state", table_name="github_issues")
    op.drop_constraint("fk_github_issues_project", "github_issues", type_="foreignkey")
    op.drop_table("github_issues")
