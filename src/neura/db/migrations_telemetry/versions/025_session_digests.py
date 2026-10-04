"""L2 session digests: one LLM-written page per human session family — EXPAND only.

Revision ID: 025_session_digests
Revises: 024_session_text

Why. The L1 session text (024) makes every natural-language unit searchable,
but nobody reads a family's 100k tokens to learn what it did. A digest is the
page they would read instead: what was attempted, how it ended, the decisions
and their reasons, the dead ends, the gotchas, the artifacts and the
follow-ups. :mod:`neura.telemetry.session_digest_derivation` writes it from
the family's L1 text plus the existing fact tables (hourly behind
``TELEMETRY_ROLLUPS_ENABLED`` *and* ``TELEMETRY_DIGESTS_ENABLED``, plus
``scripts/backfill_session_digests.py``); search, the session page and the
workbench MCP read it.

Tables:

* ``telemetry_session_digests`` — one row per human-driven family, keyed by
  the family root (``telemetry_sessions.id``). ``title`` / ``goal`` /
  ``outcome`` / ``decisions`` / ``dead_ends`` / ``gotchas`` / ``follow_ups``
  come from the model and are redacted again before they are stored;
  ``artifacts`` (repos, branches, PRs, commits, files touched) come from the
  fact tables, not the model. ``summary_md`` is the rendered page. The root's
  owner / tool / repo / branch and the family's activity span are
  denormalised so search can filter digests without a join. What the digest
  covered is ``source_watermark`` (latest L1 ``occurred_at``) plus
  ``source_units``: either moving past it makes the family eligible again.
  ``source_read_at`` is when that input was read (database clock): a family
  member projected after it is the cue to look again.
  ``redaction_version`` is the redactor the stored text went through — rows
  under an older one are left out of search and re-scrubbed by the hourly
  job (no model call). ``prompt_version`` is the prompt that produced it.
  ``visibility`` is reserved for per-session controls (default ``team``,
  unconstrained and unenforced, same as 024). ``tsv`` weights title (A), goal
  (B) and the page (C) behind a GIN index.
* ``telemetry_session_digest_state`` — families whose digest failed:
  ``attempts``, ``last_error`` (never model output or prompt text) and
  ``next_attempt_at`` (exponential backoff), so a broken family cannot spend
  the daily token budget hour after hour. ``deferrals`` counts tries that a
  gateway-wide failure pushed back without counting an attempt (capped: past
  the cap a deferral counts as an attempt); ``rate_limits`` counts tries a
  429 pushed back (never an attempt, never capped — it only doubles the wait).

Every statement here runs in Alembic's one migration transaction, so the
tables, their indexes, the foreign keys and the ``alembic_version`` stamp
commit together or not at all: a boot killed half-way (the container CMD runs
this tree under ``timeout 90``) leaves nothing behind and the next boot simply
runs 025 again. The two ``CONCURRENTLY`` indexes the job wants on the large,
live 024 tables are a separate revision (026) for exactly that reason. Both
new tables cascade from ``telemetry_sessions``. The daily token ledger lives in
``telemetry_productivity_state`` (``session_digest.*`` keys); downgrade drops
those keys with the tables.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "025_session_digests"
down_revision = "024_session_text"
branch_labels = None
depends_on = None

OUTCOMES = ("shipped", "partial", "abandoned", "exploratory", "unknown")

#: Same mitigation as 020 / 023 / 024: adding (or dropping) a FOREIGN KEY to
#: ``telemetry_sessions`` takes SHARE ROW EXCLUSIVE on a table live ingest
#: writes continuously — fail fast rather than queue ingest behind it.
_DDL_LOCK_TIMEOUT = "5s"
#: ``telemetry_productivity_state`` keys the digest job owns
#: (``session_digest_derivation.STATE_*``).
_STATE_KEY_PATTERN = "session_digest.%"

#: Weighted search vector over the three fields a reader scans first. Every
#: function here is immutable (``to_tsvector`` with a constant config), as a
#: stored generated column requires.
_TSV_SQL = (
    "setweight(to_tsvector('english', coalesce(title, '')), 'A') || "
    "setweight(to_tsvector('english', coalesce(goal, '')), 'B') || "
    "setweight(to_tsvector('english', coalesce(summary_md, '')), 'C')"
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _session_fk(table: str) -> None:
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_DDL_LOCK_TIMEOUT}'"))
    op.create_foreign_key(
        f"fk_{table}_session",
        table,
        "telemetry_sessions",
        ["family_root_session_id"],
        ["id"],
        ondelete="CASCADE",
    )


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    uuid = postgresql.UUID(as_uuid=False)
    jsonb = postgresql.JSONB()
    tstz = sa.DateTime(timezone=True)
    now = sa.text("CURRENT_TIMESTAMP")
    zero = sa.text("0")
    empty_list = sa.text("'[]'::jsonb")

    op.create_table(
        "telemetry_session_digests",
        sa.Column(
            "family_root_session_id",
            uuid,
            nullable=False,
            comment="Family root (telemetry_sessions.id); the digest covers its whole tree.",
        ),
        sa.Column("user_id", sa.String(36), nullable=False, comment="The root's owner."),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("repo_owner", sa.Text(), nullable=True),
        sa.Column("repo_name", sa.Text(), nullable=True),
        sa.Column("branch", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("outcome", sa.Text(), nullable=False, server_default=sa.text("'unknown'")),
        sa.Column(
            "decisions",
            jsonb,
            nullable=False,
            server_default=empty_list,
            comment="[{what, why, alternatives_rejected}]",
        ),
        sa.Column(
            "dead_ends",
            jsonb,
            nullable=False,
            server_default=empty_list,
            comment="[{tried, why_failed}]",
        ),
        sa.Column(
            "gotchas",
            jsonb,
            nullable=False,
            server_default=empty_list,
            comment="[{symptom, cause, fix}]",
        ),
        sa.Column(
            "artifacts",
            jsonb,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
            comment="{repos, branches, prs, commits, files_touched} from the fact tables.",
        ),
        sa.Column("follow_ups", jsonb, nullable=False, server_default=empty_list),
        sa.Column("summary_md", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=False),
        sa.Column("redaction_version", sa.Text(), nullable=False),
        sa.Column("redaction_hits", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default=zero),
        sa.Column(
            "source_watermark",
            tstz,
            nullable=True,
            comment="Latest telemetry_session_text.occurred_at the digest covered.",
        ),
        sa.Column(
            "source_units",
            sa.Integer(),
            nullable=False,
            server_default=zero,
            comment="L1 units in the family when the digest was built.",
        ),
        sa.Column("source_sessions", sa.Integer(), nullable=False, server_default=zero),
        sa.Column(
            "source_read_at",
            tstz,
            nullable=False,
            server_default=now,
            comment="Database time the input was read; later projections count as new.",
        ),
        sa.Column("family_started_at", tstz, nullable=True),
        sa.Column("family_last_activity_at", tstz, nullable=True),
        sa.Column("generated_at", tstz, nullable=False, server_default=now),
        sa.Column(
            "visibility",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'team'"),
            comment="Reserved for per-session controls; not enforced yet.",
        ),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed(_TSV_SQL, persisted=True),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("family_root_session_id", name="pk_telemetry_session_digests"),
        sa.CheckConstraint(
            _in_list("outcome", OUTCOMES), name="ck_telemetry_session_digests_outcome"
        ),
    )
    op.create_index(
        "ix_telemetry_session_digests_tsv",
        "telemetry_session_digests",
        ["tsv"],
        postgresql_using="gin",
    )
    # The export cursor (generated_at, id) and "newest digests first".
    op.create_index(
        "ix_telemetry_session_digests_generated",
        "telemetry_session_digests",
        ["generated_at", "family_root_session_id"],
    )
    op.create_index(
        "ix_telemetry_session_digests_user_time",
        "telemetry_session_digests",
        ["user_id", sa.text("family_last_activity_at DESC")],
    )
    op.create_index(
        "ix_telemetry_session_digests_stale_redaction",
        "telemetry_session_digests",
        ["redaction_version"],
    )
    _session_fk("telemetry_session_digests")

    op.create_table(
        "telemetry_session_digest_state",
        sa.Column("family_root_session_id", uuid, nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=zero),
        sa.Column(
            "deferrals",
            sa.Integer(),
            nullable=False,
            server_default=zero,
            comment="Tries a gateway-wide failure deferred (no attempt counted).",
        ),
        sa.Column(
            "rate_limits",
            sa.Integer(),
            nullable=False,
            server_default=zero,
            comment="Tries a 429 deferred (no attempt counted, no cap; doubles the wait).",
        ),
        sa.Column(
            "last_error",
            sa.Text(),
            nullable=True,
            comment="Fixed text, status codes and request ids only.",
        ),
        sa.Column("last_attempt_at", tstz, nullable=False, server_default=now),
        sa.Column("next_attempt_at", tstz, nullable=False, server_default=now),
        sa.PrimaryKeyConstraint("family_root_session_id", name="pk_telemetry_session_digest_state"),
    )
    op.create_index(
        "ix_telemetry_session_digest_state_next",
        "telemetry_session_digest_state",
        ["next_attempt_at"],
    )
    _session_fk("telemetry_session_digest_state")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_DDL_LOCK_TIMEOUT}'"))
    op.execute(
        sa.text(f"DELETE FROM telemetry_productivity_state WHERE key LIKE '{_STATE_KEY_PATTERN}'")
    )
    op.drop_table("telemetry_session_digest_state")
    op.drop_table("telemetry_session_digests")
