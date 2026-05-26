"""Create the agent_orchestrator schema, claim/repo/progress/question/learning tables.

Revision ID: 037_agent_orchestrator
Revises: 036_tasks_linear_sync
Create Date: 2026-05-26

Phase 1 of project 013 (MCP Ticket Orchestration). Adds the Postgres
schema ``agent_orchestrator`` and the five tables required by the
ticket-claim, ticket-progress, ask-user-question, and ticket-learning
flows. No MCP server is wired up in this revision — that lands in PR 2.

Tables (all under the ``agent_orchestrator`` schema):

* ``ticket_claim`` — one row per claim attempt; at most one active
  (``released_at IS NULL``) row per ``linear_issue_id`` enforced by a
  unique partial index. Heartbeat + reaper semantics in ADR-0017.
* ``ticket_repos`` — many-to-one mapping from a Linear ticket to the
  repositories its agents may touch (e.g. ``abhirupghosh/neura``
  + ``abhirupghosh/frontend``).
* ``ticket_progress`` — append-only structured progress updates fanned
  out to Linear comments + Slack DMs in PR 3.
* ``ticket_question`` — blocking ``ask_user_question`` rows; PR 4 adds
  the Slack interactivity webhook that fills ``answer`` / ``answered_at``.
* ``ticket_learning`` — ticket-scoped agent memory, mirroring
  ``agent_workbench.agent_learning`` (tsvector + GIN tags + BTREE
  recency).

The unique partial index ``uq_ticket_claim_active`` is the atomic guard
for ``claim_ticket``. We emit ``CREATE UNIQUE INDEX`` (non-concurrent)
inside the migration body so it runs inside Alembic's transaction;
production runbooks should swap to ``CREATE UNIQUE INDEX CONCURRENTLY``
when applying to a hot DB to avoid blocking writes (see ADR-0017
§Consequences).

All ``*_user_id`` columns are UUID strings keyed to ``users.id`` with
**no FK constraint** — the same loose-coupling pattern used by
``agent_workbench`` so legacy ID values do not block writes.

Postgres-only: the project's Alembic env rejects non-Postgres URLs,
but we still guard the schema-creation block on dialect name so a
SQLite-shaped unit test can import this module without raising.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "037_agent_orchestrator"
down_revision = "036_tasks_linear_sync"
branch_labels = None
depends_on = None


SCHEMA = "agent_orchestrator"


def _is_postgres() -> bool:
    """Return True iff the active dialect is Postgres.

    Defense-in-depth: alembic env already enforces Postgres-only, but
    keeping the gate here lets the module import cleanly in non-Postgres
    test harnesses without exploding at `op.execute`.
    """
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        # Non-Postgres dialects (e.g. sqlite in some unit tests) get a
        # no-op upgrade. Repositories under this schema only run against
        # Postgres anyway.
        return

    op.execute(sa.text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
    op.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))

    # ------------------------------------------------------------------
    # ticket_claim
    # ------------------------------------------------------------------
    op.create_table(
        "ticket_claim",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column("linear_issue_id", sa.Text(), nullable=False),
        sa.Column(
            "claim_token",
            postgresql.UUID(as_uuid=False),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
            unique=True,
        ),
        sa.Column("claimed_by_user_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column(
            "claimed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "last_heartbeat_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_reason", sa.Text(), nullable=True),
        sa.Column(
            "claim_ttl_seconds",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1800"),
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.CheckConstraint(
            "released_reason IS NULL OR released_reason IN ("
            "'manual_release','heartbeat_timeout','workflow_terminal','client_disconnect'"
            ")",
            name="ck_ticket_claim_released_reason",
        ),
        schema=SCHEMA,
    )

    # Unique partial index — the atomic single-active-claim guard (ADR-0017).
    # Use the non-concurrent form here so it runs inside Alembic's
    # transaction; production runbooks can re-create as CONCURRENTLY
    # outside a transaction if the table is hot.
    op.execute(
        sa.text(
            f"CREATE UNIQUE INDEX uq_ticket_claim_active "
            f"ON {SCHEMA}.ticket_claim (linear_issue_id) "
            f"WHERE released_at IS NULL"
        )
    )
    op.create_index(
        "idx_ticket_claim_issue",
        "ticket_claim",
        ["linear_issue_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "idx_ticket_claim_heartbeat",
        "ticket_claim",
        ["last_heartbeat_at"],
        schema=SCHEMA,
        postgresql_where=sa.text("released_at IS NULL"),
    )

    # ------------------------------------------------------------------
    # ticket_repos
    # ------------------------------------------------------------------
    op.create_table(
        "ticket_repos",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("linear_issue_id", sa.Text(), nullable=False),
        sa.Column("repo_full_name", sa.Text(), nullable=False),
        sa.Column(
            "added_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("added_by_user_id", postgresql.UUID(as_uuid=False), nullable=True),
        sa.UniqueConstraint(
            "linear_issue_id",
            "repo_full_name",
            name="uq_ticket_repos_issue_repo",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "idx_ticket_repos_issue",
        "ticket_repos",
        ["linear_issue_id"],
        schema=SCHEMA,
    )

    # ------------------------------------------------------------------
    # ticket_progress
    # ------------------------------------------------------------------
    op.create_table(
        "ticket_progress",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("claim_token", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column("linear_issue_id", sa.Text(), nullable=False),
        sa.Column("agent_user_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column(
            "evidence_refs",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["claim_token"],
            [f"{SCHEMA}.ticket_claim.claim_token"],
            name="fk_ticket_progress_claim_token",
            ondelete="SET NULL",
        ),
        schema=SCHEMA,
    )
    # Compound index drives the per-ticket progress feed (most-recent first).
    op.execute(
        sa.text(
            f"CREATE INDEX idx_ticket_progress_issue_recent "
            f"ON {SCHEMA}.ticket_progress (linear_issue_id, created_at DESC)"
        )
    )

    # ------------------------------------------------------------------
    # ticket_question
    # ------------------------------------------------------------------
    op.create_table(
        "ticket_question",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "question_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
            unique=True,
        ),
        sa.Column("claim_token", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column("linear_issue_id", sa.Text(), nullable=False),
        sa.Column("asker_user_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("options", postgresql.JSONB(), nullable=True),
        sa.Column("slack_message_ts", sa.Text(), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("answered_by_user_id", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["claim_token"],
            [f"{SCHEMA}.ticket_claim.claim_token"],
            name="fk_ticket_question_claim_token",
            ondelete="SET NULL",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "idx_ticket_question_issue",
        "ticket_question",
        ["linear_issue_id"],
        schema=SCHEMA,
    )
    # Partial index over "open" questions (answered_at IS NULL) keeps the
    # reminder cron's scan tight as the table grows.
    op.create_index(
        "idx_ticket_question_open",
        "ticket_question",
        ["created_at"],
        schema=SCHEMA,
        postgresql_where=sa.text("answered_at IS NULL"),
    )

    # ------------------------------------------------------------------
    # ticket_learning
    # ------------------------------------------------------------------
    op.create_table(
        "ticket_learning",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=False),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("linear_issue_id", sa.Text(), nullable=False),
        sa.Column("agent_user_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column(
            "severity",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'info'"),
        ),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "tags",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "kind IN ('root_cause','pattern','surprise','gotcha','decision','reference')",
            name="ck_ticket_learning_kind",
        ),
        sa.CheckConstraint(
            "severity IN ('info','warn','blocker')",
            name="ck_ticket_learning_severity",
        ),
        schema=SCHEMA,
    )
    # Generated tsvector column for ranked full-text search. Mirror the
    # weighting agent_workbench.agent_learning uses (title A, body B).
    op.execute(
        sa.text(
            f"ALTER TABLE {SCHEMA}.ticket_learning "
            f"ADD COLUMN tsv tsvector "
            f"GENERATED ALWAYS AS ("
            f"  setweight(to_tsvector('english', coalesce(title, '')), 'A') || "
            f"  setweight(to_tsvector('english', coalesce(body, '')), 'B')"
            f") STORED"
        )
    )
    op.execute(
        sa.text(f"CREATE INDEX idx_ticket_learning_tsv ON {SCHEMA}.ticket_learning USING GIN (tsv)")
    )
    op.execute(
        sa.text(
            f"CREATE INDEX idx_ticket_learning_issue_recent "
            f"ON {SCHEMA}.ticket_learning (linear_issue_id, created_at DESC)"
        )
    )
    op.execute(
        sa.text(
            f"CREATE INDEX idx_ticket_learning_tags ON {SCHEMA}.ticket_learning USING GIN (tags)"
        )
    )


def downgrade() -> None:
    if not _is_postgres():
        return

    # Drop in reverse order so FK references resolve cleanly. Indexes
    # attached to dropped tables are removed implicitly.
    op.drop_table("ticket_learning", schema=SCHEMA)
    op.drop_table("ticket_question", schema=SCHEMA)
    op.drop_table("ticket_progress", schema=SCHEMA)
    op.drop_table("ticket_repos", schema=SCHEMA)
    op.execute(sa.text(f"DROP INDEX IF EXISTS {SCHEMA}.uq_ticket_claim_active"))
    op.drop_table("ticket_claim", schema=SCHEMA)
    op.execute(sa.text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
