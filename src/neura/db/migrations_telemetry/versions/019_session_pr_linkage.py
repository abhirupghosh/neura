"""Session -> PR / branch linkage tables (project 033, pipeline §1) — EXPAND only.

Revision ID: 019
Revises: 018

Why. ``telemetry_sessions.branch`` keeps only the *first* branch a session
reported (COALESCE upsert), so branch joins to ``github_prs.head_branch``
cover ~10% of PRs, and the ~1,900 ``github.com/.../pull/N`` URLs sitting in
tool output (mostly ``gh pr create``) were never extracted. The derivation
in :mod:`neura.telemetry.session_pr_derivation` writes both here.

Tables:

* ``telemetry_session_prs`` — one row per ``(session, PR, source)``.
  ``source`` is ``url`` (PR URL seen in the session), ``branch`` (session
  branch == PR head branch within the session's window, joined in
  application code against the MAIN-DB ``github_prs`` — no cross-DB FK per
  ADR-0023) or ``sha`` (reserved for the commit -> PR map of pipeline §1,
  not written yet). ``confidence`` is ``high`` / ``medium`` / ``low``;
  ``evidence`` is the machine code for why (``gh_pr_create``,
  ``tool_output``, ``prompt``, ``head_branch=<b>``, ...). ``repo_owner`` /
  ``repo_name`` are lower-cased: GitHub names are case-insensitive and the
  unique key must be too.
* ``telemetry_session_branches`` — every branch a session was on, with the
  first time / ``seq`` it was seen (per-event ``gitBranch`` fields plus
  successful ``git checkout -b`` / ``switch -c`` / ``worktree add -b``
  commands), keyed by the repo it was seen in: ``repo_full_name`` is the
  lower-cased ``owner/name`` resolved from the command's ``-C`` / ``cd``
  directory or the event cwd (git-context roots, else the session cwd), and
  ``''`` when unresolved — such rows never produce ``branch`` links. One
  branch name can appear once per repo (``git -C ../other checkout -b x``).
* ``telemetry_session_pr_retry`` — sessions whose derivation or PR lookup
  failed. Written before the watermark / backfill cursor moves past them;
  the next run re-derives them and deletes the row on success.

All three cascade from ``telemetry_sessions``. Plain tables (same reasoning as
018): rows are replaced per session.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "019"
down_revision = "018"
branch_labels = None
depends_on = None

SOURCES = ("url", "branch", "sha")
CONFIDENCES = ("high", "medium", "low")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _session_fk(table: str) -> None:
    op.create_foreign_key(
        f"fk_{table}_session",
        table,
        "telemetry_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )


def upgrade() -> None:
    if not _is_postgres():
        return
    uuid = postgresql.UUID(as_uuid=False)
    tstz = sa.DateTime(timezone=True)
    now = sa.text("CURRENT_TIMESTAMP")

    op.create_table(
        "telemetry_session_prs",
        sa.Column("session_id", uuid, nullable=False),
        sa.Column("repo_owner", sa.Text(), nullable=False, comment="Lower-cased."),
        sa.Column("repo_name", sa.Text(), nullable=False, comment="Lower-cased."),
        sa.Column("pr_number", sa.Integer(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Text(), nullable=False),
        sa.Column("first_seen_at", tstz, nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False, server_default=""),
        sa.Column("computed_at", tstz, nullable=False, server_default=now),
        sa.CheckConstraint(_in_list("source", SOURCES), name="ck_telemetry_session_prs_source"),
        sa.CheckConstraint(
            _in_list("confidence", CONFIDENCES), name="ck_telemetry_session_prs_confidence"
        ),
        sa.UniqueConstraint(
            "session_id",
            "repo_owner",
            "repo_name",
            "pr_number",
            "source",
            name="uq_telemetry_session_prs",
        ),
    )
    _session_fk("telemetry_session_prs")
    op.create_index(
        "ix_telemetry_session_prs_pr",
        "telemetry_session_prs",
        ["repo_owner", "repo_name", "pr_number"],
    )

    op.create_table(
        "telemetry_session_branches",
        sa.Column("session_id", uuid, nullable=False),
        sa.Column("branch", sa.Text(), nullable=False),
        sa.Column(
            "repo_full_name",
            sa.Text(),
            nullable=False,
            server_default="",
            comment="Lower-cased owner/name the branch was seen in; '' = unresolved.",
        ),
        sa.Column("workdir", sa.Text(), nullable=True),
        sa.Column("first_seen_at", tstz, nullable=False),
        sa.Column("first_seq", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint(
            "session_id", "branch", "repo_full_name", name="uq_telemetry_session_branches"
        ),
    )
    _session_fk("telemetry_session_branches")
    op.create_index(
        "ix_telemetry_session_branches_branch",
        "telemetry_session_branches",
        ["repo_full_name", "branch"],
    )

    op.create_table(
        "telemetry_session_pr_retry",
        sa.Column("session_id", uuid, primary_key=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("first_failed_at", tstz, nullable=False, server_default=now),
        sa.Column("last_failed_at", tstz, nullable=False, server_default=now),
    )
    _session_fk("telemetry_session_pr_retry")


def downgrade() -> None:
    if not _is_postgres():
        return
    op.drop_table("telemetry_session_pr_retry")
    op.drop_table("telemetry_session_branches")
    op.drop_table("telemetry_session_prs")
