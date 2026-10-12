"""Admit ``file_paths`` as a repo-attribution provenance — EXPAND only.

Revision ID: 016
Revises: 015

Why. ``telemetry_sessions.repo_owner/repo_name`` are derived from two
signals today: the git remote (``repo_source='git_remote'``) and the
session ``cwd`` (``'cwd_heuristic'``). On prod, ~89% of two teammates'
sessions carry neither — their ``cwd`` is a worktree shape the heuristic
did not know, and their remote is a bare filesystem path. But those same
sessions *read and edited files* under a recognisable clone prefix, so
the repo was sitting in the knowledge-touch facts the whole time.

``'file_paths'`` is that third signal. It is ranked **below**
``cwd_heuristic`` and ``git_remote`` (see
:data:`neura.telemetry.repo_derivation.REPO_SOURCE_RANKS`) because it is
inferred from what a session *touched*, not from where it was launched:
it fills a hole, it never corrects a launch-derived answer. Ingest only
writes it when ``repo_name IS NULL``.

Expand-only, and why there is nothing to contract. Both constraints are
widened, never narrowed — every value that validated before still
validates, so the currently deployed code keeps working unchanged
against the migrated database and a rollback of the *code* needs no
rollback of the *schema*. ``downgrade()`` restores the narrower lists,
which is only safe once no ``file_paths`` rows exist; it deletes
nothing, so a downgrade against a database that has them will fail loudly
on the constraint rather than silently discard attribution.

Two constraints, because two tables record provenance:

* ``ck_telemetry_sessions_repo_source`` (migration 009) — the session's
  own primary repo.
* ``ck_session_repos_source`` (migration 011) — the ``telemetry_session_repos``
  fan-out, which ``upsert_session`` stamps with the session's
  ``repo_source`` for the ``primary`` row.

No data is rewritten here. Recovering the ~89% of existing rows is the
backfill script's job (``scripts/backfill_telemetry_repo_attribution.py``),
which is idempotent and re-runnable and deliberately not wired into the
migration — a migration that recomputes millions of rows inside a
transaction is an outage, not an upgrade.
"""

from __future__ import annotations

from collections.abc import Callable

from alembic import op

revision = "016"
down_revision = "015"
branch_labels = None
depends_on = None

# 009's list, plus ``file_paths``.
_SESSION_REPO_SOURCES = ("git_remote", "cwd_heuristic", "mcp", "file_paths")
# 011's list (which already carries ``path_prefix`` for ``extra`` rows),
# plus ``file_paths``.
_SESSION_REPOS_SOURCES = ("git_remote", "cwd_heuristic", "mcp", "path_prefix", "file_paths")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


# Lock budget. This runs at container boot under ``timeout 90`` in the
# Dockerfile, against tables live ingest writes to continuously. Swapping a
# CHECK constraint needs ACCESS EXCLUSIVE; if an in-flight ingest
# transaction holds the row lock, the ALTER would queue — and every ingest
# query would queue behind the ALTER — until the 90s budget kills the boot.
# A short ``lock_timeout`` fails fast and retryably instead (the next boot
# tries again), which is the same mitigation migration 014 uses.
_DDL_LOCK_TIMEOUT = "5s"
_DDL_STATEMENT_TIMEOUT = "60s"


def _replace(table: str, name: str, column: str, values: tuple[str, ...]) -> None:
    # ``NOT VALID`` skips the scan while the ACCESS EXCLUSIVE lock is held;
    # ``VALIDATE`` then only needs SHARE UPDATE EXCLUSIVE, which does not
    # block ingest writes. Every existing row already satisfied the narrower
    # predicate, so validation cannot fail on upgrade.
    op.drop_constraint(name, table, type_="check")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {name} "
        f"CHECK ({column} IS NULL OR {_in_list(column, values)}) NOT VALID"
    )
    op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")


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
    if not _is_postgres():
        return

    def _apply() -> None:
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
            ("git_remote", "cwd_heuristic", "mcp"),
        )
        _replace(
            "telemetry_session_repos",
            "ck_session_repos_source",
            "source",
            ("git_remote", "cwd_heuristic", "mcp", "path_prefix"),
        )

    _bounded(_apply)
