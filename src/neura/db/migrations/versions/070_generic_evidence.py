"""Generic evidence blobs, detached from GitHub PR columns.

Revision ID: 070_generic_evidence
Revises: 069_inquiries_received_at
Create Date: 2026-08-13

PR 1 of the browser-video evidence work. ``pr_evidence`` is PR-scoped
(``repo`` + ``pr_number`` are NOT NULL). Agents also need unscoped
uploads (branch-only, issue-only, or no GitHub target yet), so this
adds three new tables under ``agent_workbench``:

* ``evidence`` — generic blob metadata. No GitHub columns. New R2 keys
  are ``evidence/{id}/{filename}``; backfilled rows keep their existing
  ``pr_evidence.r2_key``.
* ``evidence_link`` — optional attachment to ``github_pr`` /
  ``github_issue`` / ``github_branch``. Partial unique indexes make
  attach idempotent per (evidence, target).
* ``evidence_github_comment`` — sticky GitHub comment bookkeeping
  (PR 3 writes this; created now so the schema is complete).

Backfill is idempotent: source ``pr_evidence.id`` is reused as
``evidence.id``, and every INSERT ends in ``ON CONFLICT DO NOTHING``.
``pr_evidence`` stays readable; new writes go to ``evidence``.

Downgrade drops only the three new tables.

The revision id is ``070_generic_evidence`` (20 chars) so it fits in
``alembic_version.version_num`` (varchar(32)).

Postgres-only.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "070_generic_evidence"
down_revision = "069_inquiries_received_at"
branch_labels = None
depends_on = None


SCHEMA = "agent_workbench"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


BACKFILL_EVIDENCE_FROM_PR_EVIDENCE = """
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
         WHERE table_schema = 'agent_workbench'
           AND table_name   = 'pr_evidence'
    ) THEN
        INSERT INTO agent_workbench.evidence (
            id, agent_id, kind, status, title, description,
            filename, content_type, size_bytes, checksum_sha256,
            r2_key, public_url, tags, metadata, created_by,
            created_at, updated_at
        )
        SELECT
            id,
            agent_id,
            kind,
            'ready',
            title,
            description,
            filename,
            content_type,
            size_bytes,
            checksum_sha256,
            r2_key,
            public_url,
            tags,
            metadata,
            created_by,
            created_at,
            created_at
        FROM agent_workbench.pr_evidence
        ON CONFLICT (id) DO NOTHING;

        INSERT INTO agent_workbench.evidence_link (
            evidence_id, kind, repo, pr_number
        )
        SELECT
            id,
            'github_pr',
            repo,
            pr_number
        FROM agent_workbench.pr_evidence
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

    op.execute(
        sa.text(
            f"""
            CREATE TABLE {SCHEMA}.evidence (
                id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                agent_id        TEXT NOT NULL,
                kind            TEXT NOT NULL,
                status          TEXT NOT NULL DEFAULT 'ready',
                title           TEXT,
                description     TEXT,
                filename        TEXT NOT NULL,
                content_type    TEXT NOT NULL,
                size_bytes      BIGINT NOT NULL,
                checksum_sha256 TEXT NOT NULL,
                r2_key          TEXT NOT NULL,
                public_url      TEXT,
                tags            TEXT[] NOT NULL DEFAULT '{{}}'::text[],
                metadata        JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                created_by      TEXT,
                created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT ck_evidence_kind CHECK (
                    kind IN ('screenshot','video','log','json','html','other')
                ),
                CONSTRAINT ck_evidence_status CHECK (
                    status IN ('pending','ready','failed')
                ),
                CONSTRAINT uq_evidence_r2_key UNIQUE (r2_key)
            )
            """
        )
    )
    op.execute(
        sa.text(f"CREATE INDEX idx_evidence_agent ON {SCHEMA}.evidence (agent_id, created_at DESC)")
    )
    op.execute(sa.text(f"CREATE INDEX idx_evidence_kind ON {SCHEMA}.evidence (kind)"))
    op.execute(sa.text(f"CREATE INDEX idx_evidence_status ON {SCHEMA}.evidence (status)"))
    op.execute(sa.text(f"CREATE INDEX idx_evidence_tags ON {SCHEMA}.evidence USING GIN (tags)"))

    op.execute(
        sa.text(
            f"""
            CREATE TABLE {SCHEMA}.evidence_link (
                id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                evidence_id  UUID NOT NULL
                             REFERENCES {SCHEMA}.evidence(id) ON DELETE CASCADE,
                kind         TEXT NOT NULL,
                repo         TEXT NOT NULL,
                pr_number    INTEGER,
                issue_number INTEGER,
                branch       TEXT,
                created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT ck_evidence_link_kind CHECK (
                    kind IN ('github_pr','github_issue','github_branch')
                ),
                CONSTRAINT ck_evidence_link_shape CHECK (
                    (kind = 'github_pr'
                        AND pr_number IS NOT NULL
                        AND issue_number IS NULL
                        AND branch IS NULL)
                    OR (kind = 'github_issue'
                        AND issue_number IS NOT NULL
                        AND pr_number IS NULL
                        AND branch IS NULL)
                    OR (kind = 'github_branch'
                        AND branch IS NOT NULL
                        AND pr_number IS NULL
                        AND issue_number IS NULL)
                )
            )
            """
        )
    )
    op.execute(
        sa.text(
            f"CREATE UNIQUE INDEX uq_evidence_link_github_pr "
            f"ON {SCHEMA}.evidence_link (evidence_id, repo, pr_number) "
            f"WHERE kind = 'github_pr'"
        )
    )
    op.execute(
        sa.text(
            f"CREATE UNIQUE INDEX uq_evidence_link_github_issue "
            f"ON {SCHEMA}.evidence_link (evidence_id, repo, issue_number) "
            f"WHERE kind = 'github_issue'"
        )
    )
    op.execute(
        sa.text(
            f"CREATE UNIQUE INDEX uq_evidence_link_github_branch "
            f"ON {SCHEMA}.evidence_link (evidence_id, repo, branch) "
            f"WHERE kind = 'github_branch'"
        )
    )
    op.execute(
        sa.text(f"CREATE INDEX idx_evidence_link_evidence ON {SCHEMA}.evidence_link (evidence_id)")
    )
    op.execute(
        sa.text(
            f"CREATE INDEX idx_evidence_link_pr "
            f"ON {SCHEMA}.evidence_link (repo, pr_number) "
            f"WHERE kind = 'github_pr'"
        )
    )
    op.execute(
        sa.text(
            f"CREATE INDEX idx_evidence_link_issue "
            f"ON {SCHEMA}.evidence_link (repo, issue_number) "
            f"WHERE kind = 'github_issue'"
        )
    )
    op.execute(
        sa.text(
            f"CREATE INDEX idx_evidence_link_branch "
            f"ON {SCHEMA}.evidence_link (repo, branch) "
            f"WHERE kind = 'github_branch'"
        )
    )

    op.execute(
        sa.text(
            f"""
            CREATE TABLE {SCHEMA}.evidence_github_comment (
                id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                repo              TEXT NOT NULL,
                target_kind       TEXT NOT NULL,
                pr_number         INTEGER,
                issue_number      INTEGER,
                github_comment_id TEXT,
                html_url          TEXT,
                last_error        TEXT,
                last_synced_at    TIMESTAMPTZ,
                created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT ck_evidence_github_comment_kind CHECK (
                    target_kind IN ('github_pr','github_issue')
                ),
                CONSTRAINT ck_evidence_github_comment_shape CHECK (
                    (target_kind = 'github_pr'
                        AND pr_number IS NOT NULL
                        AND issue_number IS NULL)
                    OR (target_kind = 'github_issue'
                        AND issue_number IS NOT NULL
                        AND pr_number IS NULL)
                )
            )
            """
        )
    )
    op.execute(
        sa.text(
            f"CREATE UNIQUE INDEX uq_evidence_github_comment_pr "
            f"ON {SCHEMA}.evidence_github_comment (repo, pr_number) "
            f"WHERE target_kind = 'github_pr'"
        )
    )
    op.execute(
        sa.text(
            f"CREATE UNIQUE INDEX uq_evidence_github_comment_issue "
            f"ON {SCHEMA}.evidence_github_comment (repo, issue_number) "
            f"WHERE target_kind = 'github_issue'"
        )
    )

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
    op.execute(sa.text(f"DROP TRIGGER IF EXISTS trg_evidence_touch ON {SCHEMA}.evidence"))
    op.execute(
        sa.text(
            f"""
            CREATE TRIGGER trg_evidence_touch
              BEFORE UPDATE ON {SCHEMA}.evidence
              FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.touch_updated_at()
            """
        )
    )
    op.execute(
        sa.text(
            f"DROP TRIGGER IF EXISTS trg_evidence_github_comment_touch "
            f"ON {SCHEMA}.evidence_github_comment"
        )
    )
    op.execute(
        sa.text(
            f"""
            CREATE TRIGGER trg_evidence_github_comment_touch
              BEFORE UPDATE ON {SCHEMA}.evidence_github_comment
              FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.touch_updated_at()
            """
        )
    )

    op.execute(sa.text(BACKFILL_EVIDENCE_FROM_PR_EVIDENCE))


def downgrade() -> None:
    if not _is_postgres():
        return

    op.execute(sa.text(f"DROP TABLE IF EXISTS {SCHEMA}.evidence_github_comment"))
    op.execute(sa.text(f"DROP TABLE IF EXISTS {SCHEMA}.evidence_link"))
    op.execute(sa.text(f"DROP TABLE IF EXISTS {SCHEMA}.evidence"))
