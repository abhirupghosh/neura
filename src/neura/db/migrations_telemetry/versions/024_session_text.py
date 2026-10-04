"""L1 session text: redacted natural-language units per session — EXPAND only.

Revision ID: 024_session_text
Revises: 023_commits

Why. Under 3% of ``telemetry_events`` bytes are natural language; the rest is
tool output, harness metadata and duplicate streams. Search, digests and the
knowledge export all want only the language, redacted, indexed. These two
tables hold that projection; :mod:`neura.telemetry.session_text_derivation`
writes them (hourly behind ``TELEMETRY_ROLLUPS_ENABLED``, plus
``scripts/backfill_session_text.py``). Nothing reads them yet.

Tables:

* ``telemetry_session_text`` — one row per natural-language unit: a human
  prompt, a parent agent's brief, assistant text, a compaction summary or
  readable reasoning (``speaker``). Keyed by the source event
  (``session_id``, ``seq``) and ``unit_index`` (one event can yield several
  units: a thinking block and a text block, or a long text split in chunks).
  ``text`` is redacted (:mod:`neura.telemetry.redaction`);
  ``redaction_hits`` counts what was removed. ``family_root_session_id`` is
  the top of the session's subagent / spawn tree, denormalised with the
  session's owner, tool and repo so search can filter without a join.
  ``visibility`` is reserved for per-session controls (default ``team``,
  deliberately unconstrained and unenforced). ``tsv`` is a stored
  ``to_tsvector('english', text)`` behind a GIN index.
* ``telemetry_session_text_state`` — one row per projected session: the
  ``seq`` watermark (``projected_seq``), the family root and whether it is
  final (``root_complete``), counters, the
  ``rule_version`` and speaker-attribution ``context_key`` that produced the
  rows (either changing re-projects the session), the session repo the rows
  were stamped with (``repo_owner`` / ``repo_name``: a re-attributed session
  is found by comparing them with ``telemetry_sessions`` and its rows
  restamped), and ``last_error`` / ``attempts`` for the retry queue.

Both cascade from ``telemetry_sessions``. Plain tables: rows are written per
session, and the new table is not on any hot path (no hypertable).

Downgrade drops both tables and the projection's watermark / backfill cursor
keys in ``telemetry_productivity_state`` (``session_text.*``): left behind,
they would make a re-upgraded database's cron and backfill skip history.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "024_session_text"
down_revision = "023_commits"
branch_labels = None
depends_on = None

SPEAKERS = ("human", "parent_agent", "assistant", "compaction", "reasoning")

#: Adding a FOREIGN KEY takes SHARE ROW EXCLUSIVE on ``telemetry_sessions``,
#: which live ingest writes continuously: fail fast instead of queueing every
#: ingest write behind the migration (same mitigation as 020 / 023). Dropping
#: the tables locks ``telemetry_sessions`` the same way.
_DDL_LOCK_TIMEOUT = "5s"
#: ``telemetry_productivity_state`` keys the projection owns
#: (``session_text_derivation.STATE_*``).
_STATE_KEY_PATTERN = "session_text.%"


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _session_fk(table: str) -> None:
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_DDL_LOCK_TIMEOUT}'"))
    op.create_foreign_key(
        f"fk_{table}_session",
        table,
        "telemetry_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    uuid = postgresql.UUID(as_uuid=False)
    tstz = sa.DateTime(timezone=True)
    now = sa.text("CURRENT_TIMESTAMP")
    zero = sa.text("0")

    op.create_table(
        "telemetry_session_text",
        sa.Column("session_id", uuid, nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False, comment="telemetry_events.seq"),
        sa.Column("unit_index", sa.SmallInteger(), nullable=False, server_default=zero),
        sa.Column(
            "family_root_session_id",
            uuid,
            nullable=False,
            comment="Top of the subagent / spawn tree (telemetry_sessions.id).",
        ),
        sa.Column("speaker", sa.Text(), nullable=False),
        sa.Column("occurred_at", tstz, nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("repo_owner", sa.Text(), nullable=True),
        sa.Column("repo_name", sa.Text(), nullable=True),
        sa.Column("branch", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False, comment="Redacted."),
        sa.Column("redaction_hits", sa.Integer(), nullable=False, server_default=zero),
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
            sa.Computed("to_tsvector('english', text)", persisted=True),
            nullable=False,
        ),
        sa.Column("projected_at", tstz, nullable=False, server_default=now),
        sa.PrimaryKeyConstraint(
            "session_id", "seq", "unit_index", name="pk_telemetry_session_text"
        ),
        sa.CheckConstraint(_in_list("speaker", SPEAKERS), name="ck_telemetry_session_text_speaker"),
    )
    op.create_index(
        "ix_telemetry_session_text_tsv",
        "telemetry_session_text",
        ["tsv"],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_telemetry_session_text_user_time",
        "telemetry_session_text",
        ["user_id", sa.text("occurred_at DESC")],
    )
    op.create_index(
        "ix_telemetry_session_text_family",
        "telemetry_session_text",
        ["family_root_session_id", "occurred_at", "seq"],
    )
    op.create_index(
        "ix_telemetry_session_text_repo_time",
        "telemetry_session_text",
        [sa.text("lower(repo_name)"), sa.text("occurred_at DESC")],
    )
    _session_fk("telemetry_session_text")

    op.create_table(
        "telemetry_session_text_state",
        sa.Column("session_id", uuid, nullable=False),
        sa.Column("family_root_session_id", uuid, nullable=False),
        sa.Column(
            "root_complete",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
            comment="False while the session names a parent that is not uploaded yet.",
        ),
        sa.Column(
            "projected_seq",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("-1"),
            comment="Highest telemetry_events.seq projected.",
        ),
        sa.Column("units", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("redaction_hits", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("rule_version", sa.Text(), nullable=False),
        sa.Column(
            "context_key",
            sa.Text(),
            nullable=False,
            server_default=sa.text("''"),
            comment="Speaker-attribution context (tool, child, automated) the rows used.",
        ),
        sa.Column(
            "repo_owner",
            sa.Text(),
            nullable=True,
            comment="telemetry_sessions.repo_owner the rows were stamped with.",
        ),
        sa.Column(
            "repo_name",
            sa.Text(),
            nullable=True,
            comment="telemetry_sessions.repo_name the rows were stamped with.",
        ),
        sa.Column("projected_at", tstz, nullable=False, server_default=now),
        sa.Column("root_checked_at", tstz, nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=zero),
        sa.PrimaryKeyConstraint("session_id", name="pk_telemetry_session_text_state"),
    )
    op.create_index(
        "ix_telemetry_session_text_state_pending_root",
        "telemetry_session_text_state",
        ["root_checked_at"],
        postgresql_where=sa.text("NOT root_complete"),
    )
    op.create_index(
        "ix_telemetry_session_text_state_failed",
        "telemetry_session_text_state",
        ["attempts", "projected_at"],
        postgresql_where=sa.text("last_error IS NOT NULL"),
    )
    _session_fk("telemetry_session_text_state")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(sa.text(f"SET LOCAL lock_timeout = '{_DDL_LOCK_TIMEOUT}'"))
    op.execute(
        sa.text(f"DELETE FROM telemetry_productivity_state WHERE key LIKE '{_STATE_KEY_PATTERN}'")
    )
    op.drop_table("telemetry_session_text_state")
    op.drop_table("telemetry_session_text")
