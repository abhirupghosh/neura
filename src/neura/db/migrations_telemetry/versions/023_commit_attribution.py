"""Commit-based attribution (project 033) — EXPAND only.

Revision ID: 023_commits
Revises: 022_coach

Why. 63% of review comments end up unattributed because the only links between
a PR and a session were "the session opened the PR" and "the session worked on
its head branch". A commit is the unit a reviewer comments on, so these two
tables link commits to sessions:

* ``telemetry_commits`` — one row per ``(repo, sha, user_id)`` reported by the
  agent-skills global ``post-commit`` git hook (``git_commit`` events, see
  :mod:`neura.telemetry.commits`). Tool-agnostic: ``tool`` is the harness
  that made the commit (``human`` when no agent was driving git), and
  ``session_id`` is that harness's *external* session id when it knew one.
  ``repo`` is the lower-cased GitHub ``owner/name`` parsed from the remote, or
  the stripped remote URL for a non-GitHub remote. No FK to
  ``telemetry_sessions``: the hook fires before the daemon has uploaded the
  session (same as ``telemetry_prompt_coach_events``).
* ``telemetry_session_commits`` — abbreviated SHAs a session *printed* when it
  committed (``[branch abc1234] message``), extracted from existing tool output
  by :mod:`neura.telemetry.session_pr_derivation` for every captured tool.
  ``repo_full_name`` is resolved like ``telemetry_session_branches`` (``''``
  when unresolved). Replaced per session with the rest of that derivation.
  ``ix_..._prefix`` on ``left(short_sha, 7)`` serves prefix matching against
  full PR commit SHAs.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "023_commits"
down_revision = "022_coach"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT = "5s"
COMMIT_TOOLS = ("human", "claude", "codex", "grok", "cursor", "devin", "other")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    tstz = sa.DateTime(timezone=True)
    now = sa.text("CURRENT_TIMESTAMP")
    op.create_table(
        "telemetry_commits",
        sa.Column("repo", sa.Text(), nullable=False, comment="Lower-cased owner/name."),
        sa.Column("sha", sa.Text(), nullable=False, comment="Full lower-case SHA."),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column(
            "session_id",
            sa.Text(),
            nullable=True,
            comment="External session id of the harness (not telemetry_sessions.id).",
        ),
        sa.Column("remote_url", sa.Text(), nullable=True),
        sa.Column("branch", sa.Text(), nullable=True),
        sa.Column("cwd", sa.Text(), nullable=True),
        sa.Column("committed_at", tstz, nullable=False),
        sa.Column("received_at", tstz, nullable=False, server_default=now),
        # Per reporter: any authenticated user can report any SHA, so one user's report
        # never blocks or overwrites another's; readers pick the PR author's.
        sa.PrimaryKeyConstraint("repo", "sha", "user_id", name="pk_telemetry_commits"),
        sa.CheckConstraint(_in_list("tool", COMMIT_TOOLS), name="ck_telemetry_commits_tool"),
        sa.CheckConstraint("sha ~ '^[0-9a-f]{40,64}$'", name="ck_telemetry_commits_sha"),
    )
    op.create_index(
        "ix_telemetry_commits_user_time", "telemetry_commits", ["user_id", "committed_at"]
    )

    op.create_table(
        "telemetry_session_commits",
        sa.Column("session_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("short_sha", sa.Text(), nullable=False, comment="Lower-case, 7-40 hex."),
        sa.Column(
            "repo_full_name",
            sa.Text(),
            nullable=False,
            server_default="",
            comment="Lower-cased owner/name the commit was made in; '' = unresolved.",
        ),
        sa.Column("branch", sa.Text(), nullable=True),
        sa.Column("first_seen_at", tstz, nullable=False),
        sa.UniqueConstraint(
            "session_id", "short_sha", "repo_full_name", name="uq_telemetry_session_commits"
        ),
    )
    # The FK takes SHARE ROW EXCLUSIVE on the hot telemetry_sessions table: fail fast
    # instead of queueing every ingest write behind the migration.
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
    op.create_foreign_key(
        "fk_telemetry_session_commits_session",
        "telemetry_session_commits",
        "telemetry_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_telemetry_session_commits_prefix",
        "telemetry_session_commits",
        [sa.text("left(short_sha, 7)")],
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.drop_table("telemetry_session_commits")
    op.drop_index("ix_telemetry_commits_user_time", table_name="telemetry_commits")
    op.drop_table("telemetry_commits")
