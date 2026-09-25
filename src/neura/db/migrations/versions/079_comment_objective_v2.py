"""Comment objective question set v2 (Project 033).

Revision ID: 079_comment_objective_v2
Revises: 078_comment_unattributed_reason
Create Date: 2026-09-25

``github_pr_comment_objective`` (migration 077) gains:

* v2 boolean answers (:data:`neura.github.comment_objective.V2_BOOLEANS`):
  ``requirement_stated_p``, ``constraint_stated_p``, ``convention_documented_p``,
  ``knowable_before_coding_p``, ``agent_ignored_instruction_p``,
  ``verification_would_catch_p``, ``comment_valid_p``. NULL on v1 rows.
* ``comment_addressed`` / ``aftermath`` — the deterministic aftermath
  (:func:`neura.github.comment_objective.compute_aftermath`) at evaluation time.
  Readers recompute it from live PR data; these are the audit copy of what jev saw.

The primary key moves from ``comment_id`` to ``(comment_id, question_set)`` so v1
rows stay readable after a comment is re-evaluated under v2. Readers take the latest
version per comment (``LATEST_OBJECTIVE_SQL``); the rollup view is rebuilt that way.

All ``ADD COLUMN`` are nullable / constant-default (catalog-only). The PK swap
rebuilds one small index under ``ACCESS EXCLUSIVE`` on a table only the hourly job
writes, so the upgrade runs under a short ``lock_timeout`` like ``077`` / ``078``.

Downgrade keeps only the latest version per comment, then restores the ``077``
shape.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "079_comment_objective_v2"
down_revision = "078_comment_unattributed_reason"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT = "5s"
_TABLE = "github_pr_comment_objective"
_FLOATS = (
    "requirement_stated_p",
    "constraint_stated_p",
    "convention_documented_p",
    "knowable_before_coding_p",
    "agent_ignored_instruction_p",
    "verification_would_catch_p",
    "comment_valid_p",
)
_ELIGIBLE = ("spec_mismatch", "defect", "missing_tests", "design")
_VERSION = r"coalesce(substring(question_set FROM '\.v([0-9]+)$')::int, 0)"


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


#: Same population rule as ``neura.telemetry.insights.is_noise``: jev judged the reviewer
#: wrong, or the PR is merged / closed and the comment was never acted on (the evaluation-
#: time ``comment_addressed``). Preventable counts / shares exclude these.
_NOISE = (
    "(coalesce(o.comment_valid_p, 1) < 0.5 OR ((lower(coalesce(p.state, '')) IN "
    "('closed', 'merged') OR p.merged_at_remote IS NOT NULL OR p.closed_at_remote IS NOT NULL)"
    " AND o.comment_addressed IS FALSE))"
)


def _rollup(source: str, v2: bool = True) -> str:
    """The ``077`` rollup view over ``source``; with ``v2`` the preventable columns count
    valid, acted-on comments only and ``noise_count`` is appended (077 columns keep their
    names, types and order)."""
    keep = f"NOT {_NOISE}" if v2 else "true"
    extra = f",\n    COUNT(*) FILTER (WHERE {_NOISE}) AS noise_count" if v2 else ""
    return f"""
CREATE OR REPLACE VIEW github_pr_comment_objective_rollup AS
SELECT
    lower(coalesce(p.author_login, '')) AS author_login,
    l.user_id,
    u.email AS user_email,
    p.repo_full_name,
    f.reviewer_kind,
    date_trunc('week', coalesce(c.created_at_remote, c.created_at))::date AS week,
    COUNT(*) AS comments_evaluated,
    COUNT(*) FILTER (WHERE o.preventable_p >= 0.5 AND {keep}) AS preventable_count,
    ROUND(AVG((o.preventable_p >= 0.5)::int) FILTER (WHERE {keep})::numeric, 3)
        AS preventable_share,
    ROUND(AVG(o.preventable_p) FILTER (WHERE {keep})::numeric, 3) AS mean_preventable_p,
    COUNT(*) FILTER (WHERE o.issue_unspecified_p >= 0.5) AS unspecified_count,
    COUNT(*) FILTER (WHERE o.agent_error_p >= 0.5) AS agent_error_count,
    COUNT(*) FILTER (WHERE o.missing = 'requirement') AS missing_requirement,
    COUNT(*) FILTER (WHERE o.missing = 'constraint') AS missing_constraint,
    COUNT(*) FILTER (WHERE o.missing = 'verification') AS missing_verification,
    COUNT(*) FILTER (WHERE o.missing = 'context') AS missing_context,
    COUNT(*) FILTER (WHERE o.missing = 'none') AS missing_none,
    SUM(o.input_tokens) AS input_tokens{extra}
FROM {source} o
JOIN github_pr_comments c ON c.id = o.comment_id
JOIN github_pr_comment_facts f ON f.comment_id = o.comment_id
JOIN github_prs p ON p.id = o.pr_id
LEFT JOIN user_identity_links l
    ON l.provider = 'github' AND lower(l.external_id) = lower(p.author_login)
LEFT JOIN users u ON u.id = l.user_id
WHERE f.class IN ({_in(_ELIGIBLE)}) AND f.reviewer_kind <> 'ci_bot'
GROUP BY 1, 2, 3, 4, 5, 6
"""


_LATEST = (
    f"(SELECT DISTINCT ON (comment_id) * FROM {_TABLE} "
    f"ORDER BY comment_id, {_VERSION} DESC, evaluated_at DESC)"
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    for col in _FLOATS:
        op.add_column(_TABLE, sa.Column(col, sa.Float(), nullable=True))
    op.add_column(_TABLE, sa.Column("comment_addressed", sa.Boolean(), nullable=True))
    op.add_column(
        _TABLE,
        sa.Column(
            "aftermath",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.execute(sa.text(f"ALTER TABLE {_TABLE} DROP CONSTRAINT {_TABLE}_pkey"))
    op.execute(sa.text(f"ALTER TABLE {_TABLE} ADD PRIMARY KEY (comment_id, question_set)"))
    op.execute(sa.text(_rollup(_LATEST)))


def downgrade() -> None:
    if not _is_postgres():
        return
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    op.execute(sa.text("DROP VIEW IF EXISTS github_pr_comment_objective_rollup"))
    op.execute(sa.text(_rollup(_TABLE, v2=False)))
    op.execute(
        sa.text(
            f"DELETE FROM {_TABLE} o USING {_LATEST} keep "
            "WHERE keep.comment_id = o.comment_id AND keep.question_set <> o.question_set"
        )
    )
    op.execute(sa.text(f"ALTER TABLE {_TABLE} DROP CONSTRAINT {_TABLE}_pkey"))
    op.execute(sa.text(f"ALTER TABLE {_TABLE} ADD PRIMARY KEY (comment_id)"))
    op.drop_column(_TABLE, "aftermath")
    op.drop_column(_TABLE, "comment_addressed")
    for col in reversed(_FLOATS):
        op.drop_column(_TABLE, col)
