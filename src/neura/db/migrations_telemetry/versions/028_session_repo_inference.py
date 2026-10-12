"""jev repository attribution: inference records, ``jev`` provenance, confidence — EXPAND only.

Revision ID: 028_session_repo_inference
Revises: 027_digest_export_feed

Why. Deterministic attribution (git remote, git context, cwd, touched paths;
016 / 017 and ``scripts/backfill_telemetry_repo_attribution.py``) cannot name
the repository of a session started in a multi-repo root (``~/code``, ``~``,
``/tmp``) or one whose events carry no cwd at all — but the transcript says
what was worked on. :mod:`neura.telemetry.repo_attribution_derivation` asks the
jev evaluation model, once per human session family, which repository was the
primary one and which others were touched, and writes the answer *below* every
deterministic source (``REPO_SOURCE_RANKS['jev']`` is the lowest rung).

What.

* ``telemetry_session_repo_inference`` — one row per ``(family root,
  question-set version)``: the candidates asked (with the evidence that put
  each on the list), jev's raw answers, the decision (primary + secondaries,
  with the thresholds that made it), what the input covered
  (``source_watermark`` / ``source_units`` / ``source_read_at``, the same
  coverage contract as the 025 digests), the input size and cost, the gateway
  request id, and ``attempts`` / ``last_error`` / ``next_attempt_at`` for
  retries. ``inferred_at`` is NULL until an inference has succeeded; a failed
  re-inference keeps the previous answer. Cascades from the root session.
* ``telemetry_session_repos.confidence`` — the probability behind a ``jev``
  row (NULL for deterministic rows), plus a partial index the job's upkeep
  uses to clear a confidence left on a row a deterministic source took over.
* CHECK widening, the 016 / 017 way: ``repo_source`` and the fan-out
  ``source`` admit ``'jev'``; the fan-out ``role`` admits ``'secondary'``
  (another repository the model says the session touched).

Bounded and re-runnable exactly like 017: DDL under a short ``lock_timeout``
(this runs at container boot under ``timeout 90`` against tables live ingest
writes), CHECK swaps ``NOT VALID`` inside the migration transaction and
``VALIDATE``-d after it commits, so a boot killed during validation re-runs
an upgrade every statement of which tolerates its own prior success.

Downgrade works against a database that has jev attributions: it first
removes what the job wrote — sessions whose repo came from ``jev`` go back to
NULL (they were NULL before, by construction), ``jev`` fan-out rows and
``secondary`` rows are deleted — then narrows the CHECKs (validated in the same
transaction, so a narrowing something else violates fails atomically), drops
the column, the index, the table and the job's ``repo_inference.*`` state
keys. Everything removed is derived and is recreated by re-running the
backfill after a re-upgrade. Digest rows the job re-labelled keep their repo
columns (unconstrained text; the next digest of the family rewrites them).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "028_session_repo_inference"
down_revision = "027_digest_export_feed"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

TABLE = "telemetry_session_repo_inference"
CONFIDENCE_INDEX = "ix_session_repos_confidence"

# 017's lists, plus ``jev`` (and ``secondary`` for the role).
_PREV_SESSION_REPO_SOURCES = ("git_remote", "cwd_heuristic", "mcp", "file_paths", "git_context")
_SESSION_REPO_SOURCES = (*_PREV_SESSION_REPO_SOURCES, "jev")
_PREV_SESSION_REPOS_SOURCES = (
    "git_remote",
    "cwd_heuristic",
    "mcp",
    "path_prefix",
    "file_paths",
    "git_context",
)
_SESSION_REPOS_SOURCES = (*_PREV_SESSION_REPOS_SOURCES, "jev")
_PREV_ROLES = ("primary", "extra")
_ROLES = (*_PREV_ROLES, "secondary")

#: ``telemetry_productivity_state`` keys the job owns
#: (``repo_attribution_derivation.STATE_*``).
_STATE_KEY_PATTERN = "repo_inference.%"

# Same budgets and reasoning as 016 / 017.
_DDL_LOCK_TIMEOUT = "5s"
_DDL_STATEMENT_TIMEOUT = "60s"
_VALIDATE_STATEMENT_TIMEOUT = "25s"

#: ``(table, constraint, column, widened values, previous values, nullable)``.
_CHECKS = (
    (
        "telemetry_sessions",
        "ck_telemetry_sessions_repo_source",
        "repo_source",
        _SESSION_REPO_SOURCES,
        _PREV_SESSION_REPO_SOURCES,
        True,
    ),
    (
        "telemetry_session_repos",
        "ck_session_repos_source",
        "source",
        _SESSION_REPOS_SOURCES,
        _PREV_SESSION_REPOS_SOURCES,
        True,
    ),
    ("telemetry_session_repos", "ck_session_repos_role", "role", _ROLES, _PREV_ROLES, False),
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    rendered = ",".join(f"'{v}'" for v in values)
    return f"{column} IN ({rendered})"


def _replace_check(
    table: str,
    name: str,
    column: str,
    values: tuple[str, ...],
    *,
    nullable: bool,
    validate: bool,
) -> None:
    predicate = _in_list(column, values)
    if nullable:
        predicate = f"{column} IS NULL OR {predicate}"
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({predicate}) NOT VALID")
    if validate:
        op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")


def _validate_checks() -> None:
    """``VALIDATE`` the widened CHECKs after the DDL transaction commits (see 017)."""
    with op.get_context().autocommit_block():
        op.execute(f"SET lock_timeout = '{_DDL_LOCK_TIMEOUT}'")
        op.execute(f"SET statement_timeout = '{_VALIDATE_STATEMENT_TIMEOUT}'")
        try:
            for table, name, *_ in _CHECKS:
                try:
                    op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")
                except Exception as exc:  # noqa: BLE001 — deliberately non-fatal
                    log.warning(
                        "telemetry migration 028: %s.%s left NOT VALID (%s). It is still "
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


def _create_table() -> None:
    uuid = postgresql.UUID(as_uuid=False)
    jsonb = postgresql.JSONB()
    tstz = sa.DateTime(timezone=True)
    now = sa.text("CURRENT_TIMESTAMP")
    zero = sa.text("0")
    op.create_table(
        TABLE,
        sa.Column(
            "family_root_session_id",
            uuid,
            nullable=False,
            comment="Family root (telemetry_sessions.id); one inference covers its whole tree.",
        ),
        sa.Column(
            "question_set_version",
            sa.Text(),
            nullable=False,
            comment="QuestionSet.key that produced the answer, e.g. repo_attribution.v1.",
        ),
        sa.Column("user_id", sa.String(36), nullable=False, comment="The root's owner."),
        sa.Column(
            "candidates",
            jsonb,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
            comment="[{label, repo_owner, repo_name, evidence}] asked, plus the none option.",
        ),
        sa.Column(
            "probabilities",
            jsonb,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
            comment="jev's raw answers by question name, kept for audit and re-thresholding.",
        ),
        sa.Column("primary_owner", sa.Text(), nullable=True),
        sa.Column("primary_name", sa.Text(), nullable=True),
        sa.Column(
            "primary_probability",
            sa.REAL(),
            nullable=True,
            comment="Probability of the top choice (also when it fell short or was none).",
        ),
        sa.Column(
            "secondaries",
            jsonb,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
            comment="[{repo_owner, repo_name, probability}] past the secondary threshold.",
        ),
        sa.Column(
            "decision",
            jsonb,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
            comment="The thresholds and the top choice the decision used.",
        ),
        sa.Column(
            "source_watermark",
            tstz,
            nullable=True,
            comment="Latest telemetry_session_text.occurred_at the input covered.",
        ),
        sa.Column("source_units", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("source_sessions", sa.Integer(), nullable=False, server_default=zero),
        sa.Column(
            "source_read_at",
            tstz,
            nullable=True,
            comment="Database time the input was read; later projections count as new.",
        ),
        sa.Column("input_chars", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("cost_usd", sa.Numeric(12, 8), nullable=True),
        sa.Column("request_id", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), nullable=True),
        sa.Column(
            "applied_sessions",
            sa.Integer(),
            nullable=False,
            server_default=zero,
            comment="Family sessions whose own repo the answer filled.",
        ),
        sa.Column("inferred_at", tstz, nullable=True, comment="NULL until one succeeded."),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=zero),
        sa.Column(
            "last_error",
            sa.Text(),
            nullable=True,
            comment="Fixed text, status codes and request ids only.",
        ),
        sa.Column("last_attempt_at", tstz, nullable=True),
        sa.Column("next_attempt_at", tstz, nullable=False, server_default=now),
        sa.Column("created_at", tstz, nullable=False, server_default=now),
        sa.PrimaryKeyConstraint(
            "family_root_session_id",
            "question_set_version",
            name="pk_telemetry_session_repo_inference",
        ),
        sa.CheckConstraint(
            "primary_probability IS NULL OR primary_probability BETWEEN 0 AND 1",
            name="ck_telemetry_session_repo_inference_probability",
        ),
        sa.ForeignKeyConstraint(
            ["family_root_session_id"],
            ["telemetry_sessions.id"],
            name=f"fk_{TABLE}_session",
            ondelete="CASCADE",
        ),
        if_not_exists=True,
    )


def upgrade() -> None:
    """Idempotent: safe to re-run after a partial apply (see 017)."""
    if not _is_postgres():
        return

    def _apply() -> None:
        _create_table()
        op.execute("ALTER TABLE telemetry_session_repos ADD COLUMN IF NOT EXISTS confidence real")
        op.execute(
            "COMMENT ON COLUMN telemetry_session_repos.confidence IS "
            "'Probability behind a jev row; NULL for deterministic rows.'"
        )
        op.execute(
            "ALTER TABLE telemetry_session_repos "
            "DROP CONSTRAINT IF EXISTS ck_session_repos_confidence"
        )
        op.execute(
            "ALTER TABLE telemetry_session_repos ADD CONSTRAINT ck_session_repos_confidence "
            "CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1)"
        )
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {CONFIDENCE_INDEX} ON telemetry_session_repos "
            "(session_id) WHERE confidence IS NOT NULL"
        )
        for table, name, column, values, _prev, nullable in _CHECKS:
            _replace_check(table, name, column, values, nullable=nullable, validate=False)

    _bounded(_apply)
    _validate_checks()


def downgrade() -> None:
    if not _is_postgres():
        return

    def _apply() -> None:
        # What the job wrote, so the narrower CHECKs validate. A session's
        # ``jev`` repo was only ever written into a NULL slot.
        op.execute(
            "UPDATE telemetry_sessions SET repo_owner = NULL, repo_name = NULL, "
            "repo_source = NULL WHERE repo_source = 'jev'"
        )
        op.execute("DELETE FROM telemetry_session_repos WHERE source = 'jev' OR role = 'secondary'")
        for table, name, column, _values, prev, nullable in _CHECKS:
            _replace_check(table, name, column, prev, nullable=nullable, validate=True)
        op.execute(f"DROP INDEX IF EXISTS {CONFIDENCE_INDEX}")
        op.execute(
            "ALTER TABLE telemetry_session_repos DROP CONSTRAINT IF EXISTS "
            "ck_session_repos_confidence"
        )
        op.execute("ALTER TABLE telemetry_session_repos DROP COLUMN IF EXISTS confidence")
        op.execute(f"DROP TABLE IF EXISTS {TABLE}")
        op.execute(
            sa.text("DELETE FROM telemetry_productivity_state WHERE key LIKE :pattern").bindparams(
                pattern=_STATE_KEY_PATTERN
            )
        )

    _bounded(_apply)
