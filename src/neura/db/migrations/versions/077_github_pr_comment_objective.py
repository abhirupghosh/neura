"""Could the prompt have prevented this review comment? (Project 033, spec §6).

Revision ID: 077_github_pr_comment_objective
Revises: 076_github_pr_comment_facts
Create Date: 2026-09-25

* ``github_pr_comment_objective`` — one jev evaluation per eligible review
  comment (:mod:`neura.github.comment_objective`): probabilities that the
  concern was unspecified by the originating prompts, preventable by one extra
  sentence, and an agent error despite a spec, plus the ``missing`` choice and
  its distribution. ``originating_session_ids`` are telemetry-DB session ids
  (no FK: ADR-0023) and ``link_confidence`` how they were linked.
* ``github_pr_comment_objective_queue`` — comments that could not be
  evaluated: ``state='retry'`` (jev / telemetry failure, backoff by
  ``next_attempt_at``) or ``'no_session'`` (no originating session yet;
  rechecked daily). Deleted on success.
* ``github_pr_comment_objective_rollup`` — view: per PR author (mapped to a
  Neura user through ``user_identity_links`` when linked), repo, reviewer kind
  and ISO week of the comment: comments evaluated, share preventable
  (``preventable_p >= 0.5``) and the ``missing`` breakdown. Only rows whose
  comment is still eligible (class may be re-derived after evaluation).

Both FKs cascade from ``github_pr_comments`` / ``github_prs`` and take
``SHARE ROW EXCLUSIVE`` on those hot tables, so the upgrade runs under a
transaction-local ``lock_timeout`` like ``075`` / ``076``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "077_github_pr_comment_objective"
down_revision = "076_github_pr_comment_facts"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT = "5s"
_MISSING = ("requirement", "constraint", "verification", "context", "none")
_ELIGIBLE = ("spec_mismatch", "defect", "missing_tests", "design")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


_ROLLUP_VIEW = f"""
CREATE OR REPLACE VIEW github_pr_comment_objective_rollup AS
SELECT
    lower(coalesce(p.author_login, '')) AS author_login,
    l.user_id,
    u.email AS user_email,
    p.repo_full_name,
    f.reviewer_kind,
    date_trunc('week', coalesce(c.created_at_remote, c.created_at))::date AS week,
    COUNT(*) AS comments_evaluated,
    COUNT(*) FILTER (WHERE o.preventable_p >= 0.5) AS preventable_count,
    ROUND(AVG((o.preventable_p >= 0.5)::int)::numeric, 3) AS preventable_share,
    ROUND(AVG(o.preventable_p)::numeric, 3) AS mean_preventable_p,
    COUNT(*) FILTER (WHERE o.issue_unspecified_p >= 0.5) AS unspecified_count,
    COUNT(*) FILTER (WHERE o.agent_error_p >= 0.5) AS agent_error_count,
    COUNT(*) FILTER (WHERE o.missing = 'requirement') AS missing_requirement,
    COUNT(*) FILTER (WHERE o.missing = 'constraint') AS missing_constraint,
    COUNT(*) FILTER (WHERE o.missing = 'verification') AS missing_verification,
    COUNT(*) FILTER (WHERE o.missing = 'context') AS missing_context,
    COUNT(*) FILTER (WHERE o.missing = 'none') AS missing_none,
    SUM(o.input_tokens) AS input_tokens
FROM github_pr_comment_objective o
JOIN github_pr_comments c ON c.id = o.comment_id
JOIN github_pr_comment_facts f ON f.comment_id = o.comment_id
JOIN github_prs p ON p.id = o.pr_id
LEFT JOIN user_identity_links l
    ON l.provider = 'github' AND lower(l.external_id) = lower(p.author_login)
LEFT JOIN users u ON u.id = l.user_id
WHERE f.class IN ({_in(_ELIGIBLE)}) AND f.reviewer_kind <> 'ci_bot'
GROUP BY 1, 2, 3, 4, 5, 6
"""


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _fks(table: str) -> list[sa.ForeignKeyConstraint]:
    return [
        sa.ForeignKeyConstraint(
            ["comment_id"],
            ["github_pr_comments.id"],
            name=f"fk_{table}_comment",
            ondelete="CASCADE",
        ),
    ]


def upgrade() -> None:
    if not _is_postgres():
        return
    uuid = postgresql.UUID(as_uuid=False)
    tstz = sa.DateTime(timezone=True)
    now = sa.text("now()")

    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    op.create_table(
        "github_pr_comment_objective",
        sa.Column("comment_id", uuid, primary_key=True),
        sa.Column("pr_id", uuid, nullable=False),
        sa.Column("question_set", sa.Text(), nullable=False),
        sa.Column(
            "originating_session_ids",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
            comment="Session ids in the telemetry DB (no FK, ADR-0023).",
        ),
        sa.Column("link_confidence", sa.Text(), nullable=False),
        sa.Column("link_rule", sa.Text(), nullable=False, server_default=""),
        sa.Column("prompt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("issue_unspecified_p", sa.Float(), nullable=True),
        sa.Column("preventable_p", sa.Float(), nullable=True),
        sa.Column("missing", sa.Text(), nullable=True),
        sa.Column(
            "missing_probs",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("agent_error_p", sa.Float(), nullable=True),
        sa.Column("evaluated_at", tstz, nullable=False, server_default=now),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "input_hash",
            sa.Text(),
            nullable=True,
            comment="sha256(question-set key + jev state): unchanged input is never re-asked.",
        ),
        *_fks("github_pr_comment_objective"),
        sa.ForeignKeyConstraint(
            ["pr_id"],
            ["github_prs.id"],
            name="fk_github_pr_comment_objective_pr",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "link_confidence IN ('high', 'medium', 'low')",
            name="ck_github_pr_comment_objective_confidence",
        ),
        sa.CheckConstraint(
            f"missing IS NULL OR missing IN ({_in(_MISSING)})",
            name="ck_github_pr_comment_objective_missing",
        ),
    )
    op.create_index("idx_github_pr_comment_objective_pr", "github_pr_comment_objective", ["pr_id"])

    op.create_table(
        "github_pr_comment_objective_queue",
        sa.Column("comment_id", uuid, primary_key=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("first_seen_at", tstz, nullable=False, server_default=now),
        sa.Column("updated_at", tstz, nullable=False, server_default=now),
        sa.Column("next_attempt_at", tstz, nullable=False, server_default=now),
        *_fks("github_pr_comment_objective_queue"),
        sa.CheckConstraint(
            "state IN ('retry', 'no_session')",
            name="ck_github_pr_comment_objective_queue_state",
        ),
    )
    op.execute(sa.text(_ROLLUP_VIEW))


def downgrade() -> None:
    if not _is_postgres():
        return
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    op.execute(sa.text("DROP VIEW IF EXISTS github_pr_comment_objective_rollup"))
    op.drop_table("github_pr_comment_objective_queue")
    op.drop_index("idx_github_pr_comment_objective_pr", table_name="github_pr_comment_objective")
    op.drop_table("github_pr_comment_objective")
