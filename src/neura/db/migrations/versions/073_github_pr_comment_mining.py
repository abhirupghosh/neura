"""Widen ``github_pr_comments`` into a review-feedback corpus.

Revision ID: 073_github_pr_comment_mining
Revises: 072_gitnexus_snapshots
Create Date: 2026-09-21

Migration ``040_github_pr_cache`` shaped ``github_pr_comments`` for the
PR *detail view*: enough to render a thread, nothing more. Project 031
(DECISION #9) mines the same table as a review-feedback corpus, which
needs three things the detail view never did:

* **Inline anchors** — which line, which side, which commit a review
  comment was attached to, so a comment can be joined back to the diff
  hunk it criticised (``path`` / ``diff_hunk`` already exist).
* **Threading** — ``pull_request_review_id`` groups inline comments
  under the review that submitted them, ``in_reply_to_id`` chains
  replies, and ``thread_id`` carries the GraphQL ``ReviewThread`` node
  id. Resolution state (``is_resolved`` / ``is_outdated`` / …) only
  exists in GraphQL, so those columns stay NULL whenever the backfill
  runs REST-only.
* **Authorship** — ``reviewer_kind`` separates human review feedback
  from AI reviewers from CI chatter. Classification happens at ingest
  (:mod:`neura.github.reviewer_kind`) because a query-time login
  LIKE-list drifts.

Plus ``github_prs.comments_synced_at`` as the resume marker for the
comment backfill.

All new columns are nullable (or NOT NULL with a server default) and no
data is backfilled here — the sync/webhook writers populate them going
forward, and a separate backfill walks history. Enum-like columns are
``TEXT`` + ``CHECK`` per the repo convention, not native PG enums.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "073_github_pr_comment_mining"
down_revision = "072_gitnexus_snapshots"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _new_comment_columns() -> list[sa.Column]:
    """Fresh ``Column`` objects, in the order they are added.

    Built per call rather than held at module scope: ``op.add_column``
    binds each ``Column`` to a throwaway ``Table``, so reusing one
    instance twice in the same process raises.
    """
    return [
        # Inline anchors. GitHub sends null for `line` on outdated
        # comments, which is why every one of these is nullable.
        sa.Column("line", sa.Integer(), nullable=True),
        sa.Column("original_line", sa.Integer(), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=True),
        sa.Column("original_start_line", sa.Integer(), nullable=True),
        sa.Column("side", sa.Text(), nullable=True),
        sa.Column("start_side", sa.Text(), nullable=True),
        sa.Column("commit_id", sa.Text(), nullable=True),
        sa.Column("original_commit_id", sa.Text(), nullable=True),
        # Threading.
        sa.Column("pull_request_review_id", sa.BigInteger(), nullable=True),
        sa.Column("in_reply_to_id", sa.BigInteger(), nullable=True),
        sa.Column("thread_id", sa.Text(), nullable=True),
        # Authorship.
        sa.Column("author_type", sa.Text(), nullable=True),
        sa.Column("is_bot", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("reviewer_kind", sa.Text(), nullable=False, server_default="unknown"),
        # Engagement + edit history.
        sa.Column("reactions_json", postgresql.JSONB(), nullable=True),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        # Thread resolution — GraphQL-only, NULL when the backfill ran
        # REST-only.
        sa.Column("is_resolved", sa.Boolean(), nullable=True),
        sa.Column("resolved_by", sa.Text(), nullable=True),
        sa.Column("is_outdated", sa.Boolean(), nullable=True),
        sa.Column("is_minimized", sa.Boolean(), nullable=True),
        sa.Column("minimized_reason", sa.Text(), nullable=True),
    ]


def upgrade() -> None:
    if not _is_postgres():
        return

    for column in _new_comment_columns():
        op.add_column("github_pr_comments", column)

    op.create_check_constraint(
        "ck_github_pr_comments_reviewer_kind",
        "github_pr_comments",
        "reviewer_kind IN ('human', 'ai_reviewer', 'ci_bot', 'unknown')",
    )
    op.create_check_constraint(
        "ck_github_pr_comments_side",
        "github_pr_comments",
        "side IS NULL OR side IN ('LEFT', 'RIGHT')",
    )
    op.create_check_constraint(
        "ck_github_pr_comments_start_side",
        "github_pr_comments",
        "start_side IS NULL OR start_side IN ('LEFT', 'RIGHT')",
    )

    # Corpus queries slice by reviewer_kind then walk newest-first.
    op.create_index(
        "idx_github_pr_comments_reviewer_kind",
        "github_pr_comments",
        ["reviewer_kind", sa.text("created_at_remote DESC")],
    )
    # Partial: thread_id is NULL for every row until the GraphQL pass runs.
    op.create_index(
        "idx_github_pr_comments_thread",
        "github_pr_comments",
        ["thread_id"],
        postgresql_where=sa.text("thread_id IS NOT NULL"),
    )

    # Resume marker for the comment backfill.
    op.add_column(
        "github_prs",
        sa.Column("comments_synced_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    op.drop_column("github_prs", "comments_synced_at")

    op.drop_index("idx_github_pr_comments_thread", table_name="github_pr_comments")
    op.drop_index("idx_github_pr_comments_reviewer_kind", table_name="github_pr_comments")

    op.drop_constraint("ck_github_pr_comments_start_side", "github_pr_comments", type_="check")
    op.drop_constraint("ck_github_pr_comments_side", "github_pr_comments", type_="check")
    op.drop_constraint("ck_github_pr_comments_reviewer_kind", "github_pr_comments", type_="check")

    for column in reversed(_new_comment_columns()):
        op.drop_column("github_pr_comments", column.name)
