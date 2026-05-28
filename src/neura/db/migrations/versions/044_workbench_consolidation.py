"""Workbench consolidation — unified ``learning`` + ``link`` tables.

Revision ID: 044_workbench_consolidation
Revises: 043
Create Date: 2026-05-28

Phase 1 of the MCP tool-surface consolidation. Creates two new tables
under the existing ``agent_workbench`` schema that unify the four
pre-existing parallel tables behind one shape each:

* ``agent_workbench.learning``  -- merges ``agent_orchestrator.ticket_learning``
  (ticket-scoped) and ``agent_workbench.agent_learning`` (PR-scoped).
  Scope is whichever combination of ``(linear_issue_id, repo, pr_number)``
  the writer attached -- at least one must be non-null.
* ``agent_workbench.link``      -- merges ``agent_orchestrator.ticket_repos``
  (ticket->repo) and ``agent_workbench.pr_link`` (PR->ticket). A row with
  ``pr_number IS NULL`` is a ticket<->repo link; a row with ``pr_number``
  is a PR link. The new shape requires ``linear_issue_id``; any
  ``pr_link`` row whose ``linear_ticket_id IS NULL`` is intentionally
  dropped (logged via ``RAISE NOTICE`` from a DO block).

The four old tables (``ticket_learning``, ``ticket_repos``,
``agent_learning``, ``pr_link``) are LEFT INTACT. The three legacy MCP
servers still read + write to them so existing clients keep working
during the deprecation window. A follow-up PR (4 weeks out) drops the
old tables once telemetry shows no live traffic against the old surface.

Downgrade drops only the two new tables -- the old schema is untouched
either way.

The ``agent_workbench`` schema itself may or may not already exist
when this migration runs:

* In Railway/staging/prod it was created by the bespoke runner at
  ``src/neura/agent_workbench/migrations/runner.py`` on first request
  to one of the existing MCP servers.
* In a fresh dev DB it has not been created yet.

We always emit ``CREATE SCHEMA IF NOT EXISTS`` and ``CREATE EXTENSION
IF NOT EXISTS pgcrypto`` so the migration is self-contained either way.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "044_workbench_consolidation"
down_revision = "043"
branch_labels = None
depends_on = None


SCHEMA = "agent_workbench"


def _is_postgres() -> bool:
    """Return True iff the active dialect is Postgres."""
    return op.get_bind().dialect.name == "postgresql"


def _exists(name: str, kind: str = "table") -> bool:
    """Return True iff a Postgres relation/table with ``name`` exists in ``SCHEMA``."""
    if kind == "schema":
        row = (
            op.get_bind()
            .execute(
                sa.text("SELECT 1 FROM pg_namespace WHERE nspname = :n"),
                {"n": name},
            )
            .fetchone()
        )
        return row is not None
    row = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = :s AND table_name = :t"
            ),
            {"s": SCHEMA, "t": name},
        )
        .fetchone()
    )
    return row is not None


def upgrade() -> None:
    if not _is_postgres():
        return

    op.execute(sa.text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
    op.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))

    # ------------------------------------------------------------------
    # agent_workbench.learning -- unified learnings table
    # ------------------------------------------------------------------
    op.execute(
        sa.text(
            f"""
            CREATE TABLE IF NOT EXISTS {SCHEMA}.learning (
                id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                linear_issue_id      TEXT,
                repo                 TEXT,
                pr_number            INTEGER,
                agent_id             TEXT NOT NULL,
                kind                 TEXT NOT NULL,
                severity             TEXT NOT NULL DEFAULT 'info',
                title                TEXT,
                body                 TEXT NOT NULL,
                tags                 TEXT[] NOT NULL DEFAULT '{{}}'::text[],
                related_evidence_ids UUID[] NOT NULL DEFAULT '{{}}'::uuid[],
                metadata             JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                created_by           TEXT,
                created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
                search_tsv           TSVECTOR GENERATED ALWAYS AS (
                                       setweight(to_tsvector('english', coalesce(title,'')), 'A') ||
                                       setweight(to_tsvector('english', coalesce(body,'')), 'B')
                                     ) STORED,
                CONSTRAINT ck_learning_kind CHECK (
                    kind IN ('root_cause','pattern','surprise','gotcha','decision','reference')
                ),
                CONSTRAINT ck_learning_severity CHECK (
                    severity IN ('info','warn','blocker')
                ),
                CONSTRAINT ck_learning_scope CHECK (
                    linear_issue_id IS NOT NULL OR repo IS NOT NULL
                )
            )
            """
        )
    )
    op.execute(
        sa.text(
            f"CREATE INDEX IF NOT EXISTS idx_learning_ticket "
            f"ON {SCHEMA}.learning (linear_issue_id, created_at DESC) "
            f"WHERE linear_issue_id IS NOT NULL"
        )
    )
    op.execute(
        sa.text(
            f"CREATE INDEX IF NOT EXISTS idx_learning_pr "
            f"ON {SCHEMA}.learning (repo, pr_number, created_at DESC) "
            f"WHERE repo IS NOT NULL"
        )
    )
    op.execute(
        sa.text(f"CREATE INDEX IF NOT EXISTS idx_learning_agent ON {SCHEMA}.learning (agent_id)")
    )
    op.execute(sa.text(f"CREATE INDEX IF NOT EXISTS idx_learning_kind ON {SCHEMA}.learning (kind)"))
    op.execute(
        sa.text(
            f"CREATE INDEX IF NOT EXISTS idx_learning_tags ON {SCHEMA}.learning USING GIN (tags)"
        )
    )
    op.execute(
        sa.text(
            f"CREATE INDEX IF NOT EXISTS idx_learning_tsv "
            f"ON {SCHEMA}.learning USING GIN (search_tsv)"
        )
    )

    # ------------------------------------------------------------------
    # agent_workbench.link -- unified linkage table
    # ------------------------------------------------------------------
    op.execute(
        sa.text(
            f"""
            CREATE TABLE IF NOT EXISTS {SCHEMA}.link (
                id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                linear_issue_id   TEXT NOT NULL,
                repo              TEXT NOT NULL,
                pr_number         INTEGER,
                title             TEXT,
                branch            TEXT,
                base_branch       TEXT DEFAULT 'main',
                pr_url            TEXT,
                pr_state          TEXT,
                metadata          JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                created_by        TEXT,
                created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
    )
    op.execute(
        sa.text(
            f"CREATE UNIQUE INDEX IF NOT EXISTS uq_link_ticket_repo "
            f"ON {SCHEMA}.link (linear_issue_id, repo) "
            f"WHERE pr_number IS NULL"
        )
    )
    op.execute(
        sa.text(
            f"CREATE UNIQUE INDEX IF NOT EXISTS uq_link_pr "
            f"ON {SCHEMA}.link (repo, pr_number) "
            f"WHERE pr_number IS NOT NULL"
        )
    )
    op.execute(sa.text(f"CREATE INDEX IF NOT EXISTS idx_link_repo ON {SCHEMA}.link (repo)"))
    op.execute(
        sa.text(f"CREATE INDEX IF NOT EXISTS idx_link_linear ON {SCHEMA}.link (linear_issue_id)")
    )

    # ------------------------------------------------------------------
    # Backfill learnings (idempotent: skip rows whose ``id`` already exists)
    # ------------------------------------------------------------------
    if _exists("ticket_learning", "schema") or _exists("ticket_learning"):
        # ticket_learning may live in the agent_orchestrator schema; we
        # check both this schema and agent_orchestrator below.
        pass

    # Conditional INSERT from agent_orchestrator.ticket_learning, only if
    # the source schema + table exist. Wrapped in a DO block so a fresh
    # dev DB without agent_orchestrator skips cleanly.
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM information_schema.tables
                     WHERE table_schema = 'agent_orchestrator'
                       AND table_name   = 'ticket_learning'
                ) THEN
                    INSERT INTO agent_workbench.learning (
                        id, linear_issue_id, repo, pr_number, agent_id,
                        kind, severity, title, body, tags,
                        related_evidence_ids, metadata, created_by,
                        created_at, updated_at
                    )
                    SELECT
                        id,
                        linear_issue_id,
                        NULL::text       AS repo,
                        NULL::integer    AS pr_number,
                        agent_user_id::text,
                        kind,
                        severity,
                        title,
                        body,
                        tags,
                        '{}'::uuid[]     AS related_evidence_ids,
                        '{}'::jsonb      AS metadata,
                        NULL::text       AS created_by,
                        created_at,
                        created_at       AS updated_at
                    FROM agent_orchestrator.ticket_learning AS src
                    ON CONFLICT (id) DO NOTHING;
                END IF;
            END
            $$;
            """
        )
    )

    # Conditional INSERT from agent_workbench.agent_learning, only if it exists.
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM information_schema.tables
                     WHERE table_schema = 'agent_workbench'
                       AND table_name   = 'agent_learning'
                ) THEN
                    INSERT INTO agent_workbench.learning (
                        id, linear_issue_id, repo, pr_number, agent_id,
                        kind, severity, title, body, tags,
                        related_evidence_ids, metadata, created_by,
                        created_at, updated_at
                    )
                    SELECT
                        id,
                        NULL::text   AS linear_issue_id,
                        repo,
                        pr_number,
                        agent_id,
                        kind,
                        COALESCE(severity, 'info'),
                        title,
                        content      AS body,
                        tags,
                        related_evidence_ids,
                        metadata,
                        created_by,
                        created_at,
                        updated_at
                    FROM agent_workbench.agent_learning
                    ON CONFLICT (id) DO NOTHING;
                END IF;
            END
            $$;
            """
        )
    )

    # ------------------------------------------------------------------
    # Backfill links (idempotent on the unique partial indexes)
    # ------------------------------------------------------------------

    # ticket_repos -> link (ticket<->repo, pr_number=NULL).
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM information_schema.tables
                     WHERE table_schema = 'agent_orchestrator'
                       AND table_name   = 'ticket_repos'
                ) THEN
                    INSERT INTO agent_workbench.link (
                        id, linear_issue_id, repo, pr_number, title,
                        branch, base_branch, pr_url, pr_state,
                        metadata, created_by, created_at, updated_at
                    )
                    SELECT
                        id,
                        linear_issue_id,
                        repo_full_name AS repo,
                        NULL::integer  AS pr_number,
                        NULL::text     AS title,
                        NULL::text     AS branch,
                        'main'         AS base_branch,
                        NULL::text     AS pr_url,
                        NULL::text     AS pr_state,
                        '{}'::jsonb    AS metadata,
                        added_by_user_id::text AS created_by,
                        added_at       AS created_at,
                        added_at       AS updated_at
                    FROM agent_orchestrator.ticket_repos
                    ON CONFLICT DO NOTHING;
                END IF;
            END
            $$;
            """
        )
    )

    # pr_link -> link (PR link, pr_number NOT NULL, requires linear_ticket_id).
    # Rows where linear_ticket_id IS NULL are intentionally dropped because
    # the unified schema requires linear_issue_id NOT NULL; the count is
    # logged via RAISE NOTICE so operators can see what was skipped.
    op.execute(
        sa.text(
            """
            DO $$
            DECLARE
                skipped_rows BIGINT := 0;
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM information_schema.tables
                     WHERE table_schema = 'agent_workbench'
                       AND table_name   = 'pr_link'
                ) THEN
                    SELECT COUNT(*) INTO skipped_rows
                      FROM agent_workbench.pr_link
                     WHERE linear_ticket_id IS NULL;
                    IF skipped_rows > 0 THEN
                        RAISE NOTICE
                            'workbench_consolidation: dropping % pr_link rows with no ticket',
                            skipped_rows;
                    END IF;
                    INSERT INTO agent_workbench.link (
                        id, linear_issue_id, repo, pr_number, title,
                        branch, base_branch, pr_url, pr_state,
                        metadata, created_by, created_at, updated_at
                    )
                    SELECT
                        id,
                        linear_ticket_id AS linear_issue_id,
                        repo,
                        pr_number,
                        title,
                        branch,
                        COALESCE(base_branch, 'main'),
                        pr_url,
                        pr_state,
                        metadata,
                        created_by,
                        created_at,
                        updated_at
                    FROM agent_workbench.pr_link
                    WHERE linear_ticket_id IS NOT NULL
                    ON CONFLICT DO NOTHING;
                END IF;
            END
            $$;
            """
        )
    )

    # updated_at trigger -- reuse the existing function if the bespoke
    # runner already created it; otherwise create our own copy. The
    # function is schema-local so multiple definitions don't collide.
    op.execute(
        sa.text(
            f"""
            CREATE OR REPLACE FUNCTION {SCHEMA}.touch_updated_at()
            RETURNS TRIGGER AS $$
            BEGIN
                NEW.updated_at = now();
                RETURN NEW;
            END
            $$ LANGUAGE plpgsql;
            """
        )
    )
    # asyncpg refuses multi-statement prepared queries, so split each
    # DROP + CREATE pair into its own op.execute() call.
    op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_learning_touch ON {SCHEMA}.learning"))
    op.execute(
        sa.text(
            f"""
            CREATE TRIGGER trg_learning_touch
              BEFORE UPDATE ON {SCHEMA}.learning
              FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.touch_updated_at()
            """
        )
    )
    op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_link_touch ON {SCHEMA}.link"))
    op.execute(
        sa.text(
            f"""
            CREATE TRIGGER trg_link_touch
              BEFORE UPDATE ON {SCHEMA}.link
              FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.touch_updated_at()
            """
        )
    )


def downgrade() -> None:
    if not _is_postgres():
        return
    # Drop the two new tables only. Old tables are untouched on either
    # the upgrade or downgrade path so this migration is fully reversible
    # without disturbing the legacy MCP servers.
    op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_learning_touch ON {SCHEMA}.learning"))
    op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_link_touch ON {SCHEMA}.link"))
    op.execute(sa.text(f"DROP TABLE IF EXISTS {SCHEMA}.learning"))
    op.execute(sa.text(f"DROP TABLE IF EXISTS {SCHEMA}.link"))
