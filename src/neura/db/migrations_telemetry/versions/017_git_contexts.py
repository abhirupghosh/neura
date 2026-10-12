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

Uniqueness is on ``(user_id, hostname, md5(root_path))``, not on the raw
path. The route admits roots up to 4096 characters (Linux ``PATH_MAX``),
which is far past the ~2.7 kB B-tree entry limit once UTF-8 and an
incompressible path are involved; a raw-text unique index would reject
such a row with an error that fails the whole multi-row upsert. The
upsert's ``DO UPDATE`` re-checks ``root_path`` equality, so a digest
collision (only ever between one user's own roots on one host) is a
no-op, never a write to the wrong row.

``reattribution_pending`` marks a root whose sessions have not all been
re-attributed yet: set when the root is inserted or its repo identity
moves, cleared by the sweep only once it finishes that root uncapped and
without failures. Every upload re-schedules the pending roots of its
host, so a sweep that hit its session cap, lost rows to lock timeouts, or
died with the API process is resumed by the daemon's next upload instead
of being forgotten.

Bounded, like 014/016: this runs at container boot under ``timeout 90``
against tables live ingest writes continuously, so every DDL statement
runs under a short ``lock_timeout`` (fail fast, retry next boot). The
CHECK swaps go ``NOT VALID`` inside the migration transaction — a
catalog-only change — and ``VALIDATE`` runs *after* that transaction
commits, in an ``autocommit_block``. Doing both in one transaction (as
016 does) keeps the ACCESS EXCLUSIVE lock taken by ``DROP CONSTRAINT``
until commit, so ingest would be blocked for the whole validation scan;
split, the scan holds only SHARE UPDATE EXCLUSIVE, which does not block
ingest writes. A validation that does not fit the budget is logged, not
raised: a ``NOT VALID`` CHECK is still enforced for every new or updated
row, so the schema is correct either way and the operator can run
``ALTER TABLE … VALIDATE CONSTRAINT …`` out of band.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "017"
down_revision = "016"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

_TABLE = "telemetry_git_contexts"
_UNIQUE_INDEX = "uq_telemetry_git_contexts_user_host_root"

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
# Each post-commit ``VALIDATE``. Two of them plus the DDL must fit the
# boot's ``timeout 90``; a table too big for this is left NOT VALID and
# validated out of band.
_VALIDATE_STATEMENT_TIMEOUT = "25s"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


# (table, constraint) pairs whose CHECK was swapped by upgrade and still
# needs ``VALIDATE``.
_SWAPPED_CHECKS = (
    ("telemetry_sessions", "ck_telemetry_sessions_repo_source"),
    ("telemetry_session_repos", "ck_session_repos_source"),
)


def _replace(
    table: str, name: str, column: str, values: tuple[str, ...], *, validate: bool
) -> None:
    # Catalog-only while ACCESS EXCLUSIVE is held. ``validate=True`` scans
    # the table *inside* the same transaction — only the downgrade does
    # that, deliberately, so a narrowing that existing rows violate fails
    # atomically. Upgrade validates after commit (:func:`_validate_checks`).
    # ``IF EXISTS``: upgrade must be re-runnable — see :func:`upgrade`.
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {name} "
        f"CHECK ({column} IS NULL OR {_in_list(column, values)}) NOT VALID"
    )
    if validate:
        op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")


def _validate_checks() -> None:
    """``VALIDATE`` the widened CHECKs outside the DDL transaction.

    ``autocommit_block`` commits the migration transaction first, which
    releases the ACCESS EXCLUSIVE locks the swaps took; each ``VALIDATE``
    then runs as its own statement holding SHARE UPDATE EXCLUSIVE only.
    On upgrade every row already satisfies the narrower predicate, so the
    only way this fails is the lock or statement budget — logged, never
    raised (a ``NOT VALID`` CHECK still constrains every new write).
    """
    with op.get_context().autocommit_block():
        op.execute(f"SET lock_timeout = '{_DDL_LOCK_TIMEOUT}'")
        op.execute(f"SET statement_timeout = '{_VALIDATE_STATEMENT_TIMEOUT}'")
        try:
            for table, name in _SWAPPED_CHECKS:
                try:
                    op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")
                except Exception as exc:  # noqa: BLE001 — deliberately non-fatal
                    log.warning(
                        "telemetry migration 017: %s.%s left NOT VALID (%s). It is still "
                        "enforced for new rows; finish with `ALTER TABLE %s VALIDATE "
                        "CONSTRAINT %s` out of band.",
                        table,
                        name,
                        exc,
                        table,
                        name,
                    )
        finally:
            op.execute("SET lock_timeout = DEFAULT")
            op.execute("SET statement_timeout = DEFAULT")


def _bounded(apply: Callable[[], None]) -> None:
    op.execute(f"SET lock_timeout = '{_DDL_LOCK_TIMEOUT}'")
    op.execute(f"SET statement_timeout = '{_DDL_STATEMENT_TIMEOUT}'")
    # Reset only on success. After a failure the transaction is aborted, so a
    # reset would raise InFailedSQLTransactionError and hide the real error
    # (a LockNotAvailable, say); the rollback reverts these non-LOCAL SETs.
    apply()
    op.execute("SET lock_timeout = DEFAULT")
    op.execute("SET statement_timeout = DEFAULT")


def upgrade() -> None:
    """Idempotent: safe to re-run after a partial apply.

    :func:`_validate_checks` commits the DDL transaction *before* Alembic
    stamps ``alembic_version``. If the boot's ``timeout 90`` kills the
    process during validation, the table and the widened CHECKs are
    committed while the version still reads 016, and the next boot runs
    this again — so every statement tolerates its own prior success.
    """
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
                "reattribution_pending",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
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
            if_not_exists=True,
        )
        # Fixed-width key: see the module docstring. The upsert's
        # ``ON CONFLICT (user_id, hostname, md5(root_path))`` infers this.
        op.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {_UNIQUE_INDEX} "
            f"ON {_TABLE} (user_id, hostname, md5(root_path))"
        )
        # The only read shape: "all roots for this user on this host".
        op.create_index(
            "ix_telemetry_git_contexts_host",
            _TABLE,
            ["user_id", "hostname"],
            if_not_exists=True,
        )
        _replace(
            "telemetry_sessions",
            "ck_telemetry_sessions_repo_source",
            "repo_source",
            _SESSION_REPO_SOURCES,
            validate=False,
        )
        _replace(
            "telemetry_session_repos",
            "ck_session_repos_source",
            "source",
            _SESSION_REPOS_SOURCES,
            validate=False,
        )

    _bounded(_apply)
    _validate_checks()


def downgrade() -> None:
    if not _is_postgres():
        return

    def _apply() -> None:
        _replace(
            "telemetry_sessions",
            "ck_telemetry_sessions_repo_source",
            "repo_source",
            _PREV_SESSION_REPO_SOURCES,
            validate=True,
        )
        _replace(
            "telemetry_session_repos",
            "ck_session_repos_source",
            "source",
            _PREV_SESSION_REPOS_SOURCES,
            validate=True,
        )
        op.drop_index("ix_telemetry_git_contexts_host", table_name=_TABLE)
        op.drop_table(_TABLE)

    _bounded(_apply)
