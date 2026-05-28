"""Add GitHub PR + comment cache tables.

Revision ID: 040
Revises: 039_linear_issues_parent_id
Create Date: 2026-05-27

Phase 1 of the GitHub repo view (mirrors the Linear cache pattern):

* ``github_prs`` — one row per pull request linked to a Neura project, plus
  the three denormalized comment-count columns (``comment_count``,
  ``review_comment_count``, ``review_count``) so the list view does not need
  a second query. Natural key is ``(project_id, repo_full_name, pr_number)``
  because the same repo can be linked to multiple projects.
* ``github_pr_comments`` — one row per cached comment across the three GitHub
  surfaces (``issue_comment`` / ``review_comment`` / ``review``). GitHub
  comment IDs are *not* unique across surfaces, so the natural key is
  ``(github_comment_id, kind)``.

Postgres-only — the alembic env rejects non-Postgres URLs, but we still
guard on dialect for parity with sibling migrations. Both tables get an
``updated_at`` trigger via the shared dialect helper.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from neura.db.migrations.dialect_helpers import (
    drop_updated_at_trigger,
    install_updated_at_trigger,
)

revision = "040"
down_revision = "039_linear_issues_parent_id"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    # ------------------------------------------------------------------
    # github_prs
    # ------------------------------------------------------------------
    op.create_table(
        "github_prs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("repo_full_name", sa.Text(), nullable=False),
        sa.Column("pr_number", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False, server_default="open"),
        sa.Column("draft", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("author_login", sa.Text(), nullable=True),
        sa.Column("author_avatar_url", sa.Text(), nullable=True),
        sa.Column("base_branch", sa.Text(), nullable=True),
        sa.Column("head_branch", sa.Text(), nullable=True),
        sa.Column("additions", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("deletions", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("changed_files", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("comment_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "review_comment_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("review_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("labels_json", sa.Text(), nullable=True),
        sa.Column("url", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at_remote", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at_remote", sa.DateTime(timezone=True), nullable=True),
        sa.Column("merged_at_remote", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at_remote", sa.DateTime(timezone=True), nullable=True),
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
            "pr_number",
            name="uq_github_prs_project_repo_number",
        ),
    )
    op.create_foreign_key(
        "fk_github_prs_project",
        "github_prs",
        "projects",
        ["project_id"],
        ["project_id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "idx_github_prs_project_state",
        "github_prs",
        ["project_id", "state"],
    )
    op.create_index(
        "idx_github_prs_updated_remote",
        "github_prs",
        [sa.text("updated_at_remote DESC")],
    )
    install_updated_at_trigger("github_prs")

    # ------------------------------------------------------------------
    # github_pr_comments
    # ------------------------------------------------------------------
    op.create_table(
        "github_pr_comments",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("pr_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("github_comment_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("author_login", sa.Text(), nullable=True),
        sa.Column("author_avatar_url", sa.Text(), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("path", sa.Text(), nullable=True),
        sa.Column("diff_hunk", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=True),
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
            "kind",
            name="uq_github_pr_comments_github_id_kind",
        ),
    )
    op.create_foreign_key(
        "fk_github_pr_comments_pr",
        "github_pr_comments",
        "github_prs",
        ["pr_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "idx_github_pr_comments_pr",
        "github_pr_comments",
        ["pr_id"],
    )
    install_updated_at_trigger("github_pr_comments")


def downgrade() -> None:
    if not _is_postgres():
        return

    # Drop children first to satisfy the FK from github_pr_comments → github_prs.
    drop_updated_at_trigger("github_pr_comments")
    op.drop_index("idx_github_pr_comments_pr", table_name="github_pr_comments")
    op.drop_constraint(
        "fk_github_pr_comments_pr",
        "github_pr_comments",
        type_="foreignkey",
    )
    op.drop_table("github_pr_comments")

    drop_updated_at_trigger("github_prs")
    op.drop_index("idx_github_prs_updated_remote", table_name="github_prs")
    op.drop_index("idx_github_prs_project_state", table_name="github_prs")
    op.drop_constraint("fk_github_prs_project", "github_prs", type_="foreignkey")
    op.drop_table("github_prs")
