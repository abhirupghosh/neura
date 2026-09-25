"""PR commit SHAs, per-PR commit lists and real PR size for SZZ (Project 033).

Revision ID: 075_github_pr_details
Revises: 074_users_auth_user_id
Create Date: 2026-09-25

Project 033 (prompt quality and rework) links merged PRs to the later
commits that fixed or reverted them (SZZ). That needs three things the
``040`` / ``073`` cache never stored:

* **Commit identity on the PR row** — ``head_sha`` (the PR's tip) and
  ``merge_commit_sha`` (the commit that landed on the base branch; only
  written for merged PRs, because on an open PR GitHub reports a
  throwaway *test* merge commit that never reaches any branch).
* **The PR's own commits** — ``github_pr_commits``, one row per
  ``(repo_full_name, pr_number, sha)`` from
  ``GET /repos/{o}/{r}/pulls/{n}/commits``. Keyed by repo + number, not by
  ``github_prs.id``: ``github_prs`` fans one GitHub PR out to one row per
  linked project, but a PR's commits are a property of the PR on GitHub.
  That endpoint stops at 250 commits, so ``github_prs.commits_truncated``
  records when the list is known to be incomplete (``commit_count`` is
  GitHub's own total from the PR detail response).
* **Resume markers** — ``details_synced_at`` (detail + commits pass) and
  ``threads_synced_at`` (GraphQL review-thread resolution pass), separate
  because they draw on separate budgets (REST vs GraphQL points).

``merge_method`` is deliberately absent: neither the REST nor the GraphQL
PR object reports it, and deriving it needs an extra commit fetch per PR.

All ``github_prs`` columns are nullable with no backfill here; the
resumable ``scripts/backfill_github_pr_details.py`` fills history and the
sync / webhook writers fill new PRs.

Locking: ``github_prs`` and ``github_pr_comments`` are hot (webhooks write
them continuously). The nullable ``ADD COLUMN`` s are catalog-only but still
take ``ACCESS EXCLUSIVE``, so they run under a short ``lock_timeout`` -- a
blocked migration fails fast instead of queueing every webhook write behind
it. Indexes on those existing tables are built ``CONCURRENTLY`` in an
Alembic ``autocommit_block`` (outside the migration transaction); a plain
``CREATE INDEX`` would hold a write-blocking lock for the whole build. Each
concurrent build first drops any same-named index, so a rerun after an
interrupted build (which leaves an ``INVALID`` index behind) rebuilds it
rather than ``IF NOT EXISTS``-skipping a broken one.

``idx_github_pr_comments_reply_to`` serves
``GitHubPRCommentRepository.update_thread_replies`` (``kind =
'review_comment' AND in_reply_to_id = ?``), which runs once per review
thread in the GraphQL pass and would otherwise scan the table each time.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "075_github_pr_details"
down_revision = "074_users_auth_user_id"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _new_pr_columns() -> list[sa.Column]:
    # Fresh Column objects per call — see 073 for why they cannot be reused.
    return [
        sa.Column("head_sha", sa.Text(), nullable=True),
        sa.Column("merge_commit_sha", sa.Text(), nullable=True),
        sa.Column("commit_count", sa.Integer(), nullable=True),
        sa.Column("commits_truncated", sa.Boolean(), nullable=True),
        sa.Column("details_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("threads_synced_at", sa.DateTime(timezone=True), nullable=True),
    ]


# (name, table, column, predicate) for indexes on pre-existing, hot tables.
_CONCURRENT_INDEXES = (
    # SZZ joins a fix commit's blamed SHA back to the PR that merged it.
    (
        "idx_github_prs_merge_commit_sha",
        "github_prs",
        "merge_commit_sha",
        "merge_commit_sha IS NOT NULL",
    ),
    # update_thread_replies: patch a thread's replies by their root id.
    (
        "idx_github_pr_comments_reply_to",
        "github_pr_comments",
        "in_reply_to_id",
        "kind = 'review_comment' AND in_reply_to_id IS NOT NULL",
    ),
)

# Fail fast rather than queue webhook writes behind an ACCESS EXCLUSIVE wait.
_LOCK_TIMEOUT = "5s"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    for column in _new_pr_columns():
        op.add_column("github_prs", column)

    op.create_table(
        "github_pr_commits",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("repo_full_name", sa.Text(), nullable=False),
        sa.Column("pr_number", sa.Integer(), nullable=False),
        sa.Column("sha", sa.Text(), nullable=False),
        sa.Column("author_login", sa.Text(), nullable=True),
        sa.Column("author_email", sa.Text(), nullable=True),
        sa.Column("authored_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("message_headline", sa.Text(), nullable=False, server_default=""),
        sa.Column("parent_count", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("is_merge", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "repo_full_name",
            "pr_number",
            "sha",
            name="uq_github_pr_commits_repo_pr_sha",
        ),
    )
    # commit -> PR lookup (SZZ: which PR introduced the blamed commit).
    # A brand-new, empty table: a plain in-transaction index is fine.
    op.create_index("idx_github_pr_commits_sha", "github_pr_commits", ["sha"])

    # CREATE INDEX CONCURRENTLY cannot run inside a transaction block.
    with op.get_context().autocommit_block():
        for name, table, column, predicate in _CONCURRENT_INDEXES:
            op.execute(sa.text(f"DROP INDEX CONCURRENTLY IF EXISTS {name}"))
            op.execute(
                sa.text(
                    f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} "
                    f"ON {table} ({column}) WHERE {predicate}"
                )
            )


def downgrade() -> None:
    if not _is_postgres():
        return

    with op.get_context().autocommit_block():
        for name, _table, _column, _predicate in reversed(_CONCURRENT_INDEXES):
            op.execute(sa.text(f"DROP INDEX CONCURRENTLY IF EXISTS {name}"))

    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    op.drop_index("idx_github_pr_commits_sha", table_name="github_pr_commits")
    op.drop_table("github_pr_commits")
    for column in reversed(_new_pr_columns()):
        op.drop_column("github_prs", column.name)
