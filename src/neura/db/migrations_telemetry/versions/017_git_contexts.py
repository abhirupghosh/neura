"""Daemon-resolved git contexts + ``git_context`` provenance — EXPAND only.

Revision ID: 017
Revises: 016

Why. Every repo attribution the server can make today is inferred from a
string: the payload's git remote (when the vendor ships one), the cwd
shape, or the paths a session touched. None of them knows where a git
toplevel actually is, so a worktree under an unfamiliar directory, or a
clone outside ``~/code``, is either unattributed or guessed. The
``code-telemetry`` daemon can answer that question cheaply on the laptop
(``git rev-parse --show-toplevel`` / ``--git-common-dir`` plus the
``origin`` remote) and ships the answer to ``POST
/api/telemetry/git-context``. This migration stores it.

``telemetry_git_contexts`` — one row per ``(user_id, hostname,
root_path)``: the git toplevel, the remote it resolved to (userinfo
stripped server-side), the owner/name parsed from that remote by the
host-checked ``parse_github_repo_url`` (NULL for a non-GitHub remote),
and the branch/commit at capture time. ``ix_telemetry_git_contexts_host``
serves the only read shape: "all roots for this user on this host", which
ingest and the re-attribution sweep then prefix-match in Python.

``git_context`` provenance. A session whose cwd (or, failing that, whose
touched files) sits under a stored root is attributed with
``repo_source='git_context'`` at rank 3 — the same rank as
``git_remote``. Both CHECKs that record provenance are widened to admit
it, exactly as 016 did for ``file_paths``:

* ``ck_telemetry_sessions_repo_source`` (009 → 016 → here).
* ``ck_session_repos_source`` (011 → 016 → here).

Expand-only. The table is new and nothing reads it until the code that
ships with it does; the constraints only widen. The currently deployed
code keeps working against the migrated database, and a rollback of the
code needs no rollback of the schema. ``downgrade()`` narrows the CHECKs
back to 016's lists and drops the table; it deletes no session rows, so
against a database that already holds ``git_context`` attributions it
fails loudly on the constraint rather than silently discarding them.

Bounded, like 014/016: this runs at container boot under ``timeout 90``
against tables live ingest writes continuously, so every DDL statement
runs under a short ``lock_timeout`` (fail fast, retry next boot) and the
CHECK swaps go ``NOT VALID`` then ``VALIDATE`` so the ACCESS EXCLUSIVE
lock never covers a table scan.
"""

from __future__ import annotations

from collections.abc import Callable

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "017"
down_revision = "016"
branch_labels = None
depends_on = None

_TABLE = "telemetry_git_contexts"

# 016's lists, plus ``git_context``.
_SESSION_REPO_SOURCES = ("git_remote", "cwd_heuristic", "mcp", "file_paths", "git_context")
_SESSION_REPOS_SOURCES = (
    "git_remote",
    "cwd_heuristic",
    "mcp",
    "path_prefix",
    "file_paths",
    "git_context",
)
_PREV_SESSION_REPO_SOURCES = ("git_remote", "cwd_heuristic", "mcp", "file_paths")
_PREV_SESSION_REPOS_SOURCES = ("git_remote", "cwd_heuristic", "mcp", "path_prefix", "file_paths")

_KINDS = ("cwd", "touched_path")

# Same budget and reasoning as 016.
_DDL_LOCK_TIMEOUT = "5s"
_DDL_STATEMENT_TIMEOUT = "60s"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


def _replace(table: str, name: str, column: str, values: tuple[str, ...]) -> None:
    # ``NOT VALID`` skips the scan while ACCESS EXCLUSIVE is held;
    # ``VALIDATE`` only needs SHARE UPDATE EXCLUSIVE, which does not block
    # ingest writes. On upgrade every row already satisfies the narrower
    # predicate, so validation cannot fail.
    op.drop_constraint(name, table, type_="check")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {name} "
        f"CHECK ({column} IS NULL OR {_in_list(column, values)}) NOT VALID"
    )
    op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")


def _bounded(apply: Callable[[], None]) -> None:
    op.execute(f"SET lock_timeout = '{_DDL_LOCK_TIMEOUT}'")
    op.execute(f"SET statement_timeout = '{_DDL_STATEMENT_TIMEOUT}'")
    try:
        apply()
    finally:
        op.execute("SET lock_timeout = DEFAULT")
        op.execute("SET statement_timeout = DEFAULT")


def upgrade() -> None:
    if not _is_postgres():
        return

    def _apply() -> None:
        op.create_table(
            _TABLE,
            sa.Column(
                "id",
                postgresql.UUID(as_uuid=False),
                primary_key=True,
                server_default=sa.text("gen_random_uuid()"),
            ),
            sa.Column("user_id", sa.String(36), nullable=False),
            sa.Column("hostname", sa.Text(), nullable=False),
            sa.Column("root_path", sa.Text(), nullable=False),
            sa.Column("observed_path", sa.Text(), nullable=True),
            sa.Column("kind", sa.Text(), nullable=False),
            sa.Column("remote_url", sa.Text(), nullable=True),
            sa.Column("repo_owner", sa.Text(), nullable=True),
            sa.Column("repo_name", sa.Text(), nullable=True),
            sa.Column("branch", sa.Text(), nullable=True),
            sa.Column("commit", sa.Text(), nullable=True),
            sa.Column(
                "is_worktree",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column("main_repo_path", sa.Text(), nullable=True),
            sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("resolver_version", sa.Integer(), nullable=True),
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
            sa.CheckConstraint(_in_list("kind", _KINDS), name="ck_telemetry_git_contexts_kind"),
            sa.UniqueConstraint(
                "user_id",
                "hostname",
                "root_path",
                name="uq_telemetry_git_contexts_user_host_root",
            ),
        )
        # The unique constraint's index already leads with (user_id,
        # hostname), but it is wide (root_path is in it). The dedicated
        # index documents the read shape and keeps it cheap if the unique
        # key ever changes.
        op.create_index(
            "ix_telemetry_git_contexts_host",
            _TABLE,
            ["user_id", "hostname"],
        )
        _replace(
            "telemetry_sessions",
            "ck_telemetry_sessions_repo_source",
            "repo_source",
            _SESSION_REPO_SOURCES,
        )
        _replace(
            "telemetry_session_repos",
            "ck_session_repos_source",
            "source",
            _SESSION_REPOS_SOURCES,
        )

    _bounded(_apply)


def downgrade() -> None:
    if not _is_postgres():
        return

    def _apply() -> None:
        _replace(
            "telemetry_sessions",
            "ck_telemetry_sessions_repo_source",
            "repo_source",
            _PREV_SESSION_REPO_SOURCES,
        )
        _replace(
            "telemetry_session_repos",
            "ck_session_repos_source",
            "source",
            _PREV_SESSION_REPOS_SOURCES,
        )
        op.drop_index("ix_telemetry_git_contexts_host", table_name=_TABLE)
        op.drop_table(_TABLE)

    _bounded(_apply)
