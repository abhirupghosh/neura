"""Derived review-comment facts + per-PR rollup (Project 033, spec §4).

Revision ID: 076_github_pr_comment_facts
Revises: 075_github_pr_details
Create Date: 2026-09-25

``github_pr_comment_facts`` holds one derived row per ``github_pr_comments``
row: the deterministic class from :mod:`neura.github.comment_classifier`
(``rule_id`` + ``rule_version`` so a rule change is re-derivable), whether
a ``suggestion`` block was attached, and "addressed" plus the evidence
tokens that decided it (:mod:`neura.github.comment_facts`).

``addressed`` is NULL when not applicable (non-root, non-inline, ack,
excluded). ``class = 'excluded'`` marks CI-bot / empty / PR-author rows:
kept so the backfill does not revisit them, filtered out of the rollup.

``github_pr_comment_rollup`` is a plain view (no refresh job): counts by
``class`` × ``reviewer_kind`` per PR row, with comments per 100 changed
lines from ``github_prs.additions + deletions`` (NULL for a 0-line PR).

New table only, but its two foreign keys take ``SHARE ROW EXCLUSIVE`` on
the hot ``github_pr_comments`` / ``github_prs`` tables, which blocks the
webhook writers. The whole upgrade/downgrade therefore runs under a
transaction-local ``lock_timeout`` (as in ``075``): if a long transaction
holds either table, the migration fails fast instead of queueing every
webhook write behind it. The FK cascades so a deleted comment takes its
fact with it.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "076_github_pr_comment_facts"
down_revision = "075_github_pr_details"
branch_labels = None
depends_on = None

_CLASSES = (
    "spec_mismatch",
    "defect",
    "missing_tests",
    "design",
    "docs",
    "nit",
    "question",
    "ack",
    "other",
    "excluded",
)

_ROLLUP_VIEW = """
CREATE OR REPLACE VIEW github_pr_comment_rollup AS
SELECT
    f.pr_id,
    p.repo_full_name,
    p.pr_number,
    f.reviewer_kind,
    f.class,
    COUNT(*) AS comment_count,
    COUNT(*) FILTER (WHERE f.addressed) AS addressed_count,
    COUNT(*) FILTER (WHERE f.addressed IS NOT NULL) AS addressable_count,
    COUNT(*) FILTER (WHERE f.has_suggestion) AS suggestion_count,
    p.additions + p.deletions AS changed_lines,
    ROUND(
        COUNT(*) * 100.0 / NULLIF(p.additions + p.deletions, 0), 3
    ) AS comments_per_100_lines
FROM github_pr_comment_facts f
JOIN github_prs p ON p.id = f.pr_id
WHERE f.class <> 'excluded'
GROUP BY f.pr_id, p.repo_full_name, p.pr_number, f.reviewer_kind, f.class,
         p.additions, p.deletions
"""


# Fail fast rather than queue webhook writes behind the FK lock wait.
_LOCK_TIMEOUT = "5s"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    op.create_table(
        "github_pr_comment_facts",
        sa.Column("comment_id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("pr_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("class", sa.Text(), nullable=False),
        sa.Column("rule_id", sa.Text(), nullable=False),
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("has_suggestion", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_bot", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("reviewer_kind", sa.Text(), nullable=False, server_default="unknown"),
        sa.Column("addressed", sa.Boolean(), nullable=True),
        sa.Column(
            "addressed_evidence",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column(
            "classified_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["comment_id"],
            ["github_pr_comments.id"],
            name="fk_github_pr_comment_facts_comment",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["pr_id"],
            ["github_prs.id"],
            name="fk_github_pr_comment_facts_pr",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "class IN (" + ", ".join(f"'{c}'" for c in _CLASSES) + ")",
            name="ck_github_pr_comment_facts_class",
        ),
        sa.CheckConstraint(
            "reviewer_kind IN ('human', 'ai_reviewer', 'ci_bot', 'unknown')",
            name="ck_github_pr_comment_facts_reviewer_kind",
        ),
    )
    op.create_index("idx_github_pr_comment_facts_pr", "github_pr_comment_facts", ["pr_id"])
    op.create_index(
        "idx_github_pr_comment_facts_rule_version",
        "github_pr_comment_facts",
        ["rule_version"],
    )
    op.execute(sa.text(_ROLLUP_VIEW))


def downgrade() -> None:
    if not _is_postgres():
        return
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    op.execute(sa.text("DROP VIEW IF EXISTS github_pr_comment_rollup"))
    op.drop_index("idx_github_pr_comment_facts_rule_version", table_name="github_pr_comment_facts")
    op.drop_index("idx_github_pr_comment_facts_pr", table_name="github_pr_comment_facts")
    op.drop_table("github_pr_comment_facts")
