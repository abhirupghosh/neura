"""Agent-workbench schema comes home to the main app DB (ADR-0027).

Revision ID: 065_agent_workbench_home
Revises: 064_merge_sales_intel_heads
Create Date: 2026-07-31

NEURA-703. Alembic ``044_workbench_consolidation`` created the unified
``agent_workbench.learning`` / ``link`` tables in THIS database, but the
workbench MCP pool was still pointed at the design-system database via a
config fallback — where the legacy tables (``pr_link``, ``pr_evidence``,
``agent_learning``) had been created by the bespoke runner. Result: the
consolidated tools 500'd on every call from ~2026-07-13.

This revision makes the main DB the complete, self-sufficient home of the
``agent_workbench`` schema:

1. Creates the three legacy tables (ported from
   ``agent_workbench/migrations/001_init.sql``) with ``IF NOT EXISTS`` —
   a no-op when the cutover restore already brought them over, real DDL
   on a fresh dev/CI database. The bespoke runner is retired; Alembic
   owns this schema now.
2. Re-runs the 044 backfills into ``learning`` / ``link``. They are
   idempotent (source ids carried over + ``ON CONFLICT DO NOTHING``), so
   this is safe whether the cutover restore ran before or after the
   deploy, and safe to re-run any number of times.

Ordering note for the prod cutover (docs/runbooks/db-unification-cutover.md):
restore the legacy-table data BEFORE running ``alembic upgrade head`` so
the backfill sees it. Running this migration first is not harmful — the
backfill simply finds empty sources; re-run ``alembic upgrade`` is not
needed because the cutover script re-executes the backfill blocks
directly after the restore.

Downgrade drops nothing: the legacy tables may hold restored production
data, and 044 already owns the lifecycle of ``learning``/``link``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "065_agent_workbench_home"
down_revision = "064_merge_sales_intel_heads"
branch_labels = None
depends_on = None


SCHEMA = "agent_workbench"


def _is_postgres() -> bool:
    """Return True iff the active dialect is Postgres."""
    return op.get_bind().dialect.name == "postgresql"


LEGACY_DDL = f"""
CREATE TABLE IF NOT EXISTS {SCHEMA}.pr_link (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    repo            TEXT NOT NULL,
    pr_number       INTEGER NOT NULL,
    linear_ticket_id TEXT,
    title           TEXT,
    branch          TEXT,
    base_branch     TEXT DEFAULT 'main',
    pr_url          TEXT,
    pr_state        TEXT,
    metadata        JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (repo, pr_number)
);
CREATE INDEX IF NOT EXISTS idx_pr_link_repo_pr ON {SCHEMA}.pr_link(repo, pr_number);
CREATE INDEX IF NOT EXISTS idx_pr_link_linear
    ON {SCHEMA}.pr_link(linear_ticket_id) WHERE linear_ticket_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS {SCHEMA}.pr_evidence (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    repo            TEXT NOT NULL,
    pr_number       INTEGER NOT NULL,
    agent_id        TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (
                      kind IN ('screenshot','video','log','json','html','other')
                    ),
    title           TEXT,
    description     TEXT,
    filename        TEXT NOT NULL,
    content_type    TEXT NOT NULL,
    size_bytes      BIGINT NOT NULL,
    checksum_sha256 TEXT NOT NULL,
    r2_key          TEXT NOT NULL UNIQUE,
    public_url      TEXT,
    tags            TEXT[] NOT NULL DEFAULT '{{}}',
    metadata        JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_pr_evidence_repo_pr
    ON {SCHEMA}.pr_evidence(repo, pr_number, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_pr_evidence_agent ON {SCHEMA}.pr_evidence(agent_id);
CREATE INDEX IF NOT EXISTS idx_pr_evidence_kind  ON {SCHEMA}.pr_evidence(kind);
CREATE INDEX IF NOT EXISTS idx_pr_evidence_tags  ON {SCHEMA}.pr_evidence USING GIN (tags);

CREATE TABLE IF NOT EXISTS {SCHEMA}.agent_learning (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    repo            TEXT NOT NULL,
    pr_number       INTEGER,
    agent_id        TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN (
                      'root_cause','pattern','surprise','gotcha','decision','reference'
                    )),
    title           TEXT NOT NULL,
    content         TEXT NOT NULL,
    tags            TEXT[] NOT NULL DEFAULT '{{}}',
    severity        TEXT CHECK (severity IN ('info','warn','blocker')) DEFAULT 'info',
    related_evidence_ids UUID[] NOT NULL DEFAULT '{{}}',
    metadata        JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    search_tsv      TSVECTOR
                    GENERATED ALWAYS AS (
                      setweight(to_tsvector('english', coalesce(title,'')), 'A') ||
                      setweight(to_tsvector('english', coalesce(content,'')), 'B')
                    ) STORED,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_agent_learning_repo_pr
    ON {SCHEMA}.agent_learning(repo, pr_number, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_learning_agent    ON {SCHEMA}.agent_learning(agent_id);
CREATE INDEX IF NOT EXISTS idx_agent_learning_kind     ON {SCHEMA}.agent_learning(kind);
CREATE INDEX IF NOT EXISTS idx_agent_learning_tags_gin ON {SCHEMA}.agent_learning USING GIN (tags);
CREATE INDEX IF NOT EXISTS idx_agent_learning_search_gin
    ON {SCHEMA}.agent_learning USING GIN (search_tsv);
"""

# The 044 backfill blocks, verbatim. Both are idempotent: source ids are
# carried over and every INSERT ends in ON CONFLICT DO NOTHING, so
# re-running after the cutover restore only inserts rows it has not seen.
BACKFILL_LEARNING_FROM_AGENT_LEARNING = """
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

BACKFILL_LINK_FROM_PR_LINK = """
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
                'agent_workbench_home: skipping % pr_link rows with no ticket',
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


def upgrade() -> None:
    if not _is_postgres():
        return

    op.execute(sa.text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
    op.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))

    # asyncpg refuses multi-statement prepared queries — execute each
    # statement separately. The naive split(";") is only safe while no
    # statement in LEGACY_DDL contains an embedded semicolon (no dollar-
    # quoted bodies, no ';' inside string literals). Guard that invariant
    # loudly so a future edit fails at migration time, not with silently
    # truncated DDL.
    if "$$" in LEGACY_DDL:
        raise RuntimeError(
            "LEGACY_DDL must not contain dollar-quoted bodies; "
            "execute function/procedure DDL via a separate op.execute()"
        )
    for statement in LEGACY_DDL.split(";"):
        stmt = statement.strip()
        if stmt:
            op.execute(sa.text(stmt))

    # updated_at trigger for the legacy tables. touch_updated_at() already
    # exists in this schema (created by 044); CREATE OR REPLACE keeps this
    # self-sufficient on a fresh DB where 065 runs right after 044.
    op.execute(
        sa.text(
            f"""
            CREATE OR REPLACE FUNCTION {SCHEMA}.touch_updated_at()
            RETURNS TRIGGER AS $$
            BEGIN
                NEW.updated_at = now();
                RETURN NEW;
            END
            $$ LANGUAGE plpgsql
            """
        )
    )
    op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_pr_link_touch ON {SCHEMA}.pr_link"))
    op.execute(
        sa.text(
            f"""
            CREATE TRIGGER trg_pr_link_touch
              BEFORE UPDATE ON {SCHEMA}.pr_link
              FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.touch_updated_at()
            """
        )
    )
    op.execute(
        sa.text(f"DROP TRIGGER IF EXISTS trg_agent_learning_touch ON {SCHEMA}.agent_learning")
    )
    op.execute(
        sa.text(
            f"""
            CREATE TRIGGER trg_agent_learning_touch
              BEFORE UPDATE ON {SCHEMA}.agent_learning
              FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.touch_updated_at()
            """
        )
    )

    # Idempotent backfills into the 044 tables.
    op.execute(sa.text(BACKFILL_LEARNING_FROM_AGENT_LEARNING))
    op.execute(sa.text(BACKFILL_LINK_FROM_PR_LINK))


def downgrade() -> None:
    # Intentionally a no-op: the legacy tables may hold restored
    # production data, and learning/link belong to 044's lifecycle.
    pass
