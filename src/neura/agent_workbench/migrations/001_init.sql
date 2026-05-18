-- agent_workbench schema — initial migration.
--
-- Mounts three tables (pr_link, pr_evidence, agent_learning) in their
-- own schema so they sit alongside design_system without cross-schema
-- contention. UUIDs come from pgcrypto's gen_random_uuid().
--
-- pr_link is NOT a hard FK target: agents can record evidence and
-- learnings against a (repo, pr_number) before the row exists, so we
-- never block writes on a metadata-only row.

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE SCHEMA IF NOT EXISTS agent_workbench;
SET search_path TO agent_workbench, public;

CREATE TABLE pr_link (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    repo            TEXT NOT NULL,
    pr_number       INTEGER NOT NULL,
    linear_ticket_id TEXT,
    title           TEXT,
    branch          TEXT,
    base_branch     TEXT DEFAULT 'main',
    pr_url          TEXT,
    pr_state        TEXT,
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (repo, pr_number)
);
CREATE INDEX idx_pr_link_repo_pr      ON pr_link(repo, pr_number);
CREATE INDEX idx_pr_link_linear       ON pr_link(linear_ticket_id) WHERE linear_ticket_id IS NOT NULL;

CREATE TABLE pr_evidence (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    repo            TEXT NOT NULL,
    pr_number       INTEGER NOT NULL,
    agent_id        TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN ('screenshot','video','log','json','html','other')),
    title           TEXT,
    description     TEXT,
    filename        TEXT NOT NULL,
    content_type    TEXT NOT NULL,
    size_bytes      BIGINT NOT NULL,
    checksum_sha256 TEXT NOT NULL,
    r2_key          TEXT NOT NULL UNIQUE,
    public_url      TEXT,
    tags            TEXT[] NOT NULL DEFAULT '{}',
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_pr_evidence_repo_pr      ON pr_evidence(repo, pr_number, created_at DESC);
CREATE INDEX idx_pr_evidence_agent        ON pr_evidence(agent_id);
CREATE INDEX idx_pr_evidence_kind         ON pr_evidence(kind);
CREATE INDEX idx_pr_evidence_tags         ON pr_evidence USING GIN (tags);

CREATE TABLE agent_learning (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    repo            TEXT NOT NULL,
    pr_number       INTEGER,
    agent_id        TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN (
                      'root_cause','pattern','surprise','gotcha','decision','reference'
                    )),
    title           TEXT NOT NULL,
    content         TEXT NOT NULL,
    tags            TEXT[] NOT NULL DEFAULT '{}',
    severity        TEXT CHECK (severity IN ('info','warn','blocker')) DEFAULT 'info',
    related_evidence_ids UUID[] NOT NULL DEFAULT '{}',
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    search_tsv      TSVECTOR
                    GENERATED ALWAYS AS (
                      setweight(to_tsvector('english', coalesce(title,'')), 'A') ||
                      setweight(to_tsvector('english', coalesce(content,'')), 'B')
                    ) STORED,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_agent_learning_repo_pr    ON agent_learning(repo, pr_number, created_at DESC);
CREATE INDEX idx_agent_learning_agent      ON agent_learning(agent_id);
CREATE INDEX idx_agent_learning_kind       ON agent_learning(kind);
CREATE INDEX idx_agent_learning_tags_gin   ON agent_learning USING GIN (tags);
CREATE INDEX idx_agent_learning_search_gin ON agent_learning USING GIN (search_tsv);

CREATE OR REPLACE FUNCTION agent_workbench.touch_updated_at() RETURNS TRIGGER AS $$
BEGIN NEW.updated_at = now(); RETURN NEW; END $$ LANGUAGE plpgsql;
CREATE TRIGGER trg_pr_link_touch BEFORE UPDATE ON pr_link
  FOR EACH ROW EXECUTE FUNCTION agent_workbench.touch_updated_at();
CREATE TRIGGER trg_agent_learning_touch BEFORE UPDATE ON agent_learning
  FOR EACH ROW EXECUTE FUNCTION agent_workbench.touch_updated_at();
